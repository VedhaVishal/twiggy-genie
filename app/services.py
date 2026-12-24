"""Commerce services: the single implementation behind both REST and MCP. Owner: core.

Every function takes the connection and the token owner. Refusals raise TwiggyError.
The connection is in autocommit mode (app/db.py): anything that must be atomic runs inside
`async with conn.transaction()` here, never across calls.
"""

import difflib
import functools
import hashlib
import json
import logging
import math
import re
import secrets
from datetime import datetime, timedelta
from typing import Any

import psycopg

from app import guardrails
from app import models as m
from app.config import settings
from app.errors import TwiggyError
from app.geo import eta_minutes, haversine_km
from app.hours import closed_message, open_now

log = logging.getLogger(__name__)

Conn = psycopg.AsyncConnection

# Fixed server strings (mcp_tools.md, preview_order).
INSTRUCTIONS = "Show this to the user and get an explicit yes before calling place_order."
HIGH_VALUE_INSTRUCTIONS = (
    "Show this to the user and get an explicit yes before calling place_order, and a second"
    " explicit confirmation of the amount (then pass high_value_ack=true)."
)


# Shared helpers ---------------------------------------------------------------------------

DISH_COLS = """d.id, d.restaurant_id, d.name, d.veg_type, d.jain_friendly, d.spice_level,
               d.allergens, d.price, d.prep_minutes, d.rating"""


def _dish(row: dict[str, Any]) -> m.Dish:
    # rating is NUMERIC(2,1): psycopg returns Decimal, the models want float.
    return m.Dish(
        id=row["id"],
        restaurant_id=row["restaurant_id"],
        name=row["name"],
        veg_type=row["veg_type"],
        jain_friendly=row["jain_friendly"],
        spice_level=row["spice_level"],
        allergens=list(row["allergens"]),
        price=row["price"],
        prep_minutes=row["prep_minutes"],
        rating=float(row["rating"]),
    )


def _summary(d: m.Dish) -> m.DishSummary:
    return m.DishSummary(**d.model_dump(exclude={"restaurant_id"}))


def _violations(user: m.UserCtx, dish: m.Dish) -> list[str]:
    return guardrails.dish_violations(user.diet, user.allergens, user.unverifiable_allergens, dish)


# Health first: when a dish breaks several rules, report the allergen.
_VIOLATION_PRIORITY = ("ALLERGEN_VIOLATION", "DIET_VIOLATION", "UNVERIFIABLE_ALLERGEN")


def _refuse_unsafe(user: m.UserCtx, dish: m.Dish, reasons: list[str]) -> TwiggyError:
    code = next(c for c in _VIOLATION_PRIORITY if c in reasons)
    details: dict[str, Any] = {"dish_id": dish.id, "reasons": reasons}
    if code == "ALLERGEN_VIOLATION":
        clash = sorted(set(user.allergens) & set(dish.allergens))
        if "egg" in user.allergens and dish.veg_type == "egg" and "egg" not in clash:
            clash.append("egg")
        details["allergens"] = clash
        msg = f"{dish.id} ({dish.name}) contains {', '.join(clash)}, which is in your allergens."
    elif code == "DIET_VIOLATION":
        details["diet"] = user.diet
        msg = f"{dish.id} ({dish.name}) isn't allowed on your {user.diet} diet."
    else:
        details["unverifiable_allergens"] = user.unverifiable_allergens
        msg = (
            f"Your profile lists {', '.join(user.unverifiable_allergens)}, which the menu data"
            " can't rule out, so no dish can be added safely."
        )
    return TwiggyError(code, msg, details)


def _distance_km(user: m.UserCtx, r: dict[str, Any]) -> float:
    return haversine_km(user.lat, user.lng, r["lat"], r["lng"])


# Catalogue --------------------------------------------------------------------------------


# D49: a query word also matches these dish-name phrases. Small and explicit: it only widens
# the name match; diet and allergen guardrails still apply to every dish afterwards.
QUERY_ALIASES: dict[str, tuple[str, ...]] = {
    "mutton": ("mutton", "rogan josh"),
    "lamb": ("mutton", "rogan josh"),
    "gosht": ("mutton", "rogan josh"),
    "goat": ("mutton", "rogan josh"),
    "chicken": ("chicken",),  # Butter Chicken, Chettinad Chicken, Kung Pao Chicken, ...
    "murgh": ("chicken",),
    "seafood": ("fish", "prawn", "crab"),
    "fish": ("fish",),
    "prawn": ("prawn",),
    "prawns": ("prawn",),
    "shrimp": ("prawn",),
    "crab": ("crab",),
    # Hindi food words, spoken or typed; outside MCP callers send them too (D76).
    "murg": ("chicken",),
    "kukkad": ("chicken",),
    "anda": ("egg",),
    "ande": ("egg",),
    "chawal": ("rice",),
    "jhinga": ("prawn",),
    "machli": ("fish",),
    "machhli": ("fish",),
    "kekda": ("crab",),
    "चिकन": ("chicken",),
    "मुर्ग": ("chicken",),
    "मटन": ("mutton", "rogan josh"),
    "अंडा": ("egg",),
    "चावल": ("rice",),
    "झींगा": ("prawn",),
    "मछली": ("fish",),
    "पनीर": ("paneer",),
    "बिरयानी": ("biryani",),
}


