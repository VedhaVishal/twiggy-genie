"""get_my_usual (G2, D48) on the test DB: history, re-checks at read time, empty profile."""

from app import auth, services, usual
from app import models as m
from tests.core.conftest import needs_test_db
from tests.core.test_services_db import cart_of, dish_where, make_user, one

pytestmark = needs_test_db


async def order(conn, user, *dishes) -> str:
    await cart_of(conn, user, *dishes)
    p = await services.preview_order(conn, user, m.PreviewInput())
    placed = await services.place_order(
        conn, user, m.PlaceOrderInput(confirmation_id=p.confirmation_id, high_value_ack=True)
    )
    return placed.order_id


async def test_new_user_has_an_empty_usual_not_an_error(test_conn):
    out = await usual.get_my_usual(test_conn, await make_user(test_conn))
    assert out.based_on_orders == 0 and out.dishes == [] and out.restaurants == []
    assert out.typical_spend is None


async def test_usual_ranks_by_times_ordered_and_skips_cancelled_orders(test_conn):
    conn = test_conn
    user = await make_user(conn)
    other = (await dish_where(conn, "d.restaurant_id = 'R001' AND d.id <> 'D0001'"))["id"]
    await order(conn, user, ("D0001", 2))  # 686
    await order(conn, user, ("D0001", 1), (other, 1))
    cancelled = await order(conn, user, (other, 3))
    await services.cancel_order(conn, user, m.CancelInput(order_id=cancelled))

    out = await usual.get_my_usual(conn, user)
    assert out.based_on_orders == 2
    top = out.dishes[0]
    assert (top.dish.id, top.times_ordered, top.total_qty) == ("D0001", 2, 3)
    assert out.dishes[1].dish.id == other and out.dishes[1].times_ordered == 1
    assert [r.id for r in out.restaurants] == ["R001"] and out.restaurants[0].orders == 2
    totals = sorted([686, (await one(conn, "SELECT total FROM orders WHERE user_id = %s"
                                     " AND cancelled_at IS NULL AND total <> 686",
                                     (user.id,)))["total"]])  # fmt: skip
    assert (out.typical_spend.min, out.typical_spend.max) == tuple(totals)
    assert out.typical_spend.median == round(sum(totals) / 2)


async def test_a_dish_unsafe_for_the_current_profile_is_hidden(test_conn):
    """Ordered while nonveg; the user is veg now, so it must not come back as 'usual'."""
    conn = test_conn
    user = await make_user(conn, diet="nonveg")
    meat = await dish_where(conn, "d.veg_type = 'nonveg' AND r.city = 'Bengaluru'")
    await order(conn, user, (meat["id"], 1))
    await conn.execute("UPDATE users SET diet = 'veg' WHERE id = %s", (user.id,))
    veg_now = await auth.load_user(conn, user.id)

    out = await usual.get_my_usual(conn, veg_now)
    assert meat["id"] not in {d.dish.id for d in out.dishes}
    assert out.hidden.unsafe_dishes == 1


async def test_closed_and_other_city_restaurants_are_hidden(test_conn):
    conn = test_conn
    user = await make_user(conn)
    await order(conn, user, ("D0001", 1))
    async with conn.transaction(force_rollback=True):  # invisible to other sessions
        await conn.execute("UPDATE restaurants SET is_open = false WHERE id = 'R001'")
        out = await usual.get_my_usual(conn, user)
        assert out.dishes == [] and out.restaurants == []
        assert out.hidden.closed_restaurants == 1

    await conn.execute(
        "UPDATE users SET city = 'Delhi', locality_id = (SELECT id FROM localities"
        " WHERE city = 'Delhi' AND name = 'City Centre') WHERE id = %s",
        (user.id,),
    )
    moved = await auth.load_user(conn, user.id)
    out = await usual.get_my_usual(conn, moved)
    assert out.dishes == [] and out.hidden.other_city == 1
    assert out.based_on_orders == 1 and out.typical_spend.median == 343
