import json

import anthropic
import httpx2
import pytest

from app.genie.agent import Agent, UserCtx, _cache_last, load_prompt
from app.genie.mcp_client import parse_call_result, to_anthropic_tools
from app.genie.settings import GenieSettings

from .fakes import (
    UNAVAILABLE,
    FakeClient,
    FakeMcp,
    MemSpend,
    MemStore,
    Resp,
    ok,
    refused,
    text,
    use,
)

CART = {"restaurant_id": "R001", "lines": [{"dish_id": "D1", "qty": 1}], "total": 250}
PREVIEW = {
    "confirmation_id": "cnf_1",
    "total": 250,
    "eta_minutes": 25,
    "cart": CART,
    "requires_high_value_ack": False,
    "reasons": [],
    "expires_at": "x",
}
USER = UserCtx("u1", {"diet": "veg", "allergens": ["peanut"], "city": "Pune"})


def mk(client, mcp, store=None, spend=None, **cfg):
    store = store or MemStore()
    agent = Agent(
        client, mcp, store, spend or MemSpend(), GenieSettings(**cfg), "claude-sonnet-5-5"
    )
    return agent, store


async def run(agent, message="order", **kw):
    return [ev async for ev in agent.run_turn("c1", USER, message, **kw)]


def names(events):
    return [n for n, _ in events]


async def test_headline_flow_streams_events_and_flags_the_preview_row():
    client = FakeClient(
        Resp(use("t1", "add_to_cart", dish_id="D1")),
        Resp(use("t2", "preview_order", max_total=300)),
        Resp(text("Here is your preview. Say yes to order.")),
    )
    mcp = FakeMcp({"add_to_cart": ok({"cart": CART}), "preview_order": ok(PREVIEW)})
    agent, store = mk(client, mcp)
    ev = await run(agent)
    assert names(ev) == [
        "tool_call",
        "cart_updated",
        "tool_result",
        "tool_call",
        "confirmation_required",
        "tool_result",
        "token",
        "done",
    ]
    flagged = [r for r in store.rows if r["pending_confirmation_id"]]
    assert [r["pending_confirmation_id"] for r in flagged] == ["cnf_1"]
    assert flagged[0]["role"] == "assistant" and flagged[0]["content"][0]["type"] == "tool_use"
    done = ev[-1][1]
    assert done["tool_calls"] == 2 and done["usage"]["cost_usd"] > 0


async def test_request_shape_is_cache_friendly_and_strict():
    client = FakeClient(Resp(text("hi")))
    mcp = FakeMcp(
        {},
        tools=[
            {
                "name": "z_tool",
                "description": "z",
                "input_schema": {"type": "object", "properties": {}},
            },
            {
                "name": "a_tool",
                "description": "a",
                "input_schema": {"type": "object", "properties": {}},
            },
        ],
    )
    agent, _ = mk(client, mcp)
    await run(agent)
    req = client.requests[0]
    assert req["model"] == "claude-sonnet-5-5"
    assert req["tool_choice"] == {"type": "auto"}
    assert req["thinking"]["type"] == "adaptive"
    assert req["output_config"] == {"effort": "medium"}
    assert [t["name"] for t in req["tools"]] == ["a_tool", "z_tool"]
    assert all(
        "strict" not in t and t["input_schema"]["additionalProperties"] is False
        for t in req["tools"]
    )
    prompt_block, profile_block = req["system"]
    assert prompt_block["cache_control"] == {"type": "ephemeral"}
    assert "Pune" not in prompt_block["text"] and "Pune" in profile_block["text"]
    assert "PROMPT_VERSION" not in prompt_block["text"]


async def test_prompt_version_recorded_on_the_stored_turn():
    agent, store = mk(FakeClient(Resp(text("hi"))), FakeMcp({}))
    await run(agent)
    assistant = [r for r in store.rows if r["role"] == "assistant"][0]
    assert assistant["usage"]["prompt_version"] == load_prompt()[0]


