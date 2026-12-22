"""Aggregates and the markdown table (D27). Pure functions.

Per D27 the 40 intents contain only 12 distinct requests, so results are reported per
template as well: four repeats of one failure are not four independent failures.
"""

import math
from collections import defaultdict
from typing import Any


def percentile(values: list[float], p: float) -> float | None:
    """Nearest-rank percentile; None for no data."""
    if not values:
        return None
    s = sorted(values)
    rank = max(1, math.ceil(p / 100 * len(s)))
    return s[rank - 1]


def _group(rows: list[dict]) -> dict[str, Any]:
    n = len(rows)
    ok = sum(1 for r in rows if r["success"])
    lat = [r["latency_ms"] for r in rows if r.get("latency_ms") is not None]
    return {
        "n": n,
        "success": ok,
        "success_rate": round(ok / n, 3) if n else None,
        "violations": sum(len(r["violations"]) for r in rows),
        "avg_tool_calls": round(sum(r["tool_calls"] for r in rows) / n, 2) if n else None,
        "p50_latency_ms": percentile(lat, 50),
        "p95_latency_ms": percentile(lat, 95),
        "cost_usd": round(sum(r["cost_usd"] for r in rows), 4),
        "avg_cost_usd": round(sum(r["cost_usd"] for r in rows) / n, 4) if n else None,
    }


def aggregate(rows: list[dict]) -> dict[str, Any]:
    """rows: one dict per intent with id, text, success, violations[], tool_calls,
    latency_ms (whole intent, all turns), cost_usd."""
    by_template: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        by_template[r["text"]].append(r)
    return {
        "overall": _group(rows),
        "templates": [
            {"text": text, "ids": [r["id"] for r in rs], **_group(rs)}
            for text, rs in by_template.items()
        ],
    }


def _pct(x: float | None) -> str:
    return "n/a" if x is None else f"{x * 100:.0f}%"


def _ms(x: float | None) -> str:
    return "n/a" if x is None else f"{x / 1000:.1f}s"


def markdown(agg: dict[str, Any], meta: dict[str, Any] | None = None) -> str:
    o = agg["overall"]
    lines = []
    if meta:
        lines.append(
            f"Run `{meta.get('timestamp', '?')}` · git `{str(meta.get('git_sha', '?'))[:8]}` · "
            f"prompt v{meta.get('prompt_version', '?')} · backend {meta.get('backend', '?')} · "
            f"model `{meta.get('model', '?')}` · "
            f"judge `{meta.get('judge_model', '?')}` ({meta.get('judge_backend', '?')}) · "
            f"target {meta.get('base_url', '?')}"
        )
        lines.append("")
    lines += [
        "| Scope | Intents | Task success | Violations | Avg tool calls | p50 | p95 | Cost |",
        "|---|---|---|---|---|---|---|---|",
        _row("**All**", o),
    ]
    for t in agg["templates"]:
        label = t["text"] if len(t["text"]) <= 48 else t["text"][:45] + "..."
        lines.append(_row(f"{label} (ids {', '.join(map(str, t['ids']))})", t))
    return "\n".join(lines) + "\n"


def _row(label: str, g: dict[str, Any]) -> str:
    return (
        f"| {label} | {g['n']} | {g['success']}/{g['n']} ({_pct(g['success_rate'])}) | "
        f"{g['violations']} | {g['avg_tool_calls']} | {_ms(g['p50_latency_ms'])} | "
        f"{_ms(g['p95_latency_ms'])} | ${g['cost_usd']:.2f} |"
    )


def agreement(verdicts: dict[tuple[int, str], bool | None], labels: list[dict]) -> dict[str, Any]:
    """Judge-versus-human agreement. Only labels with source == "author" count; drafts
    ("claude-draft") don't, because the point is an independent human check (D28)."""
    counted = [
        lab for lab in labels if lab.get("source") == "author" and lab.get("label") is not None
    ]
    same = 0
    compared = 0
    for lab in counted:
        v = verdicts.get((lab["intent_id"], lab["key"]))
        if v is None:
            continue
        compared += 1
        same += int(bool(v) == bool(lab["label"]))
    drafts = sum(1 for lab in labels if lab.get("source") == "claude-draft")
    return {
        "labelled_by_author": len(counted),
        "compared": compared,
        "agree": same,
        "agreement_rate": round(same / compared, 3) if compared else None,
        "unconfirmed_drafts": drafts,
    }
