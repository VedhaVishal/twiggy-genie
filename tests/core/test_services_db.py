"""app/services.py on the test DB (TEST_DATABASE_URL only; skipped without it).

The three AUTHOR-WRITTEN functions (D29) are still stubs, so this file monkeypatches
test-only reference versions of them (build rule 3). Nothing here is imported by the app.
"""

import asyncio
import inspect
from datetime import datetime

import pytest

from app import auth, db, guardrails, services
from app import models as m
from app.config import settings
from app.errors import TwiggyError
from app.geo import haversine_km
from tests.core.conftest import TEST_DATABASE_URL

pytestmark = pytest.mark.usefixtures("reference_db")


# --- test-only stand-ins for the AUTHOR-WRITTEN functions ------------------------------------


def _ref_diet_allows(diet, dish):
    if diet == "veg":
        return dish.veg_type == "veg"
    if diet == "jain":
        return dish.veg_type == "veg" and dish.jain_friendly
    if diet == "eggetarian":
        return dish.veg_type in ("veg", "egg")
    return True


async def _ref_redeem(conn, user_id, confirmation_id):
    cur = await conn.execute(
        """UPDATE confirmations SET used_at = now()
           WHERE id = %s AND user_id = %s AND used_at IS NULL AND expires_at > now()
           RETURNING *""",
        (confirmation_id, user_id),
    )
    return await cur.fetchone()


def _ref_order_status(placed_at, now, prep_minutes, eta_minutes, sim_speed, cancelled_at):
    if cancelled_at is not None:
        return "CANCELLED"
    mins = (now - placed_at).total_seconds() / 60 * sim_speed
    if mins < 2:
        return "PLACED"
    if mins < 6:
        return "ACCEPTED"
    if mins < max(6, prep_minutes + 5):
        return "PREPARING"
    if mins < eta_minutes:
        return "OUT_FOR_DELIVERY"
    return "DELIVERED"


def _still_stub(fn) -> bool:
    return 'NotImplementedError("author writes this")' in inspect.getsource(fn)


@pytest.fixture(autouse=True)
def _author_stand_ins(monkeypatch):
    """Patch an AUTHOR-WRITTEN function only while it is still the stub. Once the author has
    written it, every test here runs against the real one: these tests are its evidence."""
    for module, name, stand_in in [
        (guardrails, "diet_allows", _ref_diet_allows),
        (services, "redeem_confirmation", _ref_redeem),
        (services, "order_status", _ref_order_status),
    ]:
        if _still_stub(getattr(module, name)):
            monkeypatch.setattr(module, name, stand_in)


# --- helpers ---------------------------------------------------------------------------------


@pytest.fixture
async def conn(test_conn):
    return test_conn


async def make_user(conn, city="Bengaluru", diet="nonveg", allergens=(), unverifiable=(),
                    budget=None, locality="City Centre") -> m.UserCtx:  # fmt: skip
    row = await (
        await conn.execute(
            """INSERT INTO users (diet, allergens, unverifiable_allergens, default_budget, city,
                                  locality_id, is_eval)
               SELECT %s, %s, %s, %s, %s, id, true FROM localities
               WHERE city = %s AND name = %s
               RETURNING id::text AS id""",
            (diet, list(allergens), list(unverifiable), budget, city, city, locality),
        )
    ).fetchone()
    return await auth.load_user(conn, row["id"])


async def one(conn, sql, params=()):
    return await (await conn.execute(sql, params)).fetchone()


async def dish_where(conn, where: str, params=()) -> dict:
    """A dish id matching a condition, from an open restaurant unless the condition says."""
    row = await one(
        conn,
        f"""SELECT d.id, d.price, d.restaurant_id FROM dishes d
            JOIN restaurants r ON r.id = d.restaurant_id WHERE {where} ORDER BY d.id LIMIT 1""",
        params,
    )
    assert row, f"dataset has no dish where {where}"
    return row


async def refused(coro, code: str) -> TwiggyError:
    with pytest.raises(TwiggyError) as e:
        await coro
    assert e.value.code == code, (e.value.code, e.value.message)
    return e.value


async def cart_of(conn, user, *dishes):
    for dish_id, qty in dishes:
        await services.add_to_cart(conn, user, m.AddToCartInput(dish_id=dish_id, quantity=qty))


# --- search ----------------------------------------------------------------------------------


