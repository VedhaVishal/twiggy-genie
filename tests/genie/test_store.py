"""SQL tests. Need TEST_DATABASE_URL and seeded localities; skipped otherwise."""

from app.genie.settings import GenieSettings
from app.genie.store import SqlSpend, SqlStore

CFG = GenieSettings(daily_cap_usd=1.0, eval_daily_cap_usd=5.0)


async def test_append_load_roundtrip_keeps_blocks_and_flags(conn, user_id):
    s = SqlStore(conn)
    cid = await s.create_conversation(user_id)
    assert await s.owns(cid, user_id)
    blocks = [{"type": "text", "text": "₹250 total"}]
    await s.append(cid, "user", blocks)
    await s.append(
        cid,
        "assistant",
        [{"type": "tool_use", "id": "t", "name": "preview_order", "input": {}}],
        pending_confirmation_id="cnf_1",
        is_clarifying=True,
        usage={"prompt_version": "2"},
    )
    rows = await s.load(cid)
    assert [r["role"] for r in rows] == ["user", "assistant"]
    assert rows[0]["content"] == blocks
    assert rows[1]["pending_confirmation_id"] == "cnf_1" and rows[1]["is_clarifying"] is True


async def test_other_users_conversation_is_not_owned(conn, user_id):
    s = SqlStore(conn)
    cid = await s.create_conversation(user_id)
    assert not await s.owns(cid, "00000000-0000-0000-0000-000000000001")


async def test_history_hides_thinking_blocks(conn, user_id):
    s = SqlStore(conn)
    cid = await s.create_conversation(user_id)
    await s.append(
        cid,
        "assistant",
        [{"type": "thinking", "thinking": "", "signature": "x"}, {"type": "text", "text": "hi"}],
    )
    assert [b["type"] for b in (await s.history(cid))[0]["content"]] == ["text"]


async def test_chats_last_hour_counts_logged_turns_only(conn, user_id):
    s = SqlStore(conn)
    cid = await s.create_conversation(user_id)
    await s.append(cid, "user", [{"type": "text", "text": "a"}])
    await s.append(cid, "assistant", [{"type": "text", "text": "b"}])
    await s.append(cid, "user", [{"type": "tool_result", "tool_use_id": "t", "content": "{}"}])
    assert await s.chats_last_hour(user_id) == 0  # messages alone don't count
    await s.log_chat(user_id)
    await s.log_chat(user_id)
    assert await s.chats_last_hour(user_id) == 2


async def test_is_eval_flag(conn, user_id):
    assert await SqlStore(conn).is_eval(user_id) is True


async def test_spend_cap_stops_at_the_limit_and_eval_has_its_own(conn, user_id):
    sp = SqlSpend(conn, CFG)
    await conn.execute(
        "DELETE FROM usage_daily WHERE day = current_date AND scope IN ('global','eval')"
    )
    assert await sp.allowed(user_id, False)
    await sp.record(user_id, False, 0.6)
    assert await sp.allowed(user_id, False)
    await sp.record(user_id, False, 0.6)
    assert not await sp.allowed(user_id, False)  # global: 1.2 >= 1.0
    assert await sp.allowed(user_id, True)  # eval scope untouched
    cur = await conn.execute(
        "SELECT cost_usd, llm_calls FROM usage_daily WHERE day = current_date AND scope = %s",
        (user_id,),
    )
    row = await cur.fetchone()
    assert float(row["cost_usd"]) == 1.2 and row["llm_calls"] == 2
    await conn.execute(
        "DELETE FROM usage_daily WHERE day = current_date AND scope IN ('global','eval')"
    )