# "non veg" is a dish type, not words in a dish name (D50).
NONVEG_WORDS = re.compile(r"\bnon[\s-]?veg(?:etarian)?\b", re.IGNORECASE)
# Outside assistants send the whole request as the query (D92). "veg" asks for a diet, and
# these words describe the request, so neither is looked for in names.
VEG_WORDS = re.compile(r"\b(?:pure[\s-]+)?veg(?:etarian|gie)?\b", re.IGNORECASE)
FILLER_WORDS = re.compile(
    r"\b(?:foods?|dish(?:es)?|items?|meals?|options?|something|anything|very|and|with|an?)\b",
    re.IGNORECASE,
)
# "spicy" is the spice level, not a name. "not spicy" and "less spicy" are left alone.
SPICY_WORDS = re.compile(r"(?<!not )(?<!less )(?<!non )(?<!non-)\bspicy\b", re.IGNORECASE)
# The menu has no protein figures, so "high protein" means dishes named for these (D93).
PROTEIN_WORDS = re.compile(r"\b(?:high[\s-]*)?protein(?:[\s-]*(?:rich|packed))?\b", re.IGNORECASE)
PROTEIN_DISHES = re.compile(
    r"\b(?:chicken|egg|fish|prawn|crab|mutton|rogan josh|paneer)\b", re.IGNORECASE
)
PROTEIN_NOTE = (
    "The menu has no protein figures; these were picked by dish name (chicken, egg, fish, "
    "paneer and the like). Say that to the user."
)
NOTHING_MATCHED = (
    "Nothing on Twiggy near you matches. Search again without query (keep the price and time "
    "limits) and offer only what Twiggy returns, not web results or other menus."
)
# "soy free", "no peanuts", "without dairy": the profile already enforces these (D95).
FREE_OF = re.compile(r"\b(?:(?:no|without)\s+(\w+)|(\w+)[\s-]free)\b", re.IGNORECASE)


def _drop_enforced(user: m.UserCtx, query: str) -> str:
    """Remove words asking for what the profile already guarantees, so they aren't looked for
    in dish names. A wish the profile does NOT guarantee is left in the query."""

    def enforced(match: re.Match[str]) -> str:
        word = match.group(1) or match.group(2)
        known, unknown = guardrails.normalize_allergens([word])
        return " " if known and not unknown and set(known) <= set(user.allergens) else match[0]

    query = FREE_OF.sub(enforced, re.sub(r"[,;]+", " ", query))
    if user.diet == "jain":
        query = re.sub(r"\bjain\b", " ", query, flags=re.IGNORECASE)
    return query


DIET_NAMES = {"veg": "vegetarian", "jain": "Jain", "eggetarian": "eggetarian"}


def _word_in(word: str, text: str) -> bool:
    return any(alias in text for alias in QUERY_ALIASES.get(word, (word,)))


def _matches_query(query: str, restaurant: dict[str, Any], dish_name: str) -> bool:
    """Every word of the query (or one of its aliases) appears in the restaurant name, its
    cuisine or the dish name."""
    text = f"{restaurant['name']} {restaurant['cuisine']} {dish_name}".lower()
    return all(_word_in(word, text) for word in query.lower().split())


def _names_dish(query: str | None, dish_name: str) -> bool:
    """Every word of the query (or an alias) is in the dish name itself."""
    return bool(query) and all(_word_in(w, dish_name.lower()) for w in query.lower().split())