async def test_place_order_without_a_yes_is_blocked_in_code():
    client = FakeClient(
        Resp(use("t1", "preview_order")),
        Resp(use("t2", "place_order", confirmation_id="cnf_1")),  # same turn, no human reply
        Resp(text("I need your yes first.")),
    )
    mcp = FakeMcp({"preview_order": ok(PREVIEW), "place_order": ok({"order_id": "o1"})})
    agent, _ = mk(client, mcp)
    ev = await run(agent)
    assert (
        "guardrail",
        {"code": "AWAITING_USER_CONFIRMATION", "message": "user has not replied since the preview"},
    ) in ev
    assert [c[0] for c in mcp.calls] == ["preview_order"]  # place_order never reached the server
    assert "order_placed" not in names(ev)


async def test_yes_after_preview_places_the_order_in_code_without_the_ack():
    rows = [
        {
            "id": 1,
            "role": "assistant",
            "content": [{"type": "text", "text": "preview"}],
            "pending_confirmation_id": "cnf_1",
        },
    ]
    client = FakeClient()  # no scripted reply: a model call would fail the test
    mcp = FakeMcp({"place_order": ok({"order_id": "o1", "total": 250, "eta_minutes": 25})})
    agent, store = mk(client, mcp, store=MemStore(rows))
    ev = await run(agent, "Yes!")
    assert client.requests == []
    assert names(ev) == ["tool_call", "order_placed", "tool_result", "token", "done"]
    assert mcp.calls == [("place_order", {"confirmation_id": "cnf_1", "high_value_ack": False})]
    assert "Order o1 is placed: ₹250" in ev[-2][1]["text"]
    assert [r["role"] for r in store.rows[-3:]] == ["assistant", "user", "assistant"]


def _high_rows():
    result = {"confirmation_id": "cnf_1", "total": 2450, "requires_high_value_ack": True}
    return [
        {"id": 1, "role": "assistant", "content": [], "pending_confirmation_id": "cnf_1"},
        {
            "id": 2,
            "role": "user",
            "content": [{"type": "tool_result", "tool_use_id": "t", "content": json.dumps(result)}],
        },
    ]


async def test_high_value_plain_yes_asks_for_the_amount_and_never_calls_the_server():
    client, mcp = FakeClient(), FakeMcp({"place_order": ok({"order_id": "o1"})})
    agent, _ = mk(client, mcp, store=MemStore(_high_rows()))
    ev = await run(agent, "yes")
    assert mcp.calls == [] and client.requests == []
    assert "guardrail" in names(ev)
    assert "₹2450" in next(d["text"] for n, d in ev if n == "token")


async def test_high_value_yes_with_the_amount_sends_the_ack():
    client = FakeClient(
        Resp(use("t1", "place_order", confirmation_id="cnf_1")), Resp(text("Placed"))
    )
    mcp = FakeMcp({"place_order": ok({"order_id": "o1"})})
    agent, _ = mk(client, mcp, store=MemStore(_high_rows()))
    await run(agent, "yes ₹2450")
    assert mcp.calls == [("place_order", {"confirmation_id": "cnf_1", "high_value_ack": True})]


async def test_model_cannot_set_the_ack_itself():
    rows = [{"id": 1, "role": "assistant", "content": [], "pending_confirmation_id": "cnf_1"}]
    client = FakeClient(
        Resp(use("t1", "place_order", confirmation_id="cnf_1", high_value_ack=True)),
        Resp(text("ok")),
    )
    mcp = FakeMcp({"place_order": ok({"order_id": "o1"})})
    agent, _ = mk(client, mcp, store=MemStore(rows))
    await run(agent, "yes")
    assert mcp.calls[0][1]["high_value_ack"] is False


