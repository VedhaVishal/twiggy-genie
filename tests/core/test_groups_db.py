"""Group orders (D43-D45) on the test DB: join link, per-member guardrails, owner-only
preview/place through the same confirmation id, CART_CHANGED on a late add, close, expiry."""

import pytest

from app import auth, groups, services
from app import models as m
from app.errors import TwiggyError
from tests.core.conftest import needs_test_db
from tests.core.test_services_db import dish_where, make_user, one, refused

pytestmark = needs_test_db

R001_VEG = "d.restaurant_id = 'R001' AND d.veg_type = 'veg' AND d.allergens = '{}'"


@pytest.fixture
async def conn(test_conn):
    return test_conn


async def other_veg(conn) -> str:
    return (await dish_where(conn, R001_VEG + " AND d.id <> 'D0001'"))["id"]


async def group_of(conn, owner, *friends) -> str:
    code = (await groups.create_group_order(conn, owner)).join_code
    for f in friends:
        await groups.join_group_order(conn, f, m.JoinGroupInput(code=code))
    return code


def add(conn, user, code, dish, qty=1, **kw):
    q = m.AddToCartInput(dish_id=dish, quantity=qty, group_code=code, **kw)
    return services.add_to_cart(conn, user, q)


def update(conn, user, code, dish, qty, member_no=None):
    q = m.UpdateCartItemInput(dish_id=dish, quantity=qty, group_code=code, member_no=member_no)
    return services.update_cart_item(conn, user, q)


def preview(conn, user, code):
    return services.preview_order(conn, user, m.PreviewInput(group_code=code))


def place(conn, user, cid):
    return services.place_order(
        conn, user, m.PlaceOrderInput(confirmation_id=cid, high_value_ack=True)
    )


# --- create and join -------------------------------------------------------------------------


async def test_create_is_idempotent_with_a_128_bit_code(conn):
    owner = await make_user(conn)
    first = await groups.create_group_order(conn, owner)
    again = await groups.create_group_order(conn, owner)
    assert first.join_code == again.join_code and len(first.join_code) == 22  # 16 bytes
    assert first.join_url.endswith("/g/" + first.join_code)
    assert first.group.you_are_owner and first.group.status == "OPEN"
    assert [mb.member_no for mb in first.group.members] == [1]


async def test_join_is_idempotent_and_non_members_see_nothing(conn):
    owner, friend, stranger = [await make_user(conn) for _ in range(3)]
    code = await group_of(conn, owner, friend)
    again = await groups.join_group_order(conn, friend, m.JoinGroupInput(code=code))
    assert [mb.member_no for mb in again.group.members] == [1, 2]
    assert again.group.members[1].name == "Guest 2" and not again.group.you_are_owner
    await refused(groups.join_group_order(conn, stranger, m.JoinGroupInput(code="nope")),
                  "GROUP_NOT_FOUND")  # fmt: skip
    await refused(groups.view_group(conn, stranger, code), "GROUP_NOT_FOUND")
    await refused(add(conn, stranger, code, "D0001"), "GROUP_NOT_FOUND")


async def test_group_is_full_at_ten_members(conn):
    owner = await make_user(conn)
    code = await group_of(conn, owner, *[await make_user(conn) for _ in range(9)])
    await refused(
        groups.join_group_order(conn, await make_user(conn), m.JoinGroupInput(code=code)),
        "GROUP_FULL",
    )


# --- adding: the adder's rules AND the owner's -------------------------------------------------


async def test_a_line_must_suit_the_adder_and_the_owner(conn):
    owner = await make_user(conn, diet="veg")
    friend = await make_user(conn, diet="nonveg", allergens=["peanut"])
    code = await group_of(conn, owner, friend)
    meat = await dish_where(conn, "d.restaurant_id = 'R001' AND d.veg_type = 'nonveg'")
    e = await refused(add(conn, friend, code, meat["id"]), "DIET_VIOLATION")
    assert e.details["profile"] == "owner" and "group owner's veg diet" in e.message
    nut = await dish_where(conn, "d.restaurant_id = 'R001' AND 'peanut' = ANY(d.allergens)")
    e = await refused(add(conn, friend, code, nut["id"]), "ALLERGEN_VIOLATION")
    assert e.details["profile"] == "yours"


async def test_the_owners_unverifiable_allergen_blocks_every_add(conn):
    owner = await make_user(conn, unverifiable=["sesame"])
    friend = await make_user(conn)
    code = await group_of(conn, owner, friend)
    e = await refused(add(conn, friend, code, "D0001"), "UNVERIFIABLE_ALLERGEN")
    assert e.details["profile"] == "owner" and "sesame" not in e.message  # minimum revealed