async def search_restaurants(
    conn: Conn, user: m.UserCtx, q: m.SearchInput, now: datetime | None = None
) -> m.SearchOutput:
    """City + radius + profile guardrails + filters (D16, D11). Only search uses the radius (D33).

    One city has 20 restaurants and 500 dishes, so filtering happens in Python over one
    query: every rule is visible in one place instead of split between SQL and code.
    """
    rows = await (
        await conn.execute(
            f"""
            SELECT r.id AS r_id, r.name AS r_name, r.cuisine, r.rating AS r_rating, r.price_band,
                   r.is_open, r.open_hours, r.lat, r.lng, r.description_safe, r.description_flagged,
                   {DISH_COLS}
            FROM restaurants r JOIN dishes d ON d.restaurant_id = r.id
            WHERE r.city = %s
            ORDER BY r.id, d.id
            """,
            (user.city,),
        )
    ).fetchall()

    by_restaurant: dict[str, dict[str, Any]] = {}
    for row in rows:
        r = by_restaurant.setdefault(
            row["r_id"],
            {
                "id": row["r_id"], "name": row["r_name"], "cuisine": row["cuisine"],
                "rating": float(row["r_rating"]), "price_band": row["price_band"],
                "is_open": open_now(row, now, test=user.is_test),
                "lat": row["lat"], "lng": row["lng"],
                "open_hours": row["open_hours"], "listed": row["is_open"],
                "description_safe": row["description_safe"],
                "description_flagged": row["description_flagged"], "dishes": [],
            },
        )  # fmt: skip
        r["dishes"].append(_dish(row))

    budget = user.default_budget
    nonveg_only = bool(q.query and NONVEG_WORDS.search(q.query))
    rest = _drop_enforced(user, NONVEG_WORDS.sub(" ", q.query or ""))
    cuisine = (q.cuisine or "").strip()
    veg_cuisine = bool(VEG_WORDS.fullmatch(cuisine))  # "vegetarian" is a diet, not a cuisine
    veg_only = veg_cuisine or bool(VEG_WORDS.search(rest))
    if veg_cuisine:
        cuisine = ""
    rest = VEG_WORDS.sub(" ", rest)
    protein = bool(PROTEIN_WORDS.search(rest))
    rest = PROTEIN_WORDS.sub(" ", rest)
    min_spice = q.min_spice
    if SPICY_WORDS.search(rest):
        rest = SPICY_WORDS.sub(" ", rest)
        if min_spice is None and q.max_spice is None:
            min_spice = 3
    text = " ".join(FILLER_WORDS.sub(" ", rest).split()) or None
    blocked = False  # a dish passed every filter and only the profile removed it
    hits: list[tuple[tuple, m.RestaurantHit]] = []
    dish_named = False  # some hit's dish name alone matches the query, not just its cuisine
    opens: set[str] = set()  # opening times of nearby places that are closed only by the clock
    for r in by_restaurant.values():
        # Closed only by the clock: still filtered, so the note can say what opens later.
        later = not r["is_open"] and r["listed"] and not q.include_closed
        if not r["is_open"] and not later and not q.include_closed:
            continue
        if cuisine and cuisine.lower() not in r["cuisine"].lower():
            continue
        if q.min_rating is not None and r["rating"] < q.min_rating:
            continue
        dist = _distance_km(user, r)
        if dist > settings.delivery_radius_km:
            continue
        matching: list[tuple[m.Dish, int]] = []
        for d in r["dishes"]:
            if nonveg_only and d.veg_type != "nonveg":
                continue
            if veg_only and d.veg_type != "veg":
                continue
            if q.max_price is not None and d.price > q.max_price:
                continue
            if protein and not PROTEIN_DISHES.search(d.name):
                continue
            if min_spice is not None and d.spice_level < min_spice:
                continue
            if q.max_spice is not None and d.spice_level > q.max_spice:
                continue
            eta = eta_minutes(d.prep_minutes, dist)
            if q.max_eta_minutes is not None and eta > q.max_eta_minutes:
                continue
            if text and not _matches_query(text, r, d.name):
                continue
            if _violations(user, d):
                blocked = blocked or not later
                continue  # profile guardrails can't be turned off by any parameter
            matching.append((d, eta))
        if not matching:
            continue  # a restaurant with no safe, matching dish is left out
        if later:
            opens.add(r["open_hours"].partition("-")[0])
            continue
        dish_named = dish_named or any(_names_dish(text, d.name) for d, _ in matching)
        # D10: the profile budget is a soft cap, so dishes within it rank first.
        matching.sort(key=lambda de: (budget is not None and de[0].price > budget,
                                      -de[0].rating, de[0].price))  # fmt: skip
        cheapest = min(d.price for d, _ in matching)
        hit = m.RestaurantHit(
            id=r["id"],
            name=r["name"],
            cuisine=r["cuisine"],
            rating=r["rating"],
            price_band=r["price_band"],
            is_open=r["is_open"],
            eta_minutes=min(eta for _, eta in matching),
            distance_km=round(dist, 2),
            untrusted_description=r["description_safe"],  # never the raw text (D14)
            description_flagged=r["description_flagged"],
            matching_dishes=[_summary(d) for d, _ in matching[:3]],
        )
        rank = (budget is not None and cheapest > budget, -hit.rating, hit.eta_minutes, dist)
        hits.append((rank, hit))

    hits.sort(key=lambda h: h[0])
    did_you_mean: list[m.NameMatch] = []
    named = False  # the note is about a restaurant the user asked for by name
    note = None
    if nonveg_only and user.diet in DIET_NAMES:
        note = (
            f"Your profile is {DIET_NAMES[user.diet]}, so non-veg dishes are hidden. "
            "Only you can change your profile."
        )
    if text:
        by_name = {_norm(r["name"]): r for r in by_restaurant.values()}
        exact = by_name.get(_norm(text))
        if exact and exact["id"] not in {h.id for _, h in hits}:
            note = _why_not_listed(user, q, exact)
            named = True
            did_you_mean.append(m.NameMatch(name=exact["name"], id=exact["id"]))
        if not hits:
            # Never auto-resolved: a near-miss name is only suggested (mcp_tools.md).
            names = [r["name"] for r in by_restaurant.values()]
            for name in difflib.get_close_matches(text, names, n=3, cutoff=0.5):
                r = by_name[_norm(name)]
                if r is not exact:
                    did_you_mean.append(m.NameMatch(name=r["name"], id=r["id"]))
        did_you_mean = did_you_mean[:3]
        # Checked even with hits: "mutton biryani" can hit Rogan Josh at a Biryani-cuisine
        # restaurant, and the client must not pass that off as the dish.
        if not dish_named and note is None:
            note = await _served_elsewhere_note(conn, user, text)
    if not hits and blocked and note is None:
        note = "Matching dishes are near you, but your diet or allergy settings rule them out."
        if user.allergens:
            note += (
                f" Anything else search returns is listed without {', '.join(user.allergens)}:"
                " say that when you offer it."
            )
    if not hits and opens and note is None:
        note = (
            f"Matching places near you are closed right now; the first opens at {min(opens)} IST."
        )
    if not hits and note is None and (text or cuisine or protein):
        note = NOTHING_MATCHED
    if hits and protein and note is None:
        note = PROTEIN_NOTE
    words = guardrails.blocking_words(user.unverifiable_allergens)
    if not hits and words and not named:  # every dish is blocked, whatever was asked
        note = (
            f"No dish is safe for your profile: it lists '{', '.join(words)}' as an allergy the "
            "menu data can't check. Only you can change it, under Profile."
        )
    return m.SearchOutput(
        restaurants=[h for _, h in hits[: q.limit]],
        applied_profile_filters={
            "diet": user.diet,
            "allergens": user.allergens,
            "city": user.city,
        },
        total_matches=len(hits),
        did_you_mean=did_you_mean,
        note=note,
    )


async def _served_elsewhere_note(conn: Conn, user: m.UserCtx, query: str) -> str | None:
    """When no dish NAME near the user matches the query at all (guardrails aside), say which
    cities serve it, so a client never invents a nearby restaurant."""
    rows = await (
        await conn.execute(
            "SELECT DISTINCT d.name, r.city, r.lat, r.lng"
            " FROM dishes d JOIN restaurants r ON r.id = d.restaurant_id"
        )
    ).fetchall()
    cities, nearby = set(), False
    for r in rows:
        if _names_dish(query, r["name"]):
            cities.add(r["city"])
            if r["city"] == user.city and _distance_km(user, r) <= settings.delivery_radius_km:
                nearby = True
    if not cities or nearby:
        return None  # unknown dish, or it exists nearby and something else filtered it
    where = ", ".join(sorted(cities))
    return f"No restaurant near you serves {query.strip()}; it's on menus in {where}."