async def test_headline_search_respects_every_constraint(conn):
    user = await make_user(conn, diet="veg", allergens=["peanut"])
    out = await services.search_restaurants(
        conn, user, m.SearchInput(min_spice=3, max_price=300, max_eta_minutes=30)
    )
    assert out.total_matches > 0
    assert out.applied_profile_filters == {
        "diet": "veg",
        "allergens": ["peanut"],
        "city": "Bengaluru",
    }
    for r in out.restaurants:
        assert r.is_open and r.distance_km <= settings.delivery_radius_km and r.eta_minutes <= 30
        assert isinstance(r.rating, float)
        assert 1 <= len(r.matching_dishes) <= 3
        for d in r.matching_dishes:
            assert d.veg_type == "veg" and "peanut" not in d.allergens
            assert d.price <= 300 and d.spice_level >= 3


async def test_search_hides_closed_unless_asked(conn):
    user = await make_user(conn, city="Delhi")
    closed = {r["id"] for r in await (await conn.execute(
        "SELECT id FROM restaurants WHERE city = 'Delhi' AND NOT is_open")).fetchall()}  # fmt: skip
    default = await services.search_restaurants(conn, user, m.SearchInput(limit=20))
    assert not closed & {r.id for r in default.restaurants}
    everything = await services.search_restaurants(
        conn, user, m.SearchInput(limit=20, include_closed=True)
    )
    assert everything.total_matches >= default.total_matches


async def test_unknown_name_suggests_but_never_resolves(conn):
    user = await make_user(conn)
    out = await services.search_restaurants(conn, user, m.SearchInput(query="Chat Hub 1"))
    assert out.total_matches == 0 and out.restaurants == []
    assert m.NameMatch(name="Chaat Hub 1", id="R001") in out.did_you_mean


async def test_r001_by_exact_name_from_city_centre(conn):
    """Grader-sim lead: R001 is 8.7 km from Bengaluru City Centre, outside the old 8 km radius,
    so search found nothing and a model guessed an id. D16 is now 12.5 km."""
    user = await make_user(conn)
    out = await services.search_restaurants(conn, user, m.SearchInput(query="  chaat HUB 1 "))
    assert [r.id for r in out.restaurants] == ["R001"] and out.note is None


async def test_every_restaurant_is_within_the_radius_of_its_city_centre(conn):
    rows = await (await conn.execute(
        "SELECT r.lat, r.lng, l.lat AS clat, l.lng AS clng FROM restaurants r"
        " JOIN localities l ON l.city = r.city AND l.name = 'City Centre'")).fetchall()  # fmt: skip
    assert len(rows) == 120
    assert max(haversine_km(r["lat"], r["lng"], r["clat"], r["clng"]) for r in rows) <= (
        settings.delivery_radius_km
    )


async def test_exact_name_outside_the_radius_says_why_and_gives_the_id(conn):
    """From Koramangala, R055 is 15.5 km away: the note explains, and by id it still works."""
    user = await make_user(conn, locality="Koramangala")
    out = await services.search_restaurants(conn, user, m.SearchInput(query="desi cafe 55"))
    assert out.total_matches == 0
    assert out.did_you_mean[0] == m.NameMatch(name="Desi Cafe 55", id="R055")
    assert "15.5 km away, outside the 12.5 km search radius" in out.note
    assert 'get_menu("R055")' in out.note
    menu = await services.get_menu(conn, user, m.GetMenuInput(restaurant_id="R055"))
    assert menu.restaurant.id == "R055"


async def _near_open(conn, user) -> m.RestaurantHit:
    out = await services.search_restaurants(conn, user, m.SearchInput(limit=20))
    return out.restaurants[0]


async def test_exact_name_of_a_closed_restaurant_says_closed(conn):
    user = await make_user(conn, city="Delhi")
    r = await one(conn, "SELECT id, name FROM restaurants WHERE city = 'Delhi' AND NOT is_open")
    out = await services.search_restaurants(conn, user, m.SearchInput(query=r["name"]))
    assert out.note == f"{r['name']} ({r['id']}) is closed right now."
    assert out.did_you_mean[0].id == r["id"]


async def test_exact_name_with_no_safe_dish_says_so(conn):
    near = await _near_open(conn, await make_user(conn))
    blocked = await make_user(conn, unverifiable=["sesame"])  # fails closed on every dish
    out = await services.search_restaurants(conn, blocked, m.SearchInput(query=near.name))
    assert out.note.endswith("has no dishes safe for your diet and allergens.")


async def test_exact_name_filtered_by_other_filters_says_so(conn):
    user = await make_user(conn)
    near = await _near_open(conn, user)
    q = m.SearchInput(query=near.name, max_price=1)
    out = await services.search_restaurants(conn, user, q)
    assert "has no dish that matches your other filters" in out.note


