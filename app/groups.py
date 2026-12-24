"""Group orders (bonus, D43-D45). Owner: core.

The owner creates a group cart and shares a join link; friends join and add their own lines.
Every line is checked against the ADDER's profile and the OWNER's (the owner pays and
receives), at add, preview and place. Only the owner previews and places, through the same
single-use confirmation id as a solo cart; the group hash covers every member's lines, so a
friend adding after the preview makes place_order refuse with CART_CHANGED.

Separate tables from the solo cart (D43): the graded solo path doesn't change. Every write
locks the group row (FOR UPDATE), like _lock_cart does for a solo cart.
"""

import hashlib
import json
import os
import secrets
import unicodedata
from datetime import datetime
from typing import Any

from app import auth
from app import models as m
from app.config import settings
from app.errors import TwiggyError
from app.guardrails import sanitize_description
from app.hours import closed_message, open_now
from app.services import (
    DISH_COLS,
    HIGH_VALUE_INSTRUCTIONS,
    INSTRUCTIONS,
    Conn,
    _ack_reasons,
    _cart,
    _check_city,
    _dish,
    _insert_order,
    _refuse_unsafe,
    _status,
    _violations,
    redeem_confirmation,
    search_restaurants,
)

GROUP_TTL_HOURS = 2  # D44
MAX_MEMBERS = 10
MAX_LINES = 40


def join_url(code: str) -> str:
    """Absolute on Vercel (MCP clients need a link a human can open), relative otherwise."""
    base = os.environ.get("PUBLIC_URL", "").rstrip("/")
    if not base and os.environ.get("VERCEL_PROJECT_PRODUCTION_URL"):
        base = "https://" + os.environ["VERCEL_PROJECT_PRODUCTION_URL"]
    return f"{base}/g/{code}"


# Loading ------------------------------------------------------------------------------------


async def _group(conn: Conn, code: str, *, lock: bool = False) -> dict[str, Any]:
    row = await (
        await conn.execute(
            "SELECT *, now() AS now FROM group_carts WHERE code = %s"
            + (" FOR UPDATE" if lock else ""),
            (code,),
        )
    ).fetchone()
    if row is None:
        raise TwiggyError("GROUP_NOT_FOUND", "No such group.", {})
    return row


def _effective_status(g: dict[str, Any]) -> str:
    if g["status"] == "OPEN" and g["expires_at"] <= g["now"]:
        return "EXPIRED"
    return g["status"]


def _require_open(g: dict[str, Any]) -> None:
    status = _effective_status(g)
    if status == "EXPIRED":
        raise TwiggyError("GROUP_EXPIRED", "This group order has expired.", {})
    if status != "OPEN":
        raise TwiggyError("GROUP_CLOSED", "This group order is closed.", {"status": status})


async def _members(conn: Conn, group_id: str) -> list[dict[str, Any]]:
    return await (
        await conn.execute(
            """SELECT gm.user_id::text AS user_id, gm.member_no, u.display_name
               FROM group_members gm JOIN users u ON u.id = gm.user_id
               WHERE gm.group_id = %s ORDER BY gm.member_no""",
            (group_id,),
        )
    ).fetchall()


def _name_shaped(text: str) -> bool:
    """Short, a few words, letters (any script), digits and name punctuation only."""
    return (
        len(text) <= 30
        and len(text.split()) <= 4
        and all(unicodedata.category(c)[0] in "LMN" or c in " .'-" for c in text)
    )


def _name(member: dict[str, Any]) -> str:
    """A display name is another person's free text that reaches the model: one line only, and
    anything that reads like an instruction, or too unlike a name, is replaced (D14)."""
    name = " ".join(
        "".join(c if c.isprintable() else " " for c in member["display_name"] or "").split()
    )
    if not name or not _name_shaped(name) or sanitize_description(name)[1]:
        return f"Guest {member['member_no']}"
    return name


async def _require_member(conn: Conn, g: dict[str, Any], user: m.UserCtx) -> list[dict]:
    """Returns the member list; a non-member gets GROUP_NOT_FOUND (P5)."""
    members = await _members(conn, g["id"])
    if not any(mb["user_id"] == user.id for mb in members):
        raise TwiggyError("GROUP_NOT_FOUND", "No such group.", {})
    return members