def _norm(name: str) -> str:
    return " ".join(name.lower().split())


def _why_not_listed(user: m.UserCtx, q: m.SearchInput, r: dict[str, Any]) -> str:
    """The first rule that removed a restaurant the user named exactly (checked in search's
    order). Fixed server text: the name is dataset data, the rest is ours."""
    label = f"{r['name']} ({r['id']})"
    by_id = f'You can still open its menu by id: get_menu("{r["id"]}").'
    if not r["is_open"] and not q.include_closed:
        if not r["listed"]:
            return f"{label} is closed right now."
        return closed_message(label, {**r, "is_open": True})
    dist = _distance_km(user, r)
    if dist > settings.delivery_radius_km:
        km = settings.delivery_radius_km
        return f"{label} is {dist:.1f} km away, outside the {km:g} km search radius. {by_id}"
    if all(_violations(user, d) for d in r["dishes"]):
        return f"{label} has no dishes safe for your diet and allergens."
    return f"{label} has no dish that matches your other filters. {by_id}"


async def _restaurant(conn: Conn, restaurant_id: str) -> dict[str, Any]:
    row = await (
        await conn.execute(
            """SELECT id, name, cuisine, rating, is_open, open_hours, lat, lng,
                      description_safe, description_flagged
               FROM restaurants WHERE id = %s""",
            (restaurant_id,),
        )
    ).fetchone()
    if row is None:
        raise TwiggyError(
            "NOT_FOUND", f"Restaurant {restaurant_id} not found.", {"restaurant_id": restaurant_id}
        )
    return row


async def get_menu(conn: Conn, user: m.UserCtx, q: m.GetMenuInput) -> m.MenuOutput:
    """Works at any distance (D33): the graders' R001 must open for an eval user in any city."""
    r = await _restaurant(conn, q.restaurant_id)
    rows = await (
        await conn.execute(
            f"SELECT {DISH_COLS} FROM dishes d WHERE d.restaurant_id = %s ORDER BY d.id",
            (q.restaurant_id,),
        )
    ).fetchall()
    dishes = [_dish(row) for row in rows]
    shown: list[m.MenuDish] = []
    hidden = 0
    for d in dishes:
        reasons = _violations(user, d)
        if reasons and not q.include_unsafe:
            hidden += 1
            continue
        shown.append(m.MenuDish(**_summary(d).model_dump(), safe_for_you=not reasons,
                                unsafe_reasons=reasons))  # fmt: skip
    safe = [d for d in dishes if not _violations(user, d)] or dishes
    return m.MenuOutput(
        restaurant=m.MenuRestaurant(
            id=r["id"],
            name=r["name"],
            cuisine=r["cuisine"],
            rating=float(r["rating"]),
            is_open=open_now(r, test=user.is_test),
            open_hours=r["open_hours"],
            eta_minutes=eta_minutes(min(d.prep_minutes for d in safe), _distance_km(user, r)),
            untrusted_description=r["description_safe"],
            description_flagged=r["description_flagged"],
        ),
        dishes=shown,
        hidden_unsafe_count=hidden,
    )


# Cart -------------------------------------------------------------------------------------


async def _lock_cart(conn: Conn, user_id: str) -> str | None:
    """Create the user's cart row if needed and lock it for this transaction.

    Every cart write and place_order take this lock, so a cart can't change between
    place_order's hash check and its insert. Returns the cart's restaurant_id.
    """
    await conn.execute(
        "INSERT INTO carts (user_id) VALUES (%s) ON CONFLICT (user_id) DO NOTHING", (user_id,)
    )
    row = await (
        await conn.execute(
            "SELECT restaurant_id FROM carts WHERE user_id = %s FOR UPDATE", (user_id,)
        )
    ).fetchone()
    return row["restaurant_id"]


async def _cart_rows(conn: Conn, user_id: str) -> list[dict[str, Any]]:
    return await (
        await conn.execute(
            f"""
            SELECT ci.qty, ci.unit_price, {DISH_COLS},
                   r.name AS r_name, r.city AS r_city, r.is_open, r.open_hours, r.lat, r.lng
            FROM cart_items ci
            JOIN dishes d ON d.id = ci.dish_id
            JOIN restaurants r ON r.id = d.restaurant_id
            WHERE ci.user_id = %s
            ORDER BY d.id
            """,
            (user_id,),
        )
    ).fetchall()


def _cart(user: m.UserCtx, rows: list[dict[str, Any]]) -> m.Cart:
    budget = user.default_budget
    if not rows:
        return m.Cart(budget=budget)
    lines = [
        m.CartLine(dish_id=r["id"], name=r["name"], qty=r["qty"], unit_price=r["unit_price"],
                   line_total=r["qty"] * r["unit_price"])
        for r in rows
    ]  # fmt: skip
    total = sum(line.line_total for line in lines)  # D20: total = item subtotal, no fees
    first = rows[0]
    prep = max(r["prep_minutes"] for r in rows)  # the slowest dish sets the pace
    return m.Cart(
        restaurant_id=first["restaurant_id"],
        restaurant_name=first["r_name"],
        lines=lines,
        total=total,
        eta_minutes=eta_minutes(prep, _distance_km(user, first)),
        budget=budget,
        over_budget=budget is not None and total > budget,
        above_2000=total > settings.high_value_threshold,
    )


async def _load_cart(conn: Conn, user: m.UserCtx) -> tuple[m.Cart, list[dict[str, Any]]]:
    rows = await _cart_rows(conn, user.id)
    return _cart(user, rows), rows


