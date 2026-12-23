"""D56-D66: price check, redaction, history trim, retries and fallback, deadline, lock."""

import time

import anthropic
import httpx2
import pytest

from app.genie.agent import error_for, trim
from app.genie.check import mismatch
from app.genie.redact import redact

from .fakes import FakeClient, FakeMcp, Resp, ok, text, use
from .test_agent import mk, run
from .test_routes import CID, HDR, FakeRuntime, FakeSqlStore, client_for  # noqa: F401

BUSY = anthropic.APIConnectionError(request=httpx2.Request("POST", "http://x"))
RESULT = '{"total": 450, "cart": {"lines": [{"unit_price": 225, "line_total": 450}]}}'


def row(i, role, *blocks):
    return {"id": i, "role": role, "content": list(blocks), "pending_confirmation_id": None}


def said(t):
    return {"type": "text", "text": t}


def result(c):
    return {"type": "tool_result", "tool_use_id": "t", "content": c}


def test_redact_removes_phone_and_email_but_not_amounts_or_ids():
    out = redact("call +91 98765-43210 or 9876543210, mail a.b@x.co.in")
    assert out == "call [phone removed] or [phone removed], mail [email removed]"
    for keep in ("yes ₹2280", "order ord_9876543210x", "cancel cnf_ab9876543210", "D0001 x2"):
        assert redact(keep) == keep


def test_price_check_flags_only_unaccounted_amounts():
    rows = [row(1, "user", said("something under 500")), row(2, "user", result(RESULT))]
    assert mismatch("2 × ₹225, total ₹450, ₹50 under your ₹500.", rows, {}) is None
    assert mismatch("₹40 cheaper, ₹150 each, two would be ₹450, save ₹30.", rows, {}) is None
    fix = mismatch("That comes to ₹399.", rows, {})
    assert "₹399" in fix and "current total is ₹450" in fix


def test_trim_cuts_only_at_typed_messages_and_in_chunks():
    rows = []
    for n in range(1, 21):
        rows += [row(n * 3, "user", said(str(n))), row(n * 3 + 1, "assistant", said("a"))]
        rows += [row(n * 3 + 2, "user", result("{}"))]
    assert trim(rows[: 14 * 3], 10) == rows[: 14 * 3]  # 14 turns: nothing cut yet
    cut = trim(rows[: 15 * 3], 10)
    assert cut[0]["content"][0]["text"] == "6" and len(cut) == 30


async def test_busy_primary_is_retried_three_times_then_the_fallback_answers():
    client = FakeClient(BUSY, BUSY, BUSY, BUSY, Resp(text("ok")))
    agent, _ = mk(client, FakeMcp({}), retry_backoff_s=0, fallback_model="claude-opus-5-5")
    ev = await run(agent)
    assert [r["model"] for r in client.requests] == ["claude-sonnet-5-5"] * 4 + ["claude-opus-5-5"]
    assert ev[-1][0] == "done"


async def test_the_deadline_stops_the_turn_and_runs_no_tool():
    class SlowClient(FakeClient):
        def stream(self, **kwargs):
            time.sleep(0.2)
            return super().stream(**kwargs)

    mcp = FakeMcp({"add_to_cart": ok({})})
    agent, _ = mk(SlowClient(Resp(use("a", "add_to_cart"))), mcp, turn_deadline_s=0.1)
    ev = await run(agent)
    assert ev[-1][1]["code"] == "TURN_TIMEOUT" and mcp.calls == []


async def test_a_second_message_while_busy_is_refused(client_for):  # noqa: F811
    store = FakeSqlStore()
    store.busy.add(CID)
    rt = FakeRuntime(store, FakeClient())
    async with await client_for(rt) as c:
        r = await c.post("/api/chat", json={"conversation_id": CID, "message": "x"}, headers=HDR)
    assert r.status_code == 409 and r.json()["error"]["code"] == "CONVERSATION_BUSY"


async def test_the_lease_is_released_after_the_turn(client_for):  # noqa: F811
    store = FakeSqlStore()
    rt = FakeRuntime(store, FakeClient(Resp(text("hi"))))
    async with await client_for(rt) as c:
        await c.post("/api/chat", json={"message": "hi"}, headers=HDR)
    assert store.busy == set() and store.chats == 1


async def test_a_timeout_goes_straight_to_the_fallback():
    slow = anthropic.APITimeoutError(request=httpx2.Request("POST", "http://x"))
    client = FakeClient(slow, Resp(text("ok")))
    agent, _ = mk(client, FakeMcp({}), retry_backoff_s=0, fallback_model="claude-opus-5-5")
    await run(agent)
    assert [r["model"] for r in client.requests] == ["claude-sonnet-5-5", "claude-opus-5-5"]


@pytest.mark.parametrize(
    "exc",
    [
        httpx2.ReadTimeout("mid-stream"),
        anthropic.APIStatusError(
            "overloaded",
            response=httpx2.Response(200, request=httpx2.Request("POST", "http://x")),
            body={"type": "error", "error": {"type": "overloaded_error"}},
        ),
    ],
)
def test_mid_stream_failures_count_as_busy(exc):
    assert error_for(exc)[0] == "MODEL_BUSY"


async def test_done_is_sent_only_after_the_lease_is_free(client_for):  # noqa: F811
    store = FakeSqlStore()
    rt = FakeRuntime(store, FakeClient(Resp(text("a")), Resp(text("b"))))
    async with await client_for(rt) as c:
        first = await c.post("/api/chat", json={"message": "hi"}, headers=HDR)
        second = await c.post(
            "/api/chat", json={"conversation_id": CID, "message": "x"}, headers=HDR
        )
    assert first.status_code == second.status_code == 200 and "event: done" in second.text