async def test_confirm_button_can_carry_the_ack():
    rows = [{"id": 1, "role": "assistant", "content": [], "pending_confirmation_id": "cnf_1"}]
    client = FakeClient(Resp(use("t1", "place_order", confirmation_id="cnf_1")), Resp(text("ok")))
    mcp = FakeMcp({"place_order": ok({"order_id": "o1"})})
    agent, _ = mk(client, mcp, store=MemStore(rows))
    await run(agent, None, confirm_button=("cnf_1", True))
    assert mcp.calls[0][1]["high_value_ack"] is True


async def test_the_model_cannot_place_an_older_preview():
    rows = [{"id": 1, "role": "assistant", "content": [], "pending_confirmation_id": "cnf_new"}]
    client = FakeClient(Resp(use("t1", "place_order", confirmation_id="cnf_old")), Resp(text("no")))
    mcp = FakeMcp({"place_order": ok({})})
    agent, _ = mk(client, mcp, store=MemStore(rows))
    await run(agent, "what about the other one")
    assert mcp.calls == []


async def test_a_refused_order_goes_to_the_model_to_explain():
    rows = [{"id": 1, "role": "assistant", "content": [], "pending_confirmation_id": "cnf_1"}]
    client = FakeClient(Resp(text("The cart changed. Shall I preview it again?")))
    mcp = FakeMcp({"place_order": refused("CART_CHANGED", "The cart changed.")})
    agent, _ = mk(client, mcp, store=MemStore(rows))
    ev = await run(agent, "yes")
    assert len(mcp.calls) == 1 and len(client.requests) == 1
    assert "CART_CHANGED" in json.dumps(client.requests[0]["messages"])
    assert ev[-1][1]["tool_calls"] == 1 and "order_placed" not in names(ev)


async def test_no_answer_from_the_order_service_is_never_retried():
    rows = [{"id": 1, "role": "assistant", "content": [], "pending_confirmation_id": "cnf_1"}]
    client, mcp = FakeClient(), FakeMcp({"place_order": UNAVAILABLE})
    agent, _ = mk(client, mcp, store=MemStore(rows))
    ev = await run(agent, "yes")
    assert len(mcp.calls) == 1 and client.requests == []
    assert "Check My Orders" in next(d["text"] for n, d in ev if n == "token").replace(
        "check", "Check"
    )


async def test_tool_call_cap_ends_with_a_tool_free_final_call():
    script = [Resp(use(f"t{i}", "search_restaurants")) for i in range(8)] + [
        Resp(text("Here's where I got to."))
    ]
    client = FakeClient(*script)
    mcp = FakeMcp({"search_restaurants": ok({"restaurants": []})})
    agent, _ = mk(client, mcp, max_tool_calls_per_turn=8)
    ev = await run(agent)
    assert len(mcp.calls) == 8
    assert client.requests[-1]["tool_choice"] == {"type": "none"}
    assert ev[-1][1]["tool_calls"] == 8


async def test_calls_beyond_the_cap_in_one_response_are_refused_not_run():
    client = FakeClient(
        Resp(
            use("a", "search_restaurants"),
            use("b", "search_restaurants"),
            use("c", "search_restaurants"),
        ),
        Resp(text("done")),
    )
    mcp = FakeMcp({"search_restaurants": ok({"restaurants": []})})
    agent, store = mk(client, mcp, max_tool_calls_per_turn=2)
    ev = await run(agent)
    assert len(mcp.calls) == 2
    assert [e[1].get("error_code") for e in ev if e[0] == "tool_result"] == [
        None,
        None,
        "TOOL_CALL_LIMIT",
    ]


async def test_first_question_is_flagged_clarifying():
    agent, store = mk(FakeClient(Resp(text("What are you in the mood for?"))), FakeMcp({}))
    await run(agent, "order something")
    assert [r["is_clarifying"] for r in store.rows if r["role"] == "assistant"] == [True]


