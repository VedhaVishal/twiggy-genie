"""SSE plumbing (D25, contracts/sse_events.md). Owner: genie."""

import asyncio
import json
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

TERMINAL = {"DELIVERED", "CANCELLED"}
ORDER_STREAM_SECONDS = 25  # the browser reopens it (D2, D25)


def fmt(event: str, data: dict[str, Any]) -> str:
    """One SSE frame: an `event:` line, a `data:` line (one line of JSON), a blank line."""
    body = json.dumps(data, ensure_ascii=False, default=str)
    return f"event: {event}\ndata: {body}\n\n"


async def order_events(
    track: Callable[[], Awaitable[dict[str, Any]]],
    *,
    interval_s: float = 2.0,
    max_s: float = ORDER_STREAM_SECONDS,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    clock: Callable[[], float] = time.monotonic,
) -> AsyncIterator[tuple[str, dict[str, Any]]]:
    """`order_status` on the first read and on every change, then close at a terminal status
    or after `max_s`. `track` returns {order_id, status, eta_remaining_minutes}."""
    start, last = clock(), None
    while True:
        t = await track()
        status = t["status"]
        if status != last:
            last = status
            yield (
                "order_status",
                {
                    "order_id": t["order_id"],
                    "status": status,
                    "eta_remaining_minutes": t["eta_remaining_minutes"],
                    "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                },
            )
        if status in TERMINAL or clock() - start >= max_s:
            return
        await sleep(interval_s)