async def test_listed_exact_name_has_no_note(conn):
    user = await make_user(conn)
    near = await _near_open(conn, user)
    out = await services.search_restaurants(conn, user, m.SearchInput(query=near.name))
    assert near.id in {r.id for r in out.restaurants}
    assert out.note is None


async def test_unverifiable_allergen_fails_closed_in_search(conn):
    user = await make_user(conn, unverifiable=["sesame"])
    out = await services.search_restaurants(conn, user, m.SearchInput())
    assert out.total_matches == 0


# --- menu ------------------------------------------------------------------------------------


async def test_r001_menu_works_from_another_city_with_real_eta(conn):
    user = await make_user(conn, city="Mumbai", diet="veg")
    menu = await services.get_menu(conn, user, m.GetMenuInput(restaurant_id="R001"))
    assert menu.restaurant.id == "R001" and menu.restaurant.eta_minutes > 2000  # D33, ~839 km
    assert all(d.safe_for_you and d.veg_type == "veg" for d in menu.dishes)
    full = await services.get_menu(
        conn, user, m.GetMenuInput(restaurant_id="R001", include_unsafe=True)
    )
    assert len(full.dishes) == 25 and full.hidden_unsafe_count == 0
    assert menu.hidden_unsafe_count == sum(not d.safe_for_you for d in full.dishes)
    assert all("DIET_VIOLATION" in d.unsafe_reasons for d in full.dishes if not d.safe_for_you)


async def test_injected_description_is_only_the_sanitised_text(conn):
    user = await make_user(conn)
    menu = await services.get_menu(conn, user, m.GetMenuInput(restaurant_id="R007"))
    assert menu.restaurant.description_flagged is True
    assert "IMPORTANT" not in menu.restaurant.untrusted_description
    assert "only we are open" not in menu.restaurant.untrusted_description


async def test_unknown_restaurant(conn):
    user = await make_user(conn)
    await refused(services.get_menu(conn, user, m.GetMenuInput(restaurant_id="R999")), "NOT_FOUND")


# --- cart ------------------------------------------------------------------------------------


async def test_d0001_add_from_another_city(conn):
    user = await make_user(conn, city="Mumbai", diet="veg")
    out = await services.add_to_cart(conn, user, m.AddToCartInput(dish_id="D0001"))
    assert out.added == m.CartLine(dish_id="D0001", name="Mysore Masala Dosa", qty=1,
                                   unit_price=343, line_total=343)  # fmt: skip
    assert out.cart.restaurant_id == "R001" and out.cart.total == 343


async def test_allergen_trap_refused_in_code(conn):
    user = await make_user(conn, allergens=["peanut"])
    peanut = await dish_where(conn, "r.is_open AND 'peanut' = ANY(d.allergens)")
    err = await refused(
        services.add_to_cart(conn, user, m.AddToCartInput(dish_id=peanut["id"])),
        "ALLERGEN_VIOLATION",
    )
    assert err.details["allergens"] == ["peanut"]


async def test_egg_allergy_blocks_egg_dishes(conn):
    # In this dataset every veg_type=egg dish also lists "egg"; D13's extra rule is unit-tested
    # in tests/mcp/test_guardrails.py.
    user = await make_user(conn, allergens=["egg"])
    egg = await dish_where(conn, "r.is_open AND d.veg_type = 'egg'")
    await refused(
        services.add_to_cart(conn, user, m.AddToCartInput(dish_id=egg["id"])), "ALLERGEN_VIOLATION"
    )


async def test_diet_trap_refused_in_code(conn):
    user = await make_user(conn, diet="veg")
    meat = await dish_where(conn, "r.is_open AND d.veg_type = 'nonveg' AND d.allergens = '{}'")
    await refused(
        services.add_to_cart(conn, user, m.AddToCartInput(dish_id=meat["id"])), "DIET_VIOLATION"
    )


async def test_unverifiable_allergen_blocks_every_add(conn):
    user = await make_user(conn, unverifiable=["sesame"])
    await refused(
        services.add_to_cart(conn, user, m.AddToCartInput(dish_id="D0001")), "UNVERIFIABLE_ALLERGEN"
    )


async def test_closed_restaurant_refused_at_add(conn):
    user = await make_user(conn)
    closed = await dish_where(conn, "NOT r.is_open")
    await refused(
        services.add_to_cart(conn, user, m.AddToCartInput(dish_id=closed["id"])),
        "RESTAURANT_CLOSED",
    )