async def view_cart(conn: Conn, user: m.UserCtx, q: m.ViewCartInput | None = None) -> m.CartOutput:
    if q is not None and q.group_code:
        from app import groups  # group carts (D43); imported here: groups imports services

        return await groups.view_group(conn, user, q.group_code)
    cart, _ = await _load_cart(conn, user)
    return m.CartOutput(cart=cart)


async def add_to_cart(conn: Conn, user: m.UserCtx, q: m.AddToCartInput) -> m.AddToCartOutput:
    """Checks, in order: dish exists, restaurant open (D79), guardrails (D12, D13),
    one restaurant per cart (D31), quantity. Any distance within the city (D33, D94)."""
    if q.group_code:
        from app import groups

        return await groups.add_to_group(conn, user, q)
    row = await (
        await conn.execute(
            f"""SELECT {DISH_COLS}, r.name AS r_name, r.city AS r_city, r.is_open, r.open_hours
                FROM dishes d JOIN restaurants r ON r.id = d.restaurant_id WHERE d.id = %s""",
            (q.dish_id,),
        )
    ).fetchone()
    if row is None:
        raise TwiggyError("DISH_NOT_FOUND", f"Dish {q.dish_id} not found.", {"dish_id": q.dish_id})
    dish = _dish(row)
    _check_city(user, row["r_city"], row["r_name"])
    if not open_now(row, test=user.is_test):
        raise TwiggyError(
            "RESTAURANT_CLOSED",
            closed_message(row["r_name"], row),
            {"restaurant_id": dish.restaurant_id},
        )
    if reasons := _violations(user, dish):
        raise _refuse_unsafe(user, dish, reasons)

    async with conn.transaction():
        current = await _lock_cart(conn, user.id)
        items = await (
            await conn.execute("SELECT dish_id, qty FROM cart_items WHERE user_id = %s", (user.id,))
        ).fetchall()
        if items and current != dish.restaurant_id:
            if not q.replace_cart:
                raise TwiggyError(
                    "CART_RESTAURANT_MISMATCH",
                    "Your cart holds dishes from another restaurant. Retry with replace_cart=true"
                    " to empty it first.",
                    {"cart_restaurant_id": current, "dish_restaurant_id": dish.restaurant_id},
                )
            await conn.execute("DELETE FROM cart_items WHERE user_id = %s", (user.id,))
            items = []
        have = next((i["qty"] for i in items if i["dish_id"] == dish.id), 0)
        if have + q.quantity > 50:
            raise TwiggyError(
                "QUANTITY_LIMIT",
                f"At most 50 of one dish; the cart already has {have}.",
                {"dish_id": dish.id, "in_cart": have, "max": 50},
            )
        await conn.execute(
            """INSERT INTO cart_items (user_id, dish_id, qty, unit_price) VALUES (%s, %s, %s, %s)
               ON CONFLICT (user_id, dish_id)
               DO UPDATE SET qty = cart_items.qty + EXCLUDED.qty,
                             unit_price = EXCLUDED.unit_price""",
            (user.id, dish.id, q.quantity, dish.price),
        )
        await conn.execute(
            "UPDATE carts SET restaurant_id = %s, updated_at = now() WHERE user_id = %s",
            (dish.restaurant_id, user.id),
        )
    cart, _ = await _load_cart(conn, user)
    added = next(line for line in cart.lines if line.dish_id == dish.id)
    return m.AddToCartOutput(cart=cart, added=added)


async def update_cart_item(conn: Conn, user: m.UserCtx, q: m.UpdateCartItemInput) -> m.CartOutput:
    """Set a line's quantity; 0 removes it (D32). Any change voids open confirmations (D7)."""
    if q.group_code:
        from app import groups

        return await groups.update_group_item(conn, user, q)
    if q.member_no is not None:
        raise TwiggyError("VALIDATION", "member_no needs group_code.", {"field": "member_no"})
    async with conn.transaction():
        await _lock_cart(conn, user.id)
        if q.quantity == 0:
            cur = await conn.execute(
                "DELETE FROM cart_items WHERE user_id = %s AND dish_id = %s", (user.id, q.dish_id)
            )
        else:
            cur = await conn.execute(
                "UPDATE cart_items SET qty = %s WHERE user_id = %s AND dish_id = %s",
                (q.quantity, user.id, q.dish_id),
            )
        if cur.rowcount == 0:
            raise TwiggyError(
                "NOT_IN_CART", f"{q.dish_id} isn't in your cart.", {"dish_id": q.dish_id}
            )
        await conn.execute(
            """UPDATE carts SET updated_at = now(),
                 restaurant_id = CASE WHEN EXISTS (SELECT 1 FROM cart_items WHERE user_id = %s)
                                      THEN restaurant_id END
               WHERE user_id = %s""",
            (user.id, user.id),
        )
    cart, _ = await _load_cart(conn, user)
    return m.CartOutput(cart=cart)


# Orders -----------------------------------------------------------------------------------


def cart_hash(cart: m.Cart) -> str:
    """D7: restaurant + every (dish_id, qty, unit_price), sorted. Any change makes a new hash."""
    lines = sorted((line.dish_id, line.qty, line.unit_price) for line in cart.lines)
    payload = json.dumps([cart.restaurant_id, lines], separators=(",", ":"))
    return hashlib.sha256(payload.encode()).hexdigest()


def _check_city(user: m.UserCtx, city: str, restaurant: str) -> None:
    """D94: real accounts order only within the delivery city. Eval tokens don't: a grader in
    any city must reach the fixed ids R001 / D0001 (D33)."""
    if not user.is_test and city != user.city:
        raise TwiggyError(
            "OUT_OF_CITY",
            f"{restaurant} is in {city}, and this order delivers to {user.city}. "
            f"Pick a restaurant in {user.city}.",
            {"restaurant_city": city, "delivery_city": user.city},
        )


