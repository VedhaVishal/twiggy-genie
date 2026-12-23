"""Cost and time of real chat turns, from what Genie saves with each reply (D83). Read only.

uv run python -m scripts.report_turns --days 7            # DATABASE_URL
uv run python -m scripts.report_turns --target TEST_DATABASE_URL
"""

import argparse
import asyncio
import os
import statistics
import sys
from collections import defaultdict

import psycopg
from dotenv import load_dotenv

TOKENS = ("input_tokens", "output_tokens", "cache_read_tokens")


def summarise(rows: list[dict]) -> dict:
    """`rows` are {day, usage}. A turn can save several replies; its totals only grow, so the
    one with the most steps (then the highest cost) stands for the turn."""
    turns: dict = {}
    for i, row in enumerate(rows):
        u = row["usage"]
        key = u.get("turn_id") or f"row{i}"
        rank = (len(u.get("steps", [])), u.get("cost_usd", 0))
        if key not in turns or rank >= turns[key][0]:
            turns[key] = (rank, row["day"], u)
    steps: dict[str, list[int]] = defaultdict(list)
    days: dict = defaultdict(lambda: [0, 0.0])
    for _, day, u in turns.values():
        days[day][0] += 1
        days[day][1] += u.get("cost_usd", 0)
        for s in u.get("steps", []):
            steps[s["step"]].append(s["ms"])

    def p(values: list[int], q: float) -> int:
        return sorted(values)[min(len(values) - 1, int(q * len(values)))]

    return {
        "turns": len(turns),
        "tokens_per_turn": {
            k: round(statistics.median(u.get(k, 0) for _, _, u in turns.values()))
            for k in TOKENS
            if turns
        },
        "steps": {k: {"n": len(v), "p50": p(v, 0.5), "p95": p(v, 0.95)} for k, v in steps.items()},
        "days": {str(d): {"turns": n, "cost_usd": round(c, 4)} for d, (n, c) in days.items()},
    }


async def main(target: str, days: int) -> None:
    load_dotenv()
    async with await psycopg.AsyncConnection.connect(os.environ[target]) as conn:
        cur = await conn.execute(
            "SELECT created_at::date, usage FROM messages WHERE usage IS NOT NULL "
            "AND created_at > now() - make_interval(days => %s) ORDER BY id",
            (days,),
        )
        rows = [{"day": d, "usage": u} for d, u in await cur.fetchall()]
    out = summarise(rows)
    print(f"{out['turns']} turns; median tokens per turn: {out['tokens_per_turn']}")
    for name, s in sorted(out["steps"].items(), key=lambda kv: -kv[1]["p50"]):
        print(f"  {name:<32} n={s['n']:<5} p50 {s['p50']:>6} ms   p95 {s['p95']:>6} ms")
    for day, d in sorted(out["days"].items()):
        print(f"  {day}  {d['turns']:>5} turns  ${d['cost_usd']}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--target", default="DATABASE_URL", choices=["DATABASE_URL", "TEST_DATABASE_URL"]
    )
    ap.add_argument("--days", type=int, default=7)
    a = ap.parse_args()
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    asyncio.run(main(a.target, a.days))