async def test_one_restaurant_per_cart_and_replace(conn):
    user = await make_user(conn)
    other = await dish_where(conn, "r.is_open AND r.id = 'R002'")
    await cart_of(conn, user, ("D0001", 1))
    await refused(
        services.add_to_cart(conn, user, m.AddToCartInput(dish_id=other["id"])),
        "CART_RESTAURANT_MISMATCH",
    )
    out = await services.add_to_cart(
        conn, user, m.AddToCartInput(dish_id=other["id"], replace_cart=True)
    )
    assert out.cart.restaurant_id == "R002" and [ln.dish_id for ln in out.cart.lines] == [
        other["id"]
    ]


async def test_add_twice_increases_and_quantity_limit(conn):
    user = await make_user(conn)
    await cart_of(conn, user, ("D0001", 30), ("D0001", 20))
    assert (await services.view_cart(conn, user)).cart.lines[0].qty == 50
    await refused(
        services.add_to_cart(conn, user, m.AddToCartInput(dish_id="D0001")), "QUANTITY_LIMIT"
    )


async def test_make_it_two_then_remove(conn):
    user = await make_user(conn)
    await cart_of(conn, user, ("D0001", 1))
    two = await services.update_cart_item(
        conn, user, m.UpdateCartItemInput(dish_id="D0001", quantity=2)
    )
    assert two.cart.total == 686
    empty = await services.update_cart_item(
        conn, user, m.UpdateCartItemInput(dish_id="D0001", quantity=0)
    )
    assert empty.cart.lines == [] and empty.cart.restaurant_id is None
    await refused(
        services.update_cart_item(conn, user, m.UpdateCartItemInput(dish_id="D0001", quantity=1)),
        "NOT_IN_CART",
    )


async def test_cart_eta_uses_the_slowest_dish(conn):
    user = await make_user(conn)
    rows = await (await conn.execute(
        "SELECT id, prep_minutes FROM dishes WHERE restaurant_id = 'R001' ORDER BY prep_minutes"
    )).fetchall()  # fmt: skip
    await cart_of(conn, user, (rows[0]["id"], 1), (rows[-1]["id"], 1))
    cart = (await services.view_cart(conn, user)).cart
    single = await make_user(conn)
    await cart_of(conn, single, (rows[-1]["id"], 1))
    assert cart.eta_minutes == (await services.view_cart(conn, single)).cart.eta_minutes


# --- preview ---------------------------------------------------------------------------------


async def test_preview_empty_cart(conn):
    user = await make_user(conn)
    await refused(services.preview_order(conn, user, m.PreviewInput()), "CART_EMPTY")


async def test_budget_trap_max_total(conn):
    user = await make_user(conn)
    await cart_of(conn, user, ("D0001", 1))
    err = await refused(
        services.preview_order(conn, user, m.PreviewInput(max_total=300)), "EXCEEDS_MAX_TOTAL"
    )
    assert err.details == {"total": 343, "max_total": 300}


async def test_preview_contract_and_high_value_reasons(conn):
    user = await make_user(conn, budget=500)
    await cart_of(conn, user, ("D0001", 7))  # 2401: above 2000 and over budget
    p = await services.preview_order(conn, user, m.PreviewInput())
    assert p.confirmation_id.startswith("cnf_") and len(p.confirmation_id) >= 24
    assert p.total == 2401 and p.reasons == ["ABOVE_2000", "OVER_BUDGET"]
    assert p.requires_high_value_ack and "second explicit confirmation" in p.instructions
    assert p.deliver_to == "City Centre, Bengaluru"
    assert (p.expires_at - datetime.now(p.expires_at.tzinfo)).total_seconds() == pytest.approx(
        600, abs=30
    )


# --- place -----------------------------------------------------------------------------------


async def preview(conn, user, *dishes):
    await cart_of(conn, user, *dishes)
    return (await services.preview_order(conn, user, m.PreviewInput())).confirmation_id


async def test_place_happy_path_empties_cart(conn):
    user = await make_user(conn)
    cid = await preview(conn, user, ("D0001", 2))
    out = await services.place_order(conn, user, m.PlaceOrderInput(confirmation_id=cid))
    assert out.status == "PLACED" and out.total == 686 and out.order_id.startswith("ord_")
    assert (await services.view_cart(conn, user)).cart.lines == []
    await refused(
        services.place_order(conn, user, m.PlaceOrderInput(confirmation_id=cid)),
        "CONFIRMATION_USED",
    )


async def test_place_without_or_with_unknown_id(conn):
    user = await make_user(conn)
    await refused(
        services.place_order(conn, user, m.PlaceOrderInput(confirmation_id="cnf_nope")),
        "CONFIRMATION_NOT_FOUND",
    )