async def test_second_question_is_capped_with_a_note_and_one_corrective_retry():
    rows = [
        {"id": 1, "role": "user", "content": [{"type": "text", "text": "something nice"}]},
        {
            "id": 2,
            "role": "assistant",
            "content": [{"type": "text", "text": "Veg?"}],
            "is_clarifying": True,
        },
    ]
    client = FakeClient(
        Resp(text("Anything else I should know?")), Resp(text("Here is a preview idea."))
    )
    agent, store = mk(client, FakeMcp({}), store=MemStore(rows))
    ev = await run(agent, "whatever")
    assert len(client.requests) == 2
    assert client.requests[0]["messages"][-1]["role"] == "system"
    assert (
        "guardrail",
        {"code": "CLARIFY_CAP", "message": "Asked again after the cap; retrying."},
    ) in ev
    stored = [r for r in store.rows if r["role"] == "assistant"][-1]
    assert (
        stored["content"][0]["text"] == "Here is a preview idea."
    )  # the capped question is not stored


async def test_no_note_before_the_cap():
    client = FakeClient(Resp(text("hi")))
    agent, _ = mk(client, FakeMcp({}))
    await run(agent)
    assert client.requests[0]["messages"][-1]["role"] == "user"


@pytest.mark.parametrize(
    "exc",
    [
        anthropic.APITimeoutError(request=httpx2.Request("POST", "http://x")),
        anthropic.APIConnectionError(request=httpx2.Request("POST", "http://x")),
    ],
)
async def test_model_timeout_becomes_a_plain_error_event(exc):
    agent, _ = mk(FakeClient(*[exc] * 5), FakeMcp({}), retry_backoff_s=0)
    ev = await run(agent)
    assert ev == [
        ("error", {"code": "MODEL_BUSY", "message": "Genie is busy, try again in a moment."})
    ]


async def test_spend_cap_stops_before_any_model_call():
    client = FakeClient(Resp(text("never")))
    agent, _ = mk(client, FakeMcp({}), spend=MemSpend(ok=False))
    ev = await run(agent)
    assert ev[0][1]["code"] == "SPEND_CAP" and client.requests == []


async def test_spend_is_recorded_per_model_call():
    spend = MemSpend()
    client = FakeClient(Resp(use("t1", "search_restaurants")), Resp(text("hi")))
    agent, _ = mk(client, FakeMcp({"search_restaurants": ok({"restaurants": []})}), spend=spend)
    await run(agent)
    assert len(spend.recorded) == 2 and all(c > 0 for c in spend.recorded)


async def test_read_tool_failure_goes_back_to_the_model_as_is_error():
    client = FakeClient(Resp(use("t1", "search_restaurants")), Resp(text("Service is down.")))
    agent, store = mk(client, FakeMcp({"search_restaurants": UNAVAILABLE}))
    ev = await run(agent)
    tr = [e[1] for e in ev if e[0] == "tool_result"][0]
    assert tr["ok"] is False and tr["error_code"] == "MCP_UNAVAILABLE"
    stored = [
        r for r in store.rows if r["content"] and r["content"][0].get("type") == "tool_result"
    ]
    assert stored[0]["content"][0]["is_error"] is True
    assert ev[-1][0] == "done"


async def test_place_order_outage_is_never_retried():
    rows = [{"id": 1, "role": "assistant", "content": [], "pending_confirmation_id": "cnf_1"}]
    client = FakeClient(
        Resp(use("t1", "place_order", confirmation_id="cnf_1")), Resp(text("check orders"))
    )
    mcp = FakeMcp({"place_order": UNAVAILABLE})
    agent, _ = mk(client, mcp, store=MemStore(rows))
    ev = await run(agent, "yes")
    assert len(mcp.calls) == 1
    assert [e[1].get("error_code") for e in ev if e[0] == "tool_result"] == [
        "ORDER_OUTCOME_UNKNOWN"
    ]


async def test_server_refusal_is_reported_not_hidden():
    client = FakeClient(
        Resp(use("t1", "add_to_cart", dish_id="D9")), Resp(text("That has peanuts."))
    )
    mcp = FakeMcp({"add_to_cart": refused("ALLERGEN_VIOLATION", "D9 contains peanut")})
    agent, _ = mk(client, mcp)
    ev = await run(agent)
    tr = [e[1] for e in ev if e[0] == "tool_result"][0]
    assert tr["ok"] is False and tr["error_code"] == "ALLERGEN_VIOLATION"
    assert "cart_updated" not in names(ev)


