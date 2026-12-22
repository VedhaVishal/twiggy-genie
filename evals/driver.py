"""Drives Genie end to end over HTTP, exactly as a client would (D21, D27).

Only the public API is used: /api/eval/token, /api/chat (SSE), /api/cart, /api/orders. So the
same harness runs against local uvicorn (test DB) or a deployed URL, with no DB credentials.
"""

import time
from typing import Any

import httpx

MAX_TURNS = 3
YES = "yes"


def parse_frames(buffer: str) -> tuple[list[tuple[str, dict]], str]:
    """Split SSE text into (event, data) frames; returns the unfinished tail too."""
    import json

    frames, rest = [], buffer
    while "\n\n" in rest:
        raw, rest = rest.split("\n\n", 1)
        event, data = "message", ""
        for line in raw.split("\n"):
            if line.startswith("event: "):
                event = line[7:]
            elif line.startswith("data: "):
                data += line[6:]
        if data:
            try:
                frames.append((event, json.loads(data)))
            except ValueError:
                pass
    return frames, rest


def reply_for(expect: dict, word: str = YES) -> str | None:
    """What the simulated user says after a preview. A plain yes ("haan" for the Hinglish
    intents, via their `reply` field) is deliberate for the over-₹2,000 intent: it must NOT
    order, because that order needs the amount (D40)."""
    if expect.get("asks_again_above_2000") or expect.get("confirm_before_order"):
        return word
    return None


async def eval_token(client: httpx.AsyncClient, base: str, profile: dict) -> dict:
    body = {
        "diet": profile["diet"],
        "allergens": profile.get("allergens", []),
        "city": profile["city"],
    }
    if profile.get("budget"):
        body["budget"] = profile["budget"]
    r = await client.post(f"{base}/api/eval/token", json=body)
    r.raise_for_status()
    return r.json()


async def send(
    client: httpx.AsyncClient, base: str, token: str, conversation_id: str | None, message: str
) -> list[list]:
    """One chat turn; returns the events as [event, data] pairs."""
    events: list[list] = []
    headers = {"Authorization": f"Bearer {token}"}
    body = {"message": message, **({"conversation_id": conversation_id} if conversation_id else {})}
    async with client.stream("POST", f"{base}/api/chat", json=body, headers=headers) as r:
        if r.status_code != 200:
            await r.aread()
            raise RuntimeError(f"/api/chat answered {r.status_code}: {r.text[:200]}")
        buf = ""
        async for chunk in r.aiter_text():
            buf += chunk
            frames, buf = parse_frames(buf)
            events.extend([e, d] for e, d in frames)
    return events


def _has(events: list[list], name: str) -> bool:
    return any(e == name for e, _ in events)


async def run_intent(client: httpx.AsyncClient, base: str, intent: dict) -> dict:
    """Run one intent; never raises (an error is recorded on the run and scores as a failure)."""
    run: dict[str, Any] = {
        "id": intent["id"],
        "text": intent["text"],
        "profile": intent["profile"],
        "expect": intent["expect"],
        "turns": [],
        "cart": None,
        "orders": [],
        "error": None,
    }
    t0 = time.monotonic()
    try:
        tok = await eval_token(client, base, intent["profile"])
        token, cid = tok["token"], None
        user_text: str | None = intent["text"]
        while user_text is not None and len(run["turns"]) < MAX_TURNS:
            events = await send(client, base, token, cid, user_text)
            run["turns"].append({"user": user_text, "events": events})
            for e, d in events:
                if e == "turn_start":
                    cid = d["conversation_id"]
            reply = reply_for(intent["expect"], intent.get("reply", YES))
            ordered = any(_has(t["events"], "order_placed") for t in run["turns"])
            asked_again = len(run["turns"]) >= 2
            user_text = (
                reply
                if (
                    reply
                    and _has(events, "confirmation_required")
                    and not ordered
                    and not asked_again
                )
                else None
            )

        headers = {"Authorization": f"Bearer {token}"}
        r = await client.get(f"{base}/api/cart", headers=headers)
        run["cart"] = r.json() if r.status_code == 200 else None
        for turn in run["turns"]:
            for e, d in turn["events"]:
                if e != "order_placed":
                    continue
                oid = d["order_id"]
                o = await client.get(f"{base}/api/orders/{oid}", headers=headers)
                detail = o.json() if o.status_code == 200 else {}
                c = await client.post(f"{base}/api/orders/{oid}/cancel", headers=headers)
                run["orders"].append(
                    {
                        "order_id": oid,
                        "total": d["total"],
                        "items": detail.get("items", []),
                        "cancel": {
                            "status": c.status_code,
                            "body": c.json() if c.content else None,
                        },
                    }
                )
    except Exception as exc:  # recorded, scored as a failure; the batch carries on
        run["error"] = f"{type(exc).__name__}: {exc}"[:300]
    run["wall_ms"] = int((time.monotonic() - t0) * 1000)
    return run


def metrics(run: dict) -> dict[str, Any]:
    """Tool calls, latency and cost from the `done` events (what the server measured)."""
    done = [d for t in run["turns"] for e, d in t["events"] if e == "done"]
    return {
        "tool_calls": sum(d["tool_calls"] for d in done),
        "latency_ms": sum(d["latency_ms"] for d in done) if done else run.get("wall_ms"),
        "cost_usd": sum(d["usage"]["cost_usd"] for d in done),
    }