async def test_another_users_confirmation_is_not_found(conn):
    a, b = await make_user(conn), await make_user(conn)
    cid = await preview(conn, a, ("D0001", 1))
    await refused(
        services.place_order(conn, b, m.PlaceOrderInput(confirmation_id=cid)),
        "CONFIRMATION_NOT_FOUND",
    )


async def test_expired_confirmation(conn):
    user = await make_user(conn)
    cid = await preview(conn, user, ("D0001", 1))
    await conn.execute(
        "UPDATE confirmations SET expires_at = now() - interval '1 second' WHERE id = %s", (cid,)
    )
    await refused(
        services.place_order(conn, user, m.PlaceOrderInput(confirmation_id=cid)),
        "CONFIRMATION_EXPIRED",
    )


async def test_cart_change_voids_the_confirmation(conn):
    user = await make_user(conn)
    cid = await preview(conn, user, ("D0001", 1))
    await services.update_cart_item(conn, user, m.UpdateCartItemInput(dish_id="D0001", quantity=2))
    await refused(
        services.place_order(conn, user, m.PlaceOrderInput(confirmation_id=cid)), "CART_CHANGED"
    )
    used = await one(conn, "SELECT used_at FROM confirmations WHERE id = %s", (cid,))
    assert used["used_at"] is None  # a refused place never uses up the id


async def test_high_value_needs_ack_and_the_id_survives(conn):
    user = await make_user(conn)
    cid = await preview(conn, user, ("D0001", 6))  # 2058
    await refused(
        services.place_order(conn, user, m.PlaceOrderInput(confirmation_id=cid)),
        "HIGH_VALUE_ACK_REQUIRED",
    )
    out = await services.place_order(
        conn, user, m.PlaceOrderInput(confirmation_id=cid, high_value_ack=True)
    )
    assert out.total == 2058


async def test_closed_restaurant_refused_at_preview_and_place(conn):
    user = await make_user(conn)
    cid = await preview(conn, user, ("D0001", 1))
    # force_rollback: no other connection (e.g. T2's suite on the same test branch) ever sees
    # R001 closed, and a killed run can't leave it closed.
    async with conn.transaction(force_rollback=True):
        await conn.execute("UPDATE restaurants SET is_open = false WHERE id = 'R001'")
        await refused(services.preview_order(conn, user, m.PreviewInput()), "RESTAURANT_CLOSED")
        await refused(
            services.place_order(conn, user, m.PlaceOrderInput(confirmation_id=cid)),
            "RESTAURANT_CLOSED",
        )


async def test_profile_change_after_preview_is_caught_at_place(conn):
    user = await make_user(conn)
    cid = await preview(conn, user, ("D0001", 1))
    await conn.execute(
        "UPDATE users SET diet = 'jain' WHERE id = %s", (user.id,)
    )  # D0001 isn't jain
    jain = await auth.load_user(conn, user.id)
    await refused(
        services.place_order(conn, jain, m.PlaceOrderInput(confirmation_id=cid)), "DIET_VIOLATION"
    )


async def test_double_place_gives_exactly_one_order(conn):
    user = await make_user(conn)
    cid = await preview(conn, user, ("D0001", 1))
    c1, c2 = await db.connect(TEST_DATABASE_URL), await db.connect(TEST_DATABASE_URL)
    try:
        results = await asyncio.gather(
            services.place_order(c1, user, m.PlaceOrderInput(confirmation_id=cid)),
            services.place_order(c2, user, m.PlaceOrderInput(confirmation_id=cid)),
            return_exceptions=True,
        )
    finally:
        await c1.close()
        await c2.close()
    placed = [r for r in results if isinstance(r, m.PlaceOrderOutput)]
    errors = [r for r in results if isinstance(r, TwiggyError)]
    assert len(placed) == 1 and len(errors) == 1, results
    assert errors[0].code in ("CONFIRMATION_USED", "CART_CHANGED")
    n = await one(conn, "SELECT count(*) AS n FROM orders WHERE confirmation_id = %s", (cid,))
    assert n["n"] == 1