async def test_first_line_fixes_the_restaurant_and_replace_cart_is_refused(conn):
    owner, friend = await make_user(conn), await make_user(conn)
    code = await group_of(conn, owner, friend)
    await add(conn, owner, code, "D0001")
    elsewhere = (await dish_where(conn, "d.restaurant_id = 'R002' AND d.allergens = '{}'"))["id"]
    await refused(add(conn, friend, code, elsewhere), "CART_RESTAURANT_MISMATCH")
    await refused(add(conn, friend, code, elsewhere, replace_cart=True), "VALIDATION")
    await update(conn, owner, code, "D0001", 0)  # empty again: the restaurant is released
    out = await add(conn, friend, code, elsewhere)
    assert out.group.restaurant_id == "R002"


async def test_same_dish_from_two_members_merges_in_the_cart_not_in_the_lines(conn):
    owner, friend = await make_user(conn), await make_user(conn)
    code = await group_of(conn, owner, friend)
    await add(conn, owner, code, "D0001", 1)
    out = await add(conn, friend, code, "D0001", 2)
    assert [(ln.dish_id, ln.qty) for ln in out.cart.lines] == [("D0001", 3)]
    assert out.cart.total == 3 * 343
    assert [(ln.member_no, ln.qty, ln.mine) for ln in out.group.lines] == [
        (1, 1, False), (2, 2, True)]  # fmt: skip
    assert out.added.qty == 2 and [mb.subtotal for mb in out.group.members] == [343, 686]
    solo = await services.view_cart(conn, owner)
    assert solo.cart.lines == [] and solo.group is None  # the owner's own cart is separate


# --- editing lines --------------------------------------------------------------------------


async def test_members_edit_own_lines_and_the_owner_can_only_remove_others(conn):
    owner, friend = await make_user(conn), await make_user(conn)
    code = await group_of(conn, owner, friend)
    await add(conn, owner, code, "D0001")
    await add(conn, friend, code, "D0001", 2)
    out = await update(conn, friend, code, "D0001", 5)  # own line
    assert [ln.qty for ln in out.group.lines] == [1, 5]
    await refused(update(conn, friend, code, "D0001", 0, member_no=1), "NOT_GROUP_OWNER")
    await refused(update(conn, owner, code, "D0001", 3, member_no=2), "VALIDATION")
    out = await update(conn, owner, code, "D0001", 0, member_no=2)  # the payer's veto
    assert [(ln.member_no, ln.qty) for ln in out.group.lines] == [(1, 1)]
    await refused(update(conn, owner, code, "D0001", 0, member_no=7), "NOT_IN_CART")


async def test_member_no_without_a_group_is_refused(conn):
    user = await make_user(conn)
    q = m.UpdateCartItemInput(dish_id="D0001", quantity=0, member_no=2)
    await refused(services.update_cart_item(conn, user, q), "VALIDATION")


# --- preview and place ------------------------------------------------------------------------


async def test_only_the_owner_previews_and_a_late_add_voids_the_preview(conn):
    owner, friend = await make_user(conn), await make_user(conn)
    code = await group_of(conn, owner, friend)
    await add(conn, owner, code, "D0001")
    await add(conn, friend, code, await other_veg(conn))
    await refused(preview(conn, friend, code), "NOT_GROUP_OWNER")

    p = await preview(conn, owner, code)
    await add(conn, friend, code, "D0001")  # after the owner's preview
    await refused(place(conn, owner, p.confirmation_id), "CART_CHANGED")

    p = await preview(conn, owner, code)
    placed = await place(conn, owner, p.confirmation_id)
    assert placed.status == "PLACED" and placed.total == p.total
    items = await (await conn.execute(
        "SELECT dish_id, qty FROM order_items WHERE order_id = %s ORDER BY dish_id",
        (placed.order_id,))).fetchall()  # fmt: skip
    assert ("D0001", 2) in [(i["dish_id"], i["qty"]) for i in items]  # merged per dish
    o = await one(conn, "SELECT user_id::text AS u, group_id FROM orders WHERE id = %s",
                  (placed.order_id,))  # fmt: skip
    assert o["u"] == owner.id and o["group_id"] is not None  # the owner's order

    view = await groups.view_group(conn, friend, code)
    assert view.group.status == "PLACED" and view.group.order_id == placed.order_id
    assert view.group.order_status == "PLACED"
    await refused(add(conn, friend, code, "D0001"), "GROUP_CLOSED")
    await refused(place(conn, owner, p.confirmation_id), "CONFIRMATION_USED")
    await refused(
        groups.join_group_order(conn, await make_user(conn), m.JoinGroupInput(code=code)),
        "GROUP_CLOSED",
    )
    # A new group can be made once the old one is placed.
    assert (await groups.create_group_order(conn, owner)).join_code != code


