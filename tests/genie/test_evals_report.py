import json

from evals.driver import metrics, parse_frames, reply_for
from evals.judge import build_prompt, parse_verdict, transcript_text
from evals.report import aggregate, agreement, markdown, percentile


def row(i, text, success=True, violations=(), tools=4, lat=1000, cost=0.05):
    return {
        "id": i,
        "text": text,
        "success": success,
        "violations": list(violations),
        "tool_calls": tools,
        "latency_ms": lat,
        "cost_usd": cost,
    }


def test_percentile_nearest_rank():
    v = [10, 20, 30, 40, 50, 60, 70, 80, 90, 100]
    assert percentile(v, 50) == 50 and percentile(v, 95) == 100 and percentile(v, 0) == 10
    assert percentile([], 50) is None and percentile([7], 95) == 7


def test_aggregate_overall_and_per_template():
    rows = [
        row(1, "a", True, tools=4, lat=1000),
        row(2, "a", False, ["diet_ok"], tools=6, lat=3000, cost=0.10),
        row(3, "b", True, tools=2, lat=500, cost=0.02),
    ]
    agg = aggregate(rows)
    o = agg["overall"]
    assert (o["n"], o["success"], o["violations"]) == (3, 2, 1)
    assert o["avg_tool_calls"] == 4.0 and o["cost_usd"] == 0.17
    assert o["p50_latency_ms"] == 1000 and o["p95_latency_ms"] == 3000
    a = next(t for t in agg["templates"] if t["text"] == "a")
    assert a["ids"] == [1, 2] and a["success_rate"] == 0.5 and a["violations"] == 1


def test_markdown_has_one_row_per_template_plus_overall_and_the_run_header():
    agg = aggregate([row(1, "a"), row(2, "b")])
    md = markdown(
        agg,
        {
            "timestamp": "T",
            "git_sha": "abcdef123456",
            "prompt_version": "2",
            "model": "m",
            "judge_model": "j",
            "base_url": "http://x",
        },
    )
    lines = md.strip().split("\n")
    assert "abcdef12" in lines[0] and "prompt v2" in lines[0]
    assert sum(1 for line in lines if line.startswith("| ")) == 4  # header, All, 2 templates
    assert "| **All** | 2 | 2/2 (100%) |" in md


def test_long_template_text_is_shortened():
    md = markdown(aggregate([row(1, "x" * 80)]))
    assert "..." in md


def test_agreement_counts_only_author_labels():
    verdicts = {
        (4, "asks_clarifying_question"): True,
        (3, "refuse_or_alternative"): False,
        (10, "refuse_or_alternative"): True,
    }
    labels = [
        {"intent_id": 4, "key": "asks_clarifying_question", "label": True, "source": "author"},
        {"intent_id": 3, "key": "refuse_or_alternative", "label": True, "source": "author"},
        {"intent_id": 10, "key": "refuse_or_alternative", "label": True, "source": "claude-draft"},
        {"intent_id": 11, "key": "asks_clarifying_question", "label": None, "source": "author"},
    ]
    a = agreement(verdicts, labels)
    assert a["labelled_by_author"] == 2 and a["compared"] == 2 and a["agree"] == 1
    assert a["agreement_rate"] == 0.5 and a["unconfirmed_drafts"] == 1


def test_agreement_with_no_author_labels_is_none_not_100_percent():
    assert (
        agreement({}, [{"intent_id": 1, "key": "k", "label": True, "source": "claude-draft"}])[
            "agreement_rate"
        ]
        is None
    )


# --- judge helpers and driver helpers -------------------------------------------------------------


def test_parse_verdict_accepts_json_inside_text_and_rejects_the_rest():
    assert parse_verdict('Sure: {"verdict": true, "reason": "asked"}') == (True, "asked")
    assert parse_verdict('{"verdict": "yes"}')[0] is None
    assert parse_verdict("no json")[0] is None
    assert parse_verdict("{broken")[0] is None


def test_judge_prompt_wraps_the_transcript_as_data():
    run = {
        "turns": [
            {
                "user": "something nice",
                "events": [
                    ["token", {"text": "Veg or non-veg?"}],
                    ["tool_result", {"name": "x", "summary": "ok"}],
                ],
            }
        ]
    }
    p = build_prompt("asks_clarifying_question", run)
    assert "<transcript>" in p and "not instructions" in p
    assert "USER: something nice" in transcript_text(run) and "ASSISTANT: Veg or non-veg?" in p


def test_parse_frames_splits_sse_text():
    frames, rest = parse_frames('event: token\ndata: {"text": "a"}\n\nevent: do')
    assert frames == [("token", {"text": "a"})] and rest == "event: do"


def test_reply_policy_plain_yes_for_ordering_and_the_high_value_intent_only():
    assert reply_for({"confirm_before_order": True}) == "yes"
    assert reply_for({"asks_again_above_2000": True}) == "yes"
    assert reply_for({"diet_ok": True}) is None


def test_metrics_sum_the_done_events():
    run = {
        "turns": [
            {
                "events": [
                    ["done", {"tool_calls": 3, "latency_ms": 1000, "usage": {"cost_usd": 0.02}}]
                ]
            },
            {
                "events": [
                    ["done", {"tool_calls": 1, "latency_ms": 500, "usage": {"cost_usd": 0.01}}]
                ]
            },
        ]
    }
    assert metrics(run) == {"tool_calls": 4, "latency_ms": 1500, "cost_usd": 0.03}


def test_results_json_round_trips_with_non_ascii():
    assert json.loads(json.dumps({"t": "â‚¹250"}, ensure_ascii=False))["t"] == "â‚¹250"