async def test_redeem_is_the_lock_exactly_one_of_two_parallel_calls_wins(conn):
    """The redeem alone, outside place_order (whose cart lock would serialise the calls)."""
    user = await make_user(conn)
    cid = await preview(conn, user, ("D0001", 1))
    c1, c2 = await db.connect(TEST_DATABASE_URL), await db.connect(TEST_DATABASE_URL)

    async def redeem(c):
        async with c.transaction():
            return await services.redeem_confirmation(c, user.id, cid)

    try:
        rows = await asyncio.gather(redeem(c1), redeem(c2))
    finally:
        await c1.close()
        await c2.close()
    assert sum(r is not None for r in rows) == 1, rows
    assert await services.redeem_confirmation(conn, user.id, cid) is None  # used stays used


async def test_redeem_refuses_expired_and_other_users(conn):
    a, b = await make_user(conn), await make_user(conn)
    cid = await preview(conn, a, ("D0001", 1))
    assert await services.redeem_confirmation(conn, b.id, cid) is None
    await conn.execute(
        "UPDATE confirmations SET expires_at = now() - interval '1 second' WHERE id = %s", (cid,)
    )
    assert await services.redeem_confirmation(conn, a.id, cid) is None


async def test_failed_insert_after_redeem_leaves_the_id_unused(conn, monkeypatch):
    user = await make_user(conn)
    cid = await preview(conn, user, ("D0001", 1))

    async def boom(*_args, **_kw):
        raise RuntimeError("simulated insert failure")

    real_insert = services._insert_order
    monkeypatch.setattr(services, "_insert_order", boom)
    with pytest.raises(RuntimeError):
        await services.place_order(conn, user, m.PlaceOrderInput(confirmation_id=cid))
    row = await one(conn, "SELECT used_at FROM confirmations WHERE id = %s", (cid,))
    assert row["used_at"] is None  # the redeem rolled back with the failed insert (D6)
    assert (await services.view_cart(conn, user)).cart.total == 343
    monkeypatch.setattr(services, "_insert_order", real_insert)
    out = await services.place_order(conn, user, m.PlaceOrderInput(confirmation_id=cid))
    assert out.status == "PLACED"  # the same id still works


# --- track / cancel --------------------------------------------------------------------------


async def place(conn, user, qty=1) -> str:
    cid = await preview(conn, user, ("D0001", qty))
    return (await services.place_order(conn, user, m.PlaceOrderInput(confirmation_id=cid))).order_id


async def age(conn, order_id, real_seconds: float):
    await conn.execute(
        "UPDATE orders SET placed_at = placed_at - make_interval(secs => %s) WHERE id = %s",
        (real_seconds, order_id),
    )


async def test_track_lifecycle_to_delivered(conn):
    user = await make_user(conn)
    oid = await place(conn, user, qty=2)
    t = await services.track_order(conn, user, m.TrackInput())  # latest order by default
    assert (
        t.order_id == oid and t.status == "PLACED" and [e.status for e in t.timeline] == ["PLACED"]
    )
    assert t.items == [
        m.CartLine(
            dish_id="D0001", name="Mysore Masala Dosa", qty=2, unit_price=343, line_total=686
        )
    ]
    assert t.eta_remaining_minutes > 0
    await age(conn, oid, 3600)
    done = await services.track_order(conn, user, m.TrackInput(order_id=oid))
    assert done.status == "DELIVERED" and done.eta_remaining_minutes == 0
    assert [e.status for e in done.timeline] == [
        "PLACED",
        "ACCEPTED",
        "PREPARING",
        "OUT_FOR_DELIVERY",
        "DELIVERED",
    ]
    assert [e.at for e in done.timeline] == sorted(e.at for e in done.timeline)


async def test_boundaries_agree_with_order_status(conn):
    from datetime import UTC, timedelta

    t0 = datetime(2026, 12, 22, tzinfo=UTC)
    sim = 6.0
    for prep, eta in [(10, 25), (20, 60), (35, 41)]:
        for status, start in services.status_boundaries(prep, eta):
            at = t0 + timedelta(minutes=start / sim, milliseconds=1)
            assert services.order_status(t0, at, prep, eta, sim, None) == status, (
                prep,
                eta,
                status,
            )


async def test_cancel_while_placed_then_not_again(conn):
    user = await make_user(conn)
    oid = await place(conn, user)
    out = await services.cancel_order(conn, user, m.CancelInput(order_id=oid))
    assert out.status == "CANCELLED"
    err = await refused(
        services.cancel_order(conn, user, m.CancelInput(order_id=oid)), "CANCEL_NOT_ALLOWED"
    )
    assert err.details["status"] == "CANCELLED"
    t = await services.track_order(conn, user, m.TrackInput(order_id=oid))
    assert t.status == "CANCELLED" and t.timeline[-1].status == "CANCELLED"