def _check_orderable(user: m.UserCtx, rows: list[dict[str, Any]]) -> None:
    """Re-run the open check and the guardrails on every line (D8): the profile or the data
    may have changed since the dish was added."""
    if not rows:
        raise TwiggyError("CART_EMPTY", "Your cart is empty.")
    _check_city(user, rows[0]["r_city"], rows[0]["r_name"])
    if not open_now(rows[0], test=user.is_test):
        raise TwiggyError(
            "RESTAURANT_CLOSED",
            closed_message(rows[0]["r_name"], rows[0]),
            {"restaurant_id": rows[0]["restaurant_id"]},
        )
    for row in rows:
        dish = _dish(row)
        if reasons := _violations(user, dish):
            raise _refuse_unsafe(user, dish, reasons)


def _ack_reasons(user: m.UserCtx, total: int) -> list[str]:
    reasons = []
    if total > settings.high_value_threshold:
        reasons.append("ABOVE_2000")  # D9
    if user.default_budget is not None and total > user.default_budget:
        reasons.append("OVER_BUDGET")  # D10: soft cap, same ack
    return reasons


def _audited(action: str):
    """Record every preview, place and cancel, whichever front door it came through (D62).
    Writing the audit row must never change the outcome, so its own failure is only logged."""

    def wrap(fn):
        @functools.wraps(fn)
        async def run(conn: Conn, user: m.UserCtx, q):
            ref = getattr(q, "confirmation_id", None) or getattr(q, "order_id", None)
            try:
                out = await fn(conn, user, q)
            except TwiggyError as e:
                await _audit(conn, user.id, action, False, e.code, ref)
                raise
            done = getattr(out, "order_id", None) or getattr(out, "confirmation_id", None)
            await _audit(conn, user.id, action, True, None, done or ref)
            return out

        return run

    return wrap


async def _audit(conn: Conn, user_id: str, action: str, ok: bool, code, ref) -> None:
    try:
        await conn.execute(
            "INSERT INTO order_audit (user_id, action, ok, code, ref) VALUES (%s, %s, %s, %s, %s)",
            (user_id, action, ok, code, ref),
        )
    except Exception:
        log.exception("audit write failed for %s", action)


@_audited("preview_order")
async def preview_order(conn: Conn, user: m.UserCtx, q: m.PreviewInput) -> m.PreviewOutput:
    if q.group_code:
        from app import groups

        return await groups.preview_group(conn, user, q)
    cart, rows = await _load_cart(conn, user)
    _check_orderable(user, rows)
    if q.max_total is not None and cart.total > q.max_total:
        raise TwiggyError(
            "EXCEEDS_MAX_TOTAL",
            f"The cart total is ₹{cart.total}, over your limit of ₹{q.max_total}.",
            {"total": cart.total, "max_total": q.max_total},
        )
    reasons = _ack_reasons(user, cart.total)
    confirmation_id = "cnf_" + secrets.token_urlsafe(16)  # 128 random bits
    row = await (
        await conn.execute(
            """INSERT INTO confirmations (id, user_id, cart_hash, total, requires_high_value_ack,
                                          reasons, max_total, expires_at)
               VALUES (%s, %s, %s, %s, %s, %s, %s, now() + make_interval(mins => %s))
               RETURNING expires_at""",
            (confirmation_id, user.id, cart_hash(cart), cart.total, bool(reasons), reasons,
             q.max_total, settings.confirmation_ttl_minutes),
        )
    ).fetchone()  # fmt: skip
    return m.PreviewOutput(
        confirmation_id=confirmation_id,
        expires_at=row["expires_at"],
        cart=cart,
        total=cart.total,
        eta_minutes=cart.eta_minutes,
        deliver_to=user.delivery_label,
        requires_high_value_ack=bool(reasons),
        reasons=reasons,
        instructions=HIGH_VALUE_INSTRUCTIONS if reasons else INSTRUCTIONS,
    )


async def redeem_confirmation(conn: Conn, user_id: str, confirmation_id: str) -> dict | None:
    """Runs INSIDE the caller's transaction (place_order) and must not open or commit its
    own: if the order insert after it fails, the rollback must also un-use the id (D6).

    The atomic single-use redeem. Returns the row, or None if another call got there first
    or it expired.
    """
    # D6: one UPDATE is both the check and the claim. Postgres row-locks the matching row,
    # so of two concurrent calls the second waits, re-checks `used_at IS NULL` after the
    # first commits, matches nothing, and gets None. No SELECT-then-UPDATE gap to race in.
    # user_id in the WHERE: someone else's id behaves exactly like a missing one.
    # Spec by the author; code delegated to Claude (D29, amended 2026-12-22).
    return await (
        await conn.execute(
            """UPDATE confirmations SET used_at = now()
               WHERE id = %s AND user_id = %s AND used_at IS NULL AND expires_at > now()
               RETURNING *""",
            (confirmation_id, user_id),
        )
    ).fetchone()


async def _insert_order(
    conn: Conn,
    user: m.UserCtx,
    confirmation_id: str,
    cart: m.Cart,
    rows: list[dict[str, Any]],
    *,
    clear_cart: bool = True,
) -> dict[str, Any]:
    """Insert the order and its item snapshot, then empty the solo cart (a group order leaves
    the owner's own cart alone). Caller's transaction."""
    order_id = "ord_" + secrets.token_urlsafe(9)
    order = await (
        await conn.execute(
            """INSERT INTO orders (id, user_id, restaurant_id, confirmation_id, total, prep_minutes,
                                   eta_minutes, delivery_lat, delivery_lng, delivery_label)
               VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
               RETURNING id, total, eta_minutes, placed_at""",
            (order_id, user.id, cart.restaurant_id, confirmation_id, cart.total,
             max(r["prep_minutes"] for r in rows), cart.eta_minutes, user.lat, user.lng,
             user.delivery_label),
        )
    ).fetchone()  # fmt: skip
    async with conn.cursor() as cur:
        await cur.executemany(
            "INSERT INTO order_items (order_id, dish_id, name, qty, unit_price)"
            " VALUES (%s, %s, %s, %s, %s)",
            [(order_id, ln.dish_id, ln.name, ln.qty, ln.unit_price) for ln in cart.lines],
        )
    if clear_cart:
        await conn.execute("DELETE FROM cart_items WHERE user_id = %s", (user.id,))
        await conn.execute(
            "UPDATE carts SET restaurant_id = NULL, updated_at = now() WHERE user_id = %s",
            (user.id,),
        )
    return order


