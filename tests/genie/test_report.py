"""D83: one turn counts once, however many replies it saved."""

from app.genie.timing import begin, lap, steps
from scripts.report_turns import summarise


def test_a_turn_with_two_replies_counts_once():
    def row(cost, *ms):
        usage = {"turn_id": "a", "cost_usd": cost, "output_tokens": 10}
        usage["steps"] = [{"step": "model", "ms": m} for m in ms]
        return {"day": "2026-12-23", "usage": usage}

    out = summarise([row(0.001, 100), row(0.002, 100, 300)])
    assert out["turns"] == 1
    assert out["days"]["2026-12-23"] == {"turns": 1, "cost_usd": 0.002}
    assert out["steps"]["model"]["n"] == 2


def test_tool_steps_carry_the_tool_name():
    begin()
    lap("tool", 0.0, name="add_to_cart", ok=True)
    assert [s["step"] for s in steps()] == ["tool:add_to_cart"]