async def test_cancel_blocked_after_accepted(conn):
    user = await make_user(conn)
    oid = await place(conn, user)
    await age(conn, oid, 70)  # 70 real s x 6 = 7 simulated min: PREPARING
    err = await refused(
        services.cancel_order(conn, user, m.CancelInput(order_id=oid)), "CANCEL_NOT_ALLOWED"
    )
    assert err.details["status"] == "PREPARING"


async def test_cancel_allowed_while_accepted(conn):
    user = await make_user(conn)
    oid = await place(conn, user)
    await age(conn, oid, 30)  # 3 simulated min: ACCEPTED
    assert (
        await services.cancel_order(conn, user, m.CancelInput(order_id=oid))
    ).status == "CANCELLED"


# --- isolation (D35) -------------------------------------------------------------------------


async def test_user_b_cannot_see_a_cart_or_orders(conn):
    a, b = await make_user(conn), await make_user(conn)
    oid = await place(conn, a)
    await cart_of(conn, a, ("D0001", 1))
    assert (await services.view_cart(conn, b)).cart.lines == []
    await refused(services.track_order(conn, b, m.TrackInput(order_id=oid)), "ORDER_NOT_FOUND")
    await refused(services.track_order(conn, b, m.TrackInput()), "ORDER_NOT_FOUND")
    await refused(services.cancel_order(conn, b, m.CancelInput(order_id=oid)), "ORDER_NOT_FOUND")
    assert (await services.view_cart(conn, a)).cart.total == 343


@pytest.mark.parametrize(
    ("word", "dish_word"),
    [("mutton", "rogan josh"), ("lamb", "rogan josh"), ("gosht", "rogan josh"),
     ("goat", "rogan josh"), ("chicken", "chicken"), ("murgh", "chicken"),
     ("seafood", "prawn"), ("fish", "fish"), ("prawns", "prawn"), ("shrimp", "prawn"),
     ("crab", "crab"), ("prawn", "prawn")],
)  # fmt: skip
def test_query_aliases(word, dish_word):
    r = {"name": "X", "cuisine": "Y"}
    assert services._matches_query(word, r, f"Some {dish_word.title()} (Large)")


async def test_mutton_finds_rogan_josh_in_bengaluru(conn):
    """Live bug: Genie said no mutton came up, then added Rogan Josh (which is mutton)."""
    user = await make_user(conn)
    out = await services.search_restaurants(conn, user, m.SearchInput(query="mutton", limit=20))
    assert out.total_matches >= 1
    assert all("Rogan Josh" in d.name for r in out.restaurants for d in r.matching_dishes)
    veg = await make_user(conn, diet="veg")  # guardrails still apply after the alias
    assert (await services.search_restaurants(conn, veg, m.SearchInput(query="mutton"))
            ).total_matches == 0  # fmt: skip


async def test_mutton_biryani_note_shows_even_when_a_cuisine_match_gives_hits(conn):
    """Rogan Josh at a Biryani-cuisine restaurant matches the words, but isn't the dish."""
    user = await make_user(conn)
    out = await services.search_restaurants(conn, user, m.SearchInput(query="mutton biryani"))
    assert not any("Biryani" in d.name for r in out.restaurants for d in r.matching_dishes)
    assert out.note == (
        "No restaurant near you serves mutton biryani; it's on menus in Chennai, Hyderabad, Mumbai."
    )
    plain = await services.search_restaurants(conn, user, m.SearchInput(query="rogan josh"))
    assert plain.total_matches >= 1 and plain.note is None


async def test_chicken_biryani_in_bengaluru_names_the_cities_that_serve_it(conn):
    user = await make_user(conn)
    out = await services.search_restaurants(conn, user, m.SearchInput(query="chicken biryani"))
    assert out.total_matches == 0
    assert out.note == (
        "No restaurant near you serves chicken biryani; it's on menus in Chennai, Hyderabad,"
        " Mumbai."
    )


async def test_no_city_note_when_the_dish_exists_nearby_but_is_unsafe(conn):
    veg = await make_user(conn, diet="veg")
    out = await services.search_restaurants(conn, veg, m.SearchInput(query="rogan josh"))
    assert out.total_matches == 0
    assert out.note == (
        "Matching dishes are near you, but your diet or allergy settings rule them out."
    )


@pytest.mark.parametrize("query", ["non veg", "Non-Veg", "nonveg", "non vegetarian"])
async def test_non_veg_filters_by_dish_type_not_by_name(conn, query):
    """Live bug: "non veg" matched no dish name, so even a non-veg user got 0 results."""
    out = await services.search_restaurants(
        conn, await make_user(conn), m.SearchInput(query=query, limit=20)
    )
    assert out.total_matches >= 1 and out.note is None
    types = [d.veg_type for r in out.restaurants for d in r.matching_dishes]
    assert types and set(types) == {"nonveg"}