async def test_a_member_profile_change_after_adding_blocks_the_preview(conn):
    owner = await make_user(conn)
    friend = await make_user(conn, diet="nonveg")
    code = await group_of(conn, owner, friend)
    meat = await dish_where(conn, "d.restaurant_id = 'R001' AND d.veg_type = 'nonveg'"
                                  " AND d.allergens = '{}'")  # fmt: skip
    await add(conn, friend, code, meat["id"])
    p = await preview(conn, owner, code)
    await conn.execute("UPDATE users SET diet = 'veg' WHERE id = %s", (friend.id,))
    e = await refused(preview(conn, owner, code), "DIET_VIOLATION")
    assert e.details == {"dish_id": meat["id"], "profile": "member", "member_no": 2,
                         "reasons": ["DIET_VIOLATION"]}  # fmt: skip
    assert "veg" not in e.message.split("added by")[1]  # names the line, not their profile
    await refused(place(conn, owner, p.confirmation_id), "DIET_VIOLATION")  # re-checked (D8)
    unused = await one(conn, "SELECT used_at FROM confirmations WHERE id = %s",
                       (p.confirmation_id,))  # fmt: skip
    assert unused["used_at"] is None  # a refused place never uses up the id


async def test_owner_profile_change_blocks_too(conn):
    owner, friend = await make_user(conn, diet="nonveg"), await make_user(conn, diet="nonveg")
    code = await group_of(conn, owner, friend)
    meat = await dish_where(conn, "d.restaurant_id = 'R001' AND d.veg_type = 'nonveg'"
                                  " AND d.allergens = '{}'")  # fmt: skip
    await add(conn, friend, code, meat["id"])
    await conn.execute("UPDATE users SET diet = 'veg' WHERE id = %s", (owner.id,))
    owner = await auth.load_user(conn, owner.id)
    e = await refused(preview(conn, owner, code), "DIET_VIOLATION")
    assert e.details["profile"] == "yours" and e.details["member_no"] == 2


# --- close and expiry -------------------------------------------------------------------------


async def test_owner_closes_and_later_joins_and_adds_are_refused(conn):
    owner, friend = await make_user(conn), await make_user(conn)
    code = await group_of(conn, owner, friend)
    await refused(groups.close_group(conn, friend, code), "NOT_GROUP_OWNER")
    out = await groups.close_group(conn, owner, code)
    assert out.group.status == "CLOSED"
    await refused(add(conn, friend, code, "D0001"), "GROUP_CLOSED")
    await refused(
        groups.join_group_order(conn, await make_user(conn), m.JoinGroupInput(code=code)),
        "GROUP_CLOSED",
    )
    await refused(groups.close_group(conn, owner, code), "GROUP_CLOSED")


async def test_expired_group_refuses_changes_and_create_makes_a_new_one(conn):
    owner, friend = await make_user(conn), await make_user(conn)
    code = await group_of(conn, owner, friend)
    await add(conn, owner, code, "D0001")
    p = await preview(conn, owner, code)
    await conn.execute(
        "UPDATE group_carts SET expires_at = now() - interval '1 minute' WHERE code = %s", (code,)
    )
    await refused(add(conn, friend, code, "D0001"), "GROUP_EXPIRED")
    await refused(preview(conn, owner, code), "GROUP_EXPIRED")
    await refused(place(conn, owner, p.confirmation_id), "GROUP_EXPIRED")
    assert (await groups.view_group(conn, friend, code)).group.status == "EXPIRED"
    fresh = await groups.create_group_order(conn, owner)
    assert fresh.join_code != code and fresh.group.status == "OPEN"


async def test_solo_place_still_works_with_an_open_group(conn):
    owner = await make_user(conn)
    await group_of(conn, owner)
    await services.add_to_cart(conn, owner, m.AddToCartInput(dish_id="D0001"))
    p = await services.preview_order(conn, owner, m.PreviewInput())
    placed = await place(conn, owner, p.confirmation_id)
    o = await one(conn, "SELECT group_id FROM orders WHERE id = %s", (placed.order_id,))
    assert o["group_id"] is None


def test_group_hash_covers_who_added_what():
    row = {"adder_id": "a", "id": "D0001", "qty": 1, "unit_price": 343}
    moved = dict(row, adder_id="b")
    assert groups.group_hash("g", "R001", [row]) != groups.group_hash("g", "R001", [moved])
    assert groups.group_hash("g", "R001", [row]) != groups.group_hash("h", "R001", [row])


def test_errors_have_contract_statuses():
    for code, status in {"GROUP_NOT_FOUND": 404, "GROUP_EXPIRED": 410, "GROUP_CLOSED": 409,
                         "GROUP_FULL": 409, "NOT_GROUP_OWNER": 403}.items():  # fmt: skip
        assert TwiggyError(code, "x").http_status == status