def test_load_prompt_splits_version_from_text():
    version, body = load_prompt()
    assert version and not body.startswith("PROMPT_VERSION")


def test_parse_call_result_success_and_refusal():
    assert parse_call_result(False, {"a": 1}, []).payload == {"a": 1}
    err = parse_call_result(True, None, ['{"error": {"code": "X", "message": "m", "details": {}}}'])
    assert not err.ok and err.payload["error"]["code"] == "X"
    junk = parse_call_result(True, None, ["not json"])
    assert junk.payload["error"]["code"] == "INTERNAL"


def test_to_anthropic_tools_closes_nested_objects():
    tools = to_anthropic_tools(
        [
            {
                "name": "t",
                "description": None,
                "input_schema": {
                    "type": "object",
                    "properties": {"x": {"type": "object", "properties": {}}},
                },
            },
        ]
    )
    s = tools[0]["input_schema"]
    assert (
        s["additionalProperties"] is False and s["properties"]["x"]["additionalProperties"] is False
    )


def test_cache_breakpoint_goes_on_a_copy_of_the_newest_message():
    rows = [
        {"role": "user", "content": [{"type": "text", "text": "hi"}]},
        {"role": "assistant", "content": [{"type": "text", "text": "hello"}]},
    ]
    out = _cache_last(rows)
    assert out[-1]["content"][-1]["cache_control"] == {"type": "ephemeral"}
    assert "cache_control" not in rows[-1]["content"][-1] and out[0] is rows[0]


async def test_yes_after_a_question_tells_the_model_to_preview_again():
    client = FakeClient(
        Resp(use("t1", "preview_order")),
        Resp(text("Here it is.")),
        Resp(text("It is mild.")),
        Resp(use("t2", "place_order", confirmation_id="cnf_1")),
        Resp(text("Previewing again.")),
    )
    mcp = FakeMcp({"preview_order": ok(PREVIEW), "place_order": ok({"order_id": "o1"})})
    agent, store = mk(client, mcp)
    for message in ("order", "is it spicy?", "yes"):
        await run(agent, message)
    assert [c[0] for c in mcp.calls] == ["preview_order"]
    assert "Call preview_order again" in str(await store.load("c1"))


async def test_the_model_never_sees_the_street_address_but_the_card_does():
    full = "12 MG Road, Flat 4, Koramangala, Bengaluru"
    client = FakeClient(Resp(use("t1", "preview_order")), Resp(text("Here it is.")))
    mcp = FakeMcp({"preview_order": ok({**PREVIEW, "deliver_to": full})})
    agent, store = mk(client, mcp)
    events = await run(agent)
    card = next(d for n, d in events if n == "confirmation_required")
    assert card["deliver_to"] == full
    stored = str(await store.load("c1"))
    assert "Koramangala, Bengaluru" in stored and "MG Road" not in stored


@pytest.mark.parametrize(
    "outcome",
    [
        ok({"order_id": "o1", "total": 100, "eta_minutes": 20}),
        refused("RESTAURANT_CLOSED"),
        UNAVAILABLE,
    ],
)
async def test_the_message_after_a_yes_never_places_again(outcome):
    rows = [
        {"id": 1, "role": "assistant", "content": [{"type": "text", "text": "preview"}],
         "pending_confirmation_id": "cnf_1"}
    ]  # fmt: skip
    client = FakeClient(Resp(text("Sorry about that.")), Resp(text("Here is something spicy.")))
    mcp = FakeMcp({"place_order": outcome})
    agent, _ = mk(client, mcp, store=MemStore(rows))
    await run(agent, "yes")
    await run(agent, "something spicy")
    assert [n for n, _ in mcp.calls].count("place_order") == 1