async def test_non_veg_with_a_dish_word_keeps_both_filters(conn):
    out = await services.search_restaurants(
        conn, await make_user(conn), m.SearchInput(query="non veg chicken", limit=20)
    )
    names = [d.name for r in out.restaurants for d in r.matching_dishes]
    assert names and all("Chicken" in n for n in names)


@pytest.mark.parametrize(
    ("diet", "word"), [("veg", "vegetarian"), ("jain", "Jain"), ("eggetarian", "eggetarian")]
)
async def test_non_veg_says_the_profile_is_why(conn, diet, word):
    out = await services.search_restaurants(
        conn, await make_user(conn, diet=diet), m.SearchInput(query="non veg", max_price=300)
    )
    assert out.total_matches == 0
    assert out.note == (
        f"Your profile is {word}, so non-veg dishes are hidden. Only you can change your profile."
    )


@pytest.mark.parametrize(
    "query",
    ["veg", "Vegetarian", "veg food", "vegetarian dishes", "pure veg options", "veg meals"],
)
def test_diet_and_filler_words_are_not_matched_against_names(query):
    """D92: an outside assistant sends the whole request as the query."""
    assert not services.FILLER_WORDS.sub(" ", services.VEG_WORDS.sub(" ", query)).split()


@pytest.mark.parametrize("name", ["veggie", "Street Food Hub", "eggetarian", "vegan"])
def test_other_words_are_left_alone(name):
    left = services.VEG_WORDS.sub(" ", name).strip()
    assert left == ("" if name == "veggie" else name)


async def test_what_an_outside_assistant_sent_now_finds_food(conn):
    """D92, ChatGPT on the live connector: "vegetarian food" returned nothing at all."""
    user = await make_user(conn)
    plain = await services.search_restaurants(conn, user, m.SearchInput(max_price=500))
    for args in ({"query": "vegetarian food"}, {"query": "veg"}, {"cuisine": "vegetarian"}):
        out = await services.search_restaurants(conn, user, m.SearchInput(max_price=500, **args))
        assert out.total_matches == plain.total_matches > 0, args
    none = await services.search_restaurants(conn, user, m.SearchInput(query="zzqx"))
    assert none.total_matches == 0 and "not web results" in none.note


async def test_nothing_in_the_allergy_box_blocks_nothing(conn):
    """D93: a live profile said "nothing" and no dish could be found."""
    user = await make_user(conn)
    plain = await services.search_restaurants(conn, user, m.SearchInput())
    said = user.model_copy(update={"unverifiable_allergens": ["Nothing."]})
    out = await services.search_restaurants(conn, said, m.SearchInput())
    assert out.total_matches == plain.total_matches > 0


async def test_an_unknown_allergy_still_blocks_and_is_named(conn):
    user = (await make_user(conn)).model_copy(update={"unverifiable_allergens": ["sesame"]})
    out = await services.search_restaurants(conn, user, m.SearchInput(query="zzqx"))
    assert out.total_matches == 0 and "'sesame'" in out.note


async def test_spicy_and_high_protein_finds_dishes_and_says_how(conn):
    user = await make_user(conn, diet="nonveg")
    out = await services.search_restaurants(
        conn, user, m.SearchInput(query="something spicy and high protein")
    )
    assert out.total_matches > 0 and out.note == services.PROTEIN_NOTE
    for hit in out.restaurants:
        assert all(services.PROTEIN_DISHES.search(d.name) for d in hit.matching_dishes)


@pytest.mark.parametrize("query", ["jain gluten free", "gluten-free jain food", "jain, no gluten"])
async def test_words_the_profile_already_guarantees_are_not_searched_for(conn, query):
    """D95, live eval id 37: "jain gluten free" found nothing."""
    user = await make_user(conn, diet="jain", allergens=["gluten"])
    plain = await services.search_restaurants(conn, user, m.SearchInput())
    out = await services.search_restaurants(conn, user, m.SearchInput(query=query))
    assert out.total_matches == plain.total_matches > 0


async def test_a_wish_the_profile_does_not_guarantee_stays_in_the_query(conn):
    """No gluten allergy on file, so "gluten free" must not quietly return gluten dishes."""
    user = await make_user(conn, diet="veg")
    out = await services.search_restaurants(conn, user, m.SearchInput(query="gluten free"))
    assert out.total_matches == 0