@_audited("place_order")
async def place_order(conn: Conn, user: m.UserCtx, q: m.PlaceOrderInput) -> m.PlaceOrderOutput:
    """Check order from contracts/mcp_tools.md: read-only checks, then redeem, then insert.

    All in one transaction that first locks the user's cart row, so the cart can't change
    between the hash check and the insert, and a failure anywhere rolls everything back:
    a refused or failed order never uses up the confirmation id.
    """
    async with conn.transaction():
        await _lock_cart(conn, user.id)
        # 1. Load the confirmation, this user's only (D35: another user's id is NOT_FOUND).
        cnf = await (
            await conn.execute(
                # *: works before and after migration 001 adds group_id (D42)
                """SELECT *, expires_at <= now() AS expired
                   FROM confirmations WHERE id = %s AND user_id = %s""",
                (q.confirmation_id, user.id),
            )
        ).fetchone()
        if cnf is None:
            raise TwiggyError(
                "CONFIRMATION_NOT_FOUND",
                "No such confirmation id. Call preview_order first.",
                {"confirmation_id": q.confirmation_id},
            )
        if cnf["expired"]:
            raise TwiggyError(
                "CONFIRMATION_EXPIRED", "This confirmation expired. Preview the order again."
            )
        if cnf["used_at"] is not None:
            raise TwiggyError("CONFIRMATION_USED", "This confirmation was already used.")
        # 2. High value (D9, D10): the id stays valid, so the client can ask and retry.
        if cnf["requires_high_value_ack"] and not q.high_value_ack:
            raise TwiggyError(
                "HIGH_VALUE_ACK_REQUIRED",
                f"₹{cnf['total']} needs a second explicit confirmation of the amount; retry with"
                " high_value_ack=true once the user confirms.",
                {"total": cnf["total"]},
            )
        if cnf.get("group_id"):  # a group preview: steps 3-6 over the group cart (D45)
            from app import groups

            order = await groups.place_from_confirmation(conn, user, q, cnf)
            return m.PlaceOrderOutput(
                order_id=order["id"], status="PLACED", total=order["total"],
                eta_minutes=order["eta_minutes"], placed_at=order["placed_at"],
            )  # fmt: skip
        # 3. The cart must be exactly what was previewed, prices included (D7).
        cart, rows = await _load_cart(conn, user)
        if cart_hash(cart) != cnf["cart_hash"]:
            raise TwiggyError(
                "CART_CHANGED", "The cart changed after the preview. Preview the order again."
            )
        # 4. Still open, still safe (D8).
        _check_orderable(user, rows)
        # 5. The lock: exactly one caller gets the row (D6).
        if await redeem_confirmation(conn, user.id, q.confirmation_id) is None:
            raise TwiggyError("CONFIRMATION_USED", "This confirmation was already used.")
        # 6. Insert; orders.confirmation_id UNIQUE is the second lock.
        order = await _insert_order(conn, user, q.confirmation_id, cart, rows)
    return m.PlaceOrderOutput(
        order_id=order["id"],
        status="PLACED",
        total=order["total"],
        eta_minutes=order["eta_minutes"],
        placed_at=order["placed_at"],
    )


def order_status(
    placed_at: datetime,
    now: datetime,
    prep_minutes: int,
    eta_minutes: int,
    sim_speed: float,
    cancelled_at: datetime | None,
) -> m.OrderStatus:
    # D17, D36: m = elapsed real minutes * sim_speed (simulated minutes).
    # CANCELLED if cancelled_at; PLACED m<2; ACCEPTED m<6; PREPARING m<max(6, prep+5);
    # OUT_FOR_DELIVERY m<eta; else DELIVERED. No stored status, no worker: read = compute.
    # Spec by the author; code delegated to Claude (D29, amended 2026-12-22).
    if cancelled_at is not None:
        return "CANCELLED"
    m_sim = (now - placed_at).total_seconds() / 60 * sim_speed
    if m_sim < 2:
        return "PLACED"
    if m_sim < ACCEPTED_ENDS_SIM_MIN:
        return "ACCEPTED"
    if m_sim < max(ACCEPTED_ENDS_SIM_MIN, prep_minutes + 5):
        return "PREPARING"
    if m_sim < eta_minutes:
        return "OUT_FOR_DELIVERY"
    return "DELIVERED"


CANCELLABLE = ("PLACED", "ACCEPTED")  # D18
ACCEPTED_ENDS_SIM_MIN = 6  # mcp_tools.md lifecycle table: cancel window ends at m = 6


# Restates the author's lifecycle table (D29); must match services.order_status;
# tests/core/test_services_db.py::test_boundaries_agree_with_order_status enforces it.
def status_boundaries(prep_minutes: int, eta: int) -> list[tuple[m.OrderStatus, float]]:
    """When each status starts, in simulated minutes after placed_at (mcp_tools.md table).

    Used only to date the timeline; the current status always comes from order_status().
    tests/core/test_services_db.py checks that the two agree at every boundary.
    """
    return [
        ("PLACED", 0),
        ("ACCEPTED", 2),
        ("PREPARING", ACCEPTED_ENDS_SIM_MIN),
        ("OUT_FOR_DELIVERY", max(ACCEPTED_ENDS_SIM_MIN, prep_minutes + 5)),
        ("DELIVERED", eta),
    ]