def _require_owner(g: dict[str, Any], user: m.UserCtx) -> None:
    if str(g["owner_id"]) != user.id:
        raise TwiggyError(
            "NOT_GROUP_OWNER", "Only the group's owner can do this.", {"group_id": g["id"]}
        )


async def _rows(conn: Conn, group_id: str) -> list[dict[str, Any]]:
    """One row per member line, with the dish and restaurant columns _cart needs."""
    return await (
        await conn.execute(
            f"""
            SELECT gi.adder_id::text AS adder_id, gi.qty, gi.unit_price, {DISH_COLS},
                   r.name AS r_name, r.city AS r_city, r.is_open, r.open_hours, r.lat, r.lng,
                   gm.member_no, u.display_name
            FROM group_cart_items gi
            JOIN dishes d ON d.id = gi.dish_id
            JOIN restaurants r ON r.id = d.restaurant_id
            JOIN group_members gm ON gm.group_id = gi.group_id AND gm.user_id = gi.adder_id
            JOIN users u ON u.id = gi.adder_id
            WHERE gi.group_id = %s
            ORDER BY gm.member_no, d.id
            """,
            (group_id,),
        )
    ).fetchall()


def _merged(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Per-dish rows for the Cart: what the order will contain (order_items merges, D43)."""
    by_dish: dict[str, dict[str, Any]] = {}
    for r in rows:
        if r["id"] in by_dish:
            by_dish[r["id"]]["qty"] += r["qty"]
        else:
            by_dish[r["id"]] = dict(r)
    return [by_dish[k] for k in sorted(by_dish)]


async def _owner(conn: Conn, g: dict[str, Any]) -> m.UserCtx:
    return await auth.load_user(conn, str(g["owner_id"]))


async def _info(
    conn: Conn, g: dict[str, Any], viewer: m.UserCtx, rows: list[dict[str, Any]]
) -> m.GroupInfo:
    members = await _members(conn, g["id"])
    restaurant_name = rows[0]["r_name"] if rows else None
    order_status = None
    if g["order_id"]:
        o = await (
            await conn.execute(
                "SELECT placed_at, prep_minutes, eta_minutes, cancelled_at, now() AS now"
                " FROM orders WHERE id = %s",
                (g["order_id"],),
            )
        ).fetchone()
        order_status = _status(o, o["now"])
    subtotal: dict[str, int] = {}
    lines = []
    for r in rows:
        subtotal[r["adder_id"]] = subtotal.get(r["adder_id"], 0) + r["qty"] * r["unit_price"]
        lines.append(
            m.GroupLine(
                dish_id=r["id"], name=r["name"], qty=r["qty"], unit_price=r["unit_price"],
                line_total=r["qty"] * r["unit_price"], member_no=r["member_no"],
                added_by=_name(r), mine=r["adder_id"] == viewer.id,
            )
        )  # fmt: skip
    owner_id = str(g["owner_id"])
    return m.GroupInfo(
        group_id=g["id"],
        owner_name=next(_name(mb) for mb in members if mb["user_id"] == owner_id),
        you_are_owner=viewer.id == owner_id,
        restaurant_id=g["restaurant_id"],
        restaurant_name=restaurant_name,
        status=_effective_status(g),
        expires_at=g["expires_at"],
        order_id=g["order_id"],
        order_status=order_status,
        members=[
            m.GroupMember(
                member_no=mb["member_no"],
                name=_name(mb),
                is_owner=mb["user_id"] == owner_id,
                subtotal=subtotal.get(mb["user_id"], 0),
            )
            for mb in members
        ],
        lines=lines,
    )


async def _snapshot(conn: Conn, code: str, viewer: m.UserCtx) -> tuple[m.Cart, m.GroupInfo]:
    g = await _group(conn, code)
    rows = await _rows(conn, g["id"])
    owner = await _owner(conn, g)
    return _cart(owner, _merged(rows)), await _info(conn, g, viewer, rows)


async def _touch(conn: Conn, group_id: str) -> None:
    """Every change bumps updated_at (the SSE stream watches it) and releases the restaurant
    when the group is empty."""
    await conn.execute(
        """UPDATE group_carts SET updated_at = now(),
             restaurant_id = CASE WHEN EXISTS (SELECT 1 FROM group_cart_items WHERE group_id = %s)
                                  THEN restaurant_id END
           WHERE id = %s""",
        (group_id, group_id),
    )


# Guardrails: the adder AND the owner (D45) -----------------------------------------------------


def _refuse_for(who: str, user: m.UserCtx, dish: m.Dish, reasons: list[str]) -> TwiggyError:
    err = _refuse_unsafe(user, dish, reasons)
    err.details["profile"] = who
    if who == "owner":
        # Reveal only what explains the refusal: the one clashing allergen or the diet.
        if err.code == "ALLERGEN_VIOLATION":
            clash = ", ".join(err.details["allergens"])
            err.message = (
                f"{dish.id} ({dish.name}) contains {clash}, which the group owner can't have."
            )
        elif err.code == "DIET_VIOLATION":
            err.message = (
                f"{dish.id} ({dish.name}) isn't allowed on the group owner's {user.diet} diet."
            )
        else:
            err.message = (
                "The group owner's profile lists an allergen the menu data can't rule out, so"
                " no dish can be added to this group."
            )
    return err


def _check_line(adder: m.UserCtx, owner: m.UserCtx, dish: m.Dish) -> None:
    if reasons := _violations(adder, dish):
        raise _refuse_for("yours", adder, dish, reasons)
    if adder.id != owner.id and (reasons := _violations(owner, dish)):
        raise _refuse_for("owner", owner, dish, reasons)


async def _check_orderable(conn: Conn, owner: m.UserCtx, rows: list[dict[str, Any]]) -> None:
    """Preview and place: every line against its adder's CURRENT profile and the owner's
    (profiles can change after adding), plus the open check."""
    if not rows:
        raise TwiggyError("CART_EMPTY", "The group cart is empty.")
    _check_city(owner, rows[0]["r_city"], rows[0]["r_name"])
    if not open_now(rows[0], test=owner.is_test):
        raise TwiggyError(
            "RESTAURANT_CLOSED",
            closed_message(rows[0]["r_name"], rows[0]),
            {"restaurant_id": rows[0]["restaurant_id"]},
        )
    # The caller here is always the owner, so the owner's own rules are "yours".
    adders: dict[str, m.UserCtx] = {owner.id: owner}
    for r in rows:
        dish = _dish(r)
        if reasons := _violations(owner, dish):
            err = _refuse_for("yours", owner, dish, reasons)
            err.details["member_no"] = r["member_no"]
            raise err
        if r["adder_id"] not in adders:
            adders[r["adder_id"]] = await auth.load_user(conn, r["adder_id"])
        if reasons := _violations(adders[r["adder_id"]], dish):
            # The member's profile changed after adding: name the line, not their allergens.
            err = _refuse_for("member", adders[r["adder_id"]], dish, reasons)
            err.details = {"dish_id": dish.id, "profile": "member", "member_no": r["member_no"],
                           "reasons": reasons}  # fmt: skip
            err.message = (
                f"{dish.id} ({dish.name}), added by {_name(r)}, is no longer safe for their"
                " profile. Remove it (update_cart_item with member_no) and preview again."
            )
            raise err


def group_hash(group_id: str, restaurant_id: str | None, rows: list[dict[str, Any]]) -> str:
    """D45: like cart_hash (D7), over every member's lines, so any member's change voids it."""
    lines = sorted((r["adder_id"], r["id"], r["qty"], r["unit_price"]) for r in rows)
    payload = json.dumps(["group", group_id, restaurant_id, lines], separators=(",", ":"))
    return hashlib.sha256(payload.encode()).hexdigest()


# Operations -----------------------------------------------------------------------------------


async def create_group_order(conn: Conn, user: m.UserCtx) -> m.CreateGroupOutput:
    """Idempotent: the owner's OPEN group comes back with its code (D44)."""
    async with conn.transaction():
        await conn.execute(
            "UPDATE group_carts SET status = 'CLOSED', updated_at = now()"
            " WHERE owner_id = %s AND status = 'OPEN' AND expires_at <= now()",
            (user.id,),
        )
        await conn.execute(
            """INSERT INTO group_carts (id, code, owner_id, expires_at)
               VALUES (%s, %s, %s, now() + make_interval(hours => %s))
               ON CONFLICT (owner_id) WHERE status = 'OPEN' DO NOTHING""",
            ("grp_" + secrets.token_urlsafe(9), secrets.token_urlsafe(16), user.id,
             GROUP_TTL_HOURS),
        )  # fmt: skip
        g = await (
            await conn.execute(
                "SELECT *, now() AS now FROM group_carts WHERE owner_id = %s AND status = 'OPEN'",
                (user.id,),
            )
        ).fetchone()
        await conn.execute(
            "INSERT INTO group_members (group_id, user_id, member_no) VALUES (%s, %s, 1)"
            " ON CONFLICT DO NOTHING",
            (g["id"], user.id),
        )
    rows = await _rows(conn, g["id"])
    return m.CreateGroupOutput(
        group=await _info(conn, g, user, rows),
        join_code=g["code"],
        join_url=join_url(g["code"]),
        expires_at=g["expires_at"],
    )


async def join_group_order(conn: Conn, user: m.UserCtx, q: m.JoinGroupInput) -> m.JoinGroupOutput:
    async with conn.transaction():
        g = await _group(conn, q.code, lock=True)
        members = await _members(conn, g["id"])
        if not any(mb["user_id"] == user.id for mb in members):  # idempotent for a member
            _require_open(g)
            if len(members) >= MAX_MEMBERS:
                raise TwiggyError(
                    "GROUP_FULL", f"This group already has {MAX_MEMBERS} members.", {}
                )
            await conn.execute(
                "INSERT INTO group_members (group_id, user_id, member_no) VALUES (%s, %s, %s)",
                (g["id"], user.id, max(mb["member_no"] for mb in members) + 1),
            )
            await _touch(conn, g["id"])
    _, info = await _snapshot(conn, q.code, user)
    return m.JoinGroupOutput(group=info)


async def group_restaurants(conn: Conn, user: m.UserCtx, code: str) -> m.SearchOutput:
    """What the group page offers: places that deliver to the OWNER, filtered for the
    member looking (D94)."""
    g = await _group(conn, code)
    await _require_member(conn, g, user)
    owner = await _owner(conn, g)
    there = user.model_copy(update={"city": owner.city, "lat": owner.lat, "lng": owner.lng})
    return await search_restaurants(conn, there, m.SearchInput(limit=10))


async def view_group(conn: Conn, user: m.UserCtx, code: str) -> m.CartOutput:
    g = await _group(conn, code)
    await _require_member(conn, g, user)
    cart, info = await _snapshot(conn, code, user)
    return m.CartOutput(cart=cart, group=info)


async def close_group(conn: Conn, user: m.UserCtx, code: str) -> m.JoinGroupOutput:
    async with conn.transaction():
        g = await _group(conn, code, lock=True)
        await _require_member(conn, g, user)
        _require_owner(g, user)
        if g["status"] != "OPEN":
            raise TwiggyError(
                "GROUP_CLOSED", "This group order is closed.", {"status": g["status"]}
            )
        await conn.execute(
            "UPDATE group_carts SET status = 'CLOSED', updated_at = now() WHERE id = %s", (g["id"],)
        )
    _, info = await _snapshot(conn, code, user)
    return m.JoinGroupOutput(group=info)


async def add_to_group(conn: Conn, user: m.UserCtx, q: m.AddToCartInput) -> m.AddToCartOutput:
    if q.replace_cart:
        raise TwiggyError(
            "VALIDATION", "replace_cart can't be used with a group cart.", {"field": "replace_cart"}
        )
    row = await (
        await conn.execute(
            f"""SELECT {DISH_COLS}, r.name AS r_name, r.city AS r_city, r.is_open, r.open_hours
                FROM dishes d JOIN restaurants r ON r.id = d.restaurant_id WHERE d.id = %s""",
            (q.dish_id,),
        )
    ).fetchone()
    async with conn.transaction():
        g = await _group(conn, q.group_code, lock=True)
        await _require_member(conn, g, user)
        _require_open(g)
        if row is None:
            raise TwiggyError(
                "DISH_NOT_FOUND", f"Dish {q.dish_id} not found.", {"dish_id": q.dish_id}
            )
        dish = _dish(row)
        owner = await _owner(conn, g)  # the group delivers to the owner (D94)
        _check_city(owner, row["r_city"], row["r_name"])
        if not open_now(row, test=user.is_test):
            raise TwiggyError(
                "RESTAURANT_CLOSED",
                closed_message(row["r_name"], row),
                {"restaurant_id": dish.restaurant_id},
            )
        _check_line(user, owner, dish)
        lines = await (
            await conn.execute(
                "SELECT adder_id::text AS adder_id, dish_id, qty, unit_price"
                " FROM group_cart_items WHERE group_id = %s",
                (g["id"],),
            )
        ).fetchall()
        if lines and g["restaurant_id"] != dish.restaurant_id:
            raise TwiggyError(
                "CART_RESTAURANT_MISMATCH",
                "This group is ordering from another restaurant.",
                {
                    "cart_restaurant_id": g["restaurant_id"],
                    "dish_restaurant_id": dish.restaurant_id,
                },  # fmt: skip
            )
        mine = next(
            (ln for ln in lines if ln["adder_id"] == user.id and ln["dish_id"] == dish.id), None
        )
        have = mine["qty"] if mine else 0
        if have + q.quantity > 50:
            raise TwiggyError(
                "QUANTITY_LIMIT",
                f"At most 50 of one dish; you already have {have}.",
                {"dish_id": dish.id, "in_cart": have, "max": 50},
            )
        if mine is None and len(lines) >= MAX_LINES:
            raise TwiggyError(
                "QUANTITY_LIMIT",
                f"A group cart holds at most {MAX_LINES} lines.",
                {"max_lines": MAX_LINES},
            )
        # One price per dish per group, so the per-dish merge is well defined (D43).
        price = next((ln["unit_price"] for ln in lines if ln["dish_id"] == dish.id), dish.price)
        await conn.execute(
            """INSERT INTO group_cart_items (group_id, adder_id, dish_id, qty, unit_price)
               VALUES (%s, %s, %s, %s, %s)
               ON CONFLICT (group_id, adder_id, dish_id)
               DO UPDATE SET qty = group_cart_items.qty + EXCLUDED.qty""",
            (g["id"], user.id, dish.id, q.quantity, price),
        )
        await conn.execute(
            "UPDATE group_carts SET restaurant_id = %s WHERE id = %s", (dish.restaurant_id, g["id"])
        )
        await _touch(conn, g["id"])
    cart, info = await _snapshot(conn, q.group_code, user)
    line = next(ln for ln in info.lines if ln.mine and ln.dish_id == dish.id)
    added = m.CartLine(**line.model_dump(include=set(m.CartLine.model_fields)))
    return m.AddToCartOutput(cart=cart, added=added, group=info)


async def update_group_item(conn: Conn, user: m.UserCtx, q: m.UpdateCartItemInput) -> m.CartOutput:
    """Members change their own lines; the owner can also remove (not resize) anyone's (D45)."""
    async with conn.transaction():
        g = await _group(conn, q.group_code, lock=True)
        members = await _require_member(conn, g, user)
        _require_open(g)
        target = user.id
        if q.member_no is not None:
            _require_owner(g, user)
            if q.quantity != 0:
                raise TwiggyError(
                    "VALIDATION",
                    "The owner can only remove a member's line (quantity 0).",
                    {"field": "quantity"},
                )
            target = next((mb["user_id"] for mb in members if mb["member_no"] == q.member_no), None)
        if q.quantity == 0:
            cur = await conn.execute(
                "DELETE FROM group_cart_items"
                " WHERE group_id = %s AND adder_id = %s AND dish_id = %s",
                (g["id"], target, q.dish_id),
            )
        else:
            cur = await conn.execute(
                "UPDATE group_cart_items SET qty = %s"
                " WHERE group_id = %s AND adder_id = %s AND dish_id = %s",
                (q.quantity, g["id"], target, q.dish_id),
            )
        if target is None or cur.rowcount == 0:
            raise TwiggyError(
                "NOT_IN_CART",
                f"{q.dish_id} isn't in that line of the group cart.",
                {"dish_id": q.dish_id},
            )
        await _touch(conn, g["id"])
    cart, info = await _snapshot(conn, q.group_code, user)
    return m.CartOutput(cart=cart, group=info)


async def preview_group(conn: Conn, user: m.UserCtx, q: m.PreviewInput) -> m.PreviewOutput:
    async with conn.transaction():
        g = await _group(conn, q.group_code, lock=True)
        await _require_member(conn, g, user)
        _require_owner(g, user)
        _require_open(g)
        rows = await _rows(conn, g["id"])
        await _check_orderable(conn, user, rows)
        cart = _cart(user, _merged(rows))
        if q.max_total is not None and cart.total > q.max_total:
            raise TwiggyError(
                "EXCEEDS_MAX_TOTAL",
                f"The group total is ₹{cart.total}, over your limit of ₹{q.max_total}.",
                {"total": cart.total, "max_total": q.max_total},
            )
        reasons = _ack_reasons(user, cart.total)
        confirmation_id = "cnf_" + secrets.token_urlsafe(16)
        row = await (
            await conn.execute(
                """INSERT INTO confirmations (id, user_id, cart_hash, total,
                       requires_high_value_ack, reasons, max_total, expires_at, group_id)
                   VALUES (%s, %s, %s, %s, %s, %s, %s, now() + make_interval(mins => %s), %s)
                   RETURNING expires_at""",
                (confirmation_id, user.id, group_hash(g["id"], g["restaurant_id"], rows),
                 cart.total, bool(reasons), reasons, q.max_total,
                 settings.confirmation_ttl_minutes, g["id"]),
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


async def place_from_confirmation(
    conn: Conn, user: m.UserCtx, q: m.PlaceOrderInput, cnf: dict[str, Any]
) -> dict[str, Any]:
    """Steps 3-6 of place_order for a group confirmation, inside place_order's transaction
    (steps 1-2 already ran there). Returns the inserted order row."""
    g = await (
        await conn.execute(
            "SELECT *, now() AS now FROM group_carts WHERE id = %s FOR UPDATE", (cnf["group_id"],)
        )
    ).fetchone()
    _require_open(g)  # read-only, before the redeem: a fixable refusal keeps the id
    rows = await _rows(conn, g["id"])
    if group_hash(g["id"], g["restaurant_id"], rows) != cnf["cart_hash"]:
        raise TwiggyError(
            "CART_CHANGED", "The group cart changed after the preview. Preview the order again."
        )
    await _check_orderable(conn, user, rows)
    if await redeem_confirmation(conn, user.id, q.confirmation_id) is None:
        raise TwiggyError("CONFIRMATION_USED", "This confirmation was already used.")
    merged = _merged(rows)
    order = await _insert_order(
        conn, user, q.confirmation_id, _cart(user, merged), merged, clear_cart=False
    )
    await conn.execute("UPDATE orders SET group_id = %s WHERE id = %s", (g["id"], order["id"]))
    await conn.execute(
        "UPDATE group_carts SET status = 'PLACED', order_id = %s, updated_at = now() WHERE id = %s",
        (order["id"], g["id"]),
    )
    return order


async def change_marker(conn: Conn, code: str) -> tuple[datetime, str] | None:
    """What the SSE stream polls: (updated_at, effective status)."""
    g = await (
        await conn.execute("SELECT *, now() AS now FROM group_carts WHERE code = %s", (code,))
    ).fetchone()
    return (g["updated_at"], _effective_status(g)) if g else None
