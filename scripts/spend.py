"""What Genie has cost, and the tokens behind it. Read only.

uv run --env-file <file with DATABASE_URL> python -m scripts.spend --budget 5

Money comes from usage_daily, which is booked on every model call and kept for good. Tokens come
from what is saved with each reply, so deleted or expired chats drop out of the token columns.
Anthropic's console is the bill; "left" is the budget minus what Twiggy recorded.
"""

import argparse
import asyncio
import os
import sys

import psycopg

from scripts.report_turns import TOKENS as REPORTED

TOKENS = (*REPORTED, "cache_write_tokens")

# One row per turn: a turn can save several replies whose totals only grow (D83).
TOKENS_SQL = f"""
SELECT day, {", ".join(f"sum({t}) AS {t}" for t in TOKENS)}
FROM (
    SELECT created_at::date AS day, coalesce(usage->>'turn_id', id::text) AS turn,
           {", ".join(f"max(coalesce((usage->>'{t}')::bigint, 0)) AS {t}" for t in TOKENS)}
    FROM messages WHERE usage IS NOT NULL AND coalesce(usage->>'backend', 'api') <> 'cli'
    GROUP BY 1, 2
) turns GROUP BY day
"""  # noqa: S608 (column names are constants)
MONEY_SQL = """
SELECT day, sum(llm_calls) AS calls, sum(cost_usd) AS cost FROM usage_daily
WHERE scope IN ('global', 'eval') GROUP BY day
"""


def table(money: list[tuple], tokens: list[tuple], budget: float) -> str:
    """money rows: (day, calls, cost); token rows: (day, input, output, cache read, write)."""
    by_day = {d: [int(calls), float(cost), 0, 0, 0, 0] for d, calls, cost in money}
    for day, *counts in tokens:
        by_day.setdefault(day, [0, 0.0, 0, 0, 0, 0])[2:] = [int(c) for c in counts]
    head = f"{'day':<12}{'calls':>7}{'input':>10}{'output':>10}"
    head += f"{'cache read':>12}{'cache write':>13}{'cost $':>10}"
    lines = [head]
    totals = [0, 0.0, 0, 0, 0, 0]
    for day in sorted(by_day):
        calls, cost, inp, out, cached, written = by_day[day]
        lines.append(
            f"{day!s:<12}{calls:>7}{inp:>10}{out:>10}{cached:>12}{written:>13}{cost:>10.4f}"
        )
        totals = [a + b for a, b in zip(totals, by_day[day], strict=True)]
    calls, cost, inp, out, cached, written = totals
    lines.append(f"{'total':<12}{calls:>7}{inp:>10}{out:>10}{cached:>12}{written:>13}{cost:>10.4f}")
    lines.append(f"spent ${cost:.4f} of ${budget:.2f}, about ${budget - cost:.2f} left")
    return "\n".join(lines)


async def main(url: str, budget: float) -> None:
    async with await psycopg.AsyncConnection.connect(url) as conn:
        await conn.set_read_only(True)
        money = await (await conn.execute(MONEY_SQL)).fetchall()
        tokens = await (await conn.execute(TOKENS_SQL)).fetchall()
    print(table(money, tokens, budget))


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--budget", type=float, default=5.0, help="what you topped up, in dollars")
    ap.add_argument("--target", default="DATABASE_URL", help="env var holding the database URL")
    args = ap.parse_args()
    url = os.environ.get(args.target)
    if not url:
        sys.exit(f"{args.target} is not set")
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    asyncio.run(main(url, args.budget))
