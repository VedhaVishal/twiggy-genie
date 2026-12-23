"""The new SQL (D60, D62-D64, D67), against TEST_DATABASE_URL only."""

from app import models as m
from app import preferences, services
from app.errors import TwiggyError
from app.genie.settings import GenieSettings
from app.genie.store import SqlSpend, SqlStore


async def test_lease_is_exclusive_until_released(conn, user_id):
    store = SqlStore(conn)
    cid = await store.create_conversation(user_id)
    assert await store.claim(cid, 60) and not await store.claim(cid, 60)
    await store.release(cid)
    assert await store.claim(cid, 60)


async def test_feedback_is_only_for_your_own_replies_and_delete_keeps_the_limit(conn, user_id):
    store = SqlStore(conn)
    cid = await store.create_conversation(user_id)
    mine = await store.append(cid, "assistant", [{"type": "text", "text": "hi"}])
    typed = await store.append(cid, "user", [{"type": "text", "text": "hi"}])
    await store.log_chat(user_id)
    assert await store.add_feedback(user_id, mine["id"], -1)
    assert not await store.add_feedback(user_id, typed["id"], 1)
    other = "00000000-0000-4000-8000-0000000000ff"
    assert not await store.add_feedback(other, mine["id"], 1)
    assert await store.delete_conversations(user_id) == 1
    assert await store.chats_last_hour(user_id) == 1
    await store.purge_old()


async def test_spend_reservation_stops_at_the_cap(conn, user_id):
    spend = SqlSpend(conn, GenieSettings(eval_daily_cap_usd=1000.0, daily_cap_usd=0.0))
    assert not await spend.reserve(user_id, False, 0.01)  # cap 0: nothing is allowed
    assert await spend.reserve(user_id, True, 0.000123)
    await spend.settle(user_id, True, 0.000123, 0.0)
    cur = await conn.execute("SELECT cost_usd FROM usage_daily WHERE scope = %s", (user_id,))
    assert float((await cur.fetchone())["cost_usd"]) == 0.0


async def test_preferences_and_audit(conn, user_id):
    user = m.UserCtx(
        id=user_id, diet="veg", allergens=[], unverifiable_allergens=[], default_budget=None,
        city="Pune", lat=0.0, lng=0.0, delivery_label="x",
    )  # fmt: skip
    assert await preferences.recent_orders(conn, user_id) == []
    q = m.SavePreferenceInput(item="Mush\nroom!!", sentiment="dislike")
    assert (await preferences.save_preference(conn, user, q)).dislikes == ["mush room"]
    q = m.SavePreferenceInput(item="mush room", sentiment="forget")
    assert (await preferences.save_preference(conn, user, q)).dislikes == []

    try:
        await services.place_order(conn, user, m.PlaceOrderInput(confirmation_id="cnf_none"))
    except TwiggyError:
        pass
    cur = await conn.execute(
        "SELECT action, ok, code FROM order_audit WHERE user_id = %s", (user_id,)
    )
    row = await cur.fetchone()
    assert (row["action"], row["ok"], row["code"]) == (
        "place_order",
        False,
        "CONFIRMATION_NOT_FOUND",
    )