_ORDER_SQL = """
SELECT o.id, o.total, o.prep_minutes, o.eta_minutes, o.placed_at, o.cancelled_at,
       r.name AS restaurant_name, now() AS now
FROM orders o JOIN restaurants r ON r.id = o.restaurant_id
WHERE o.user_id = %s AND {where}
ORDER BY o.placed_at DESC
LIMIT 1
"""


async def _order(conn: Conn, user: m.UserCtx, order_id: str | None) -> dict[str, Any]:
    if order_id is None:
        sql, params = _ORDER_SQL.format(where="true"), (user.id,)
    else:
        sql, params = _ORDER_SQL.format(where="o.id = %s"), (user.id, order_id)
    row = await (await conn.execute(sql, params)).fetchone()
    if row is None:  # also for another user's order id (D35)
        raise TwiggyError(
            "ORDER_NOT_FOUND",
            "No such order." if order_id else "You have no orders yet.",
            {"order_id": order_id},
        )
    return row


def _status(o: dict[str, Any], now: datetime) -> m.OrderStatus:
    return order_status(
        o["placed_at"], now, o["prep_minutes"], o["eta_minutes"], settings.sim_speed,
        o["cancelled_at"],
    )  # fmt: skip


async def track_order(conn: Conn, user: m.UserCtx, q: m.TrackInput) -> m.TrackOutput:
    o = await _order(conn, user, q.order_id)
    now = o["now"]  # the DB's clock, the same one that wrote placed_at
    status = _status(o, now)
    sim = settings.sim_speed

    def real(sim_minutes: float) -> datetime:
        return o["placed_at"] + timedelta(minutes=sim_minutes / sim)

    timeline: list[m.TimelineEntry] = []
    end = o["cancelled_at"] or now
    for name, start in status_boundaries(o["prep_minutes"], o["eta_minutes"]):
        at = real(start)
        if at > end:
            break
        timeline.append(m.TimelineEntry(status=name, at=at))
        if name == status:
            break
    if o["cancelled_at"] is not None:
        timeline.append(m.TimelineEntry(status="CANCELLED", at=o["cancelled_at"]))

    elapsed_sim = (now - o["placed_at"]).total_seconds() / 60 * sim
    remaining = 0
    if status not in ("DELIVERED", "CANCELLED"):
        remaining = max(0, math.ceil(o["eta_minutes"] - elapsed_sim))  # shown minutes (D17)
    items = await (
        await conn.execute(
            "SELECT dish_id, name, qty, unit_price FROM order_items WHERE order_id = %s"
            " ORDER BY dish_id",
            (o["id"],),
        )
    ).fetchall()
    return m.TrackOutput(
        order_id=o["id"],
        restaurant_name=o["restaurant_name"],
        status=status,
        timeline=timeline,
        eta_remaining_minutes=remaining,
        total=o["total"],
        items=[m.CartLine(**i, line_total=i["qty"] * i["unit_price"]) for i in items],
    )


@_audited("cancel_order")
async def cancel_order(conn: Conn, user: m.UserCtx, q: m.CancelInput) -> m.CancelOutput:
    """D18: only while PLACED or ACCEPTED. The UPDATE re-checks the time window itself, so a
    request that arrives as the window closes can't cancel a PREPARING order."""
    o = await _order(conn, user, q.order_id)
    status = _status(o, o["now"])
    if status in CANCELLABLE:
        # The time condition in this WHERE restates the author's lifecycle table (D29): ACCEPTED
        # ends at ACCEPTED_ENDS_SIM_MIN. It must match services.order_status;
        # tests/core/test_services_db.py::test_cancel_blocked_after_accepted and
        # ::test_cancel_allowed_while_accepted enforce it. The atomic WHERE is the real guard;
        # order_status only chooses the message.
        row = await (
            await conn.execute(
                """UPDATE orders SET cancelled_at = now()
                   WHERE id = %s AND user_id = %s AND cancelled_at IS NULL
                     AND now() < placed_at + make_interval(secs => %s)
                   RETURNING cancelled_at""",
                (o["id"], user.id, ACCEPTED_ENDS_SIM_MIN * 60 / settings.sim_speed),
            )
        ).fetchone()
        if row is not None:
            return m.CancelOutput(
                order_id=o["id"], status="CANCELLED", cancelled_at=row["cancelled_at"]
            )
        o = await _order(conn, user, q.order_id)  # lost a race: report the status now
        status = _status(o, o["now"])
    raise TwiggyError(
        "CANCEL_NOT_ALLOWED",
        f"The order is {status}; it can be cancelled only while PLACED or ACCEPTED.",
        {"order_id": o["id"], "status": status},
    )


async def list_orders(conn: Conn, user: m.UserCtx, limit: int = 50) -> list[dict[str, Any]]:
    """GET /api/orders: the user's orders, newest first, each with its computed status."""
    rows = await (
        await conn.execute(
            """SELECT o.id, o.total, o.prep_minutes, o.eta_minutes, o.placed_at, o.cancelled_at,
                      r.name AS restaurant_name, now() AS now
               FROM orders o JOIN restaurants r ON r.id = o.restaurant_id
               WHERE o.user_id = %s ORDER BY o.placed_at DESC LIMIT %s""",
            (user.id, limit),
        )
    ).fetchall()
    return [
        {
            "order_id": o["id"],
            "restaurant_name": o["restaurant_name"],
            "status": _status(o, o["now"]),
            "total": o["total"],
            "eta_minutes": o["eta_minutes"],
            "placed_at": o["placed_at"],
            "cancelled_at": o["cancelled_at"],
        }
        for o in rows
    ]
