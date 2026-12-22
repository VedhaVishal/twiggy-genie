"""The stream-json mapper on canned lines in the shape Claude Code 2.1.354 really emits."""

import json

from app.genie.cli_stream import Emit, Rows, StreamMapper, plain, usage_of


def delta(text):
    return {
        "type": "stream_event",
        "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": text}},
    }


def msg_start():
    return {"type": "stream_event", "event": {"type": "message_start"}}


def a_text(text):
    return {"type": "assistant", "message": {"content": [{"type": "text", "text": text}]}}


def a_tool(tid, name, **inp):
    block = {"type": "tool_use", "id": tid, "name": f"mcp__twiggy__{name}", "input": inp}
    return {"type": "assistant", "message": {"content": [block]}}


def a_thinking():
    return {
        "type": "assistant",
        "message": {"content": [{"type": "thinking", "thinking": "", "signature": "x"}]},
    }


def u_result(tid, payload, is_error=False):
    block = {"type": "tool_result", "tool_use_id": tid, "content": json.dumps(payload)}
    if is_error:
        block["is_error"] = True
    return {"type": "user", "message": {"content": [block]}}


CART = {"lines": [{"dish_id": "D1", "qty": 1, "line_total": 100}], "total": 100}
PREVIEW = {"confirmation_id": "cnf_1", "total": 100, "eta_minutes": 20, "cart": CART,
           "requires_high_value_ack": False, "reasons": [], "expires_at": "x"}  # fmt: skip


def run(mapper, *objs):
    out = []
    for o in objs:
        out += mapper.feed(o)
    return out


def events(items):
    return [(i.event, i.data) for i in items if isinstance(i, Emit)]


def rows(items):
    return [r for i in items if isinstance(i, Rows) for r in i.rows]


def test_plain_strips_the_mcp_prefix():
    assert plain("mcp__twiggy__place_order") == "place_order" and plain("x") == "x"


def test_text_deltas_become_tokens_and_the_whole_assistant_text_is_not_repeated():
    m = StreamMapper()
    out = run(m, msg_start(), delta("Hel"), delta("lo"), a_text("Hello"))
    assert events(out) == [("token", {"text": "Hel"}), ("token", {"text": "lo"})]
    assert m.final_text_blocks() == [{"type": "text", "text": "Hello"}]


def test_assistant_text_without_deltas_is_sent_whole():
    m = StreamMapper()
    assert events(run(m, msg_start(), a_text("Hi"))) == [("token", {"text": "Hi"})]


def test_thinking_blocks_are_neither_shown_nor_stored():
    m = StreamMapper()
    assert run(m, a_thinking()) == [] and m.final_text_blocks() == []


def test_tool_call_then_result_emits_trace_cart_and_stores_a_valid_pair_of_rows():
    m = StreamMapper()
    out = run(m, a_tool("t1", "add_to_cart", dish_id="D1"), u_result("t1", {"cart": CART}))
    ev = events(out)
    assert ev[0] == (
        "tool_call",
        {"call_id": "t1", "name": "add_to_cart", "input": {"dish_id": "D1"}},
    )
    assert ev[1][0] == "tool_result" and ev[1][1]["ok"] and "cart:" in ev[1][1]["summary"]
    assert ev[2] == ("cart_updated", {"cart": CART})
    r = rows(out)
    assert [x["role"] for x in r] == ["assistant", "user"]
    assert r[0]["content"] == [
        {"type": "tool_use", "id": "t1", "name": "add_to_cart", "input": {"dish_id": "D1"}}
    ]
    assert r[1]["content"][0]["tool_use_id"] == "t1" and "is_error" not in r[1]["content"][0]
    assert m.tool_calls == 1


def test_a_successful_preview_flags_the_assistant_row_with_the_confirmation_id():
    m = StreamMapper()
    out = run(m, a_tool("t1", "preview_order"), u_result("t1", PREVIEW))
    assert "confirmation_required" in [e for e, _ in events(out)]
    assert rows(out)[0]["pending_confirmation_id"] == "cnf_1"


def test_a_failed_tool_is_an_error_row_and_event_with_its_code():
    m = StreamMapper()
    err = {"error": {"code": "ALLERGEN_VIOLATION", "message": "peanut", "details": {}}}
    out = run(m, a_tool("t1", "add_to_cart"), u_result("t1", err, is_error=True))
    tr = [d for e, d in events(out) if e == "tool_result"][0]
    assert tr["ok"] is False and tr["error_code"] == "ALLERGEN_VIOLATION"
    assert rows(out)[1]["content"][0]["is_error"] is True
    assert "cart_updated" not in [e for e, _ in events(out)]


def test_parallel_calls_flush_once_after_every_result_is_back():
    m = StreamMapper()
    first = run(
        m,
        a_tool("a", "search_restaurants"),
        a_tool("b", "view_cart"),
        u_result("a", {"restaurants": []}),
    )
    assert rows(first) == []
    second = run(m, u_result("b", {"cart": CART}))
    r = rows(second)
    assert [x["role"] for x in r] == ["assistant", "user"]
    assert [b["tool_use_id"] for b in r[1]["content"]] == ["a", "b"]


def test_text_before_a_tool_call_stays_in_the_same_assistant_row():
    m = StreamMapper()
    out = run(
        m,
        a_text("Let me look."),
        a_tool("t1", "search_restaurants"),
        u_result("t1", {"restaurants": []}),
    )
    assert [b["type"] for b in rows(out)[0]["content"]] == ["text", "tool_use"]


def test_unanswered_calls_are_closed_with_error_results_so_history_stays_valid():
    m = StreamMapper()
    run(m, a_tool("t1", "search_restaurants"))
    out = m.unanswered("stopped")
    r = rows(out)
    assert r[1]["content"][0]["is_error"] and r[1]["content"][0]["tool_use_id"] == "t1"
    assert m.unanswered("again") == []


def test_result_line_is_kept_and_usage_is_shaped_for_the_done_event():
    m = StreamMapper()
    res = {"type": "result", "is_error": False, "total_cost_usd": 0.0316, "result": "ok",
           "usage": {"input_tokens": 4, "cache_creation_input_tokens": 7137,
                     "cache_read_input_tokens": 3464, "output_tokens": 242}}  # fmt: skip
    run(m, res)
    assert usage_of(m.result) == {"input_tokens": 7141, "output_tokens": 242,
                                  "cache_read_tokens": 3464, "cost_usd": 0.0316}  # fmt: skip
    assert usage_of(None)["cost_usd"] == 0.0


def test_rate_limit_status_is_noted_only_when_not_allowed():
    m = StreamMapper()
    run(m, {"type": "rate_limit_event", "rate_limit_info": {"status": "allowed"}})
    assert not m.rate_limited
    run(m, {"type": "rate_limit_event", "rate_limit_info": {"status": "rejected"}})
    assert m.rate_limited


def test_unknown_lines_are_ignored():
    assert StreamMapper().feed({"type": "system", "subtype": "init"}) == []
