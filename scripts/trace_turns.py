"""Where does a chat turn's time go? Runs the real app, the live (API) agent loop and the real
/mcp against the TEST database, with a scripted model, and records every step.

The model is faked, so this measures OUR overhead only: connections, queries, MCP hops.
Token sizes are estimated from the exact requests the agent would send.

    uv run python -m scripts.trace_turns --runs 5 --json trace.json
"""

import argparse
import asyncio
import contextlib
import contextvars
import functools
import json
import os
import statistics
import sys
import time
from collections import defaultdict
from types import SimpleNamespace

import httpx
import psycopg
from dotenv import load_dotenv

PORT = 8010
load_dotenv()
if not os.environ.get("TEST_DATABASE_URL"):
    sys.exit("TEST_DATABASE_URL is required: this creates users and orders.")
os.environ.update(
    DATABASE_URL=os.environ["TEST_DATABASE_URL"],
    GENIE_BACKEND="api",
    MCP_URL=f"http://127.0.0.1:{PORT}/mcp",
)

import uvicorn  # noqa: E402
from mcp import ClientSession  # noqa: E402

from app import auth, db, preferences  # noqa: E402
from app.genie import mcp_client, runtime, store  # noqa: E402
from app.main import app  # noqa: E402

SPANS: list[tuple[str, str, float]] = []  # (turn label, step, ms)
REQUESTS: list[dict] = []  # what each model call would have sent
turn_label = "setup"
step_name = contextvars.ContextVar("step", default="other")


def note(step: str, started: float) -> None:
    SPANS.append((turn_label, step, (time.perf_counter() - started) * 1000))


def timed(owner, name: str, step: str) -> None:
    """Replace owner.name with a version that records how long it took."""
    fn = getattr(owner, name)

    @functools.wraps(fn)
    async def wrapper(*a, **k):
        token, started = step_name.set(step), time.perf_counter()
        try:
            return await fn(*a, **k)
        finally:
            step_name.reset(token)
            note(step, started)

    setattr(owner, name, wrapper)


def instrument() -> None:
    connect, execute = db.connect, psycopg.AsyncCursor.execute

    async def traced_connect(*a, **k):
        started = time.perf_counter()
        try:
            return await connect(*a, **k)
        finally:
            note("db connect", started)

    async def traced_execute(self, *a, **k):
        started = time.perf_counter()
        try:
            return await execute(self, *a, **k)
        finally:
            note(f"query in {step_name.get()}", started)

    db.connect, psycopg.AsyncCursor.execute = traced_connect, traced_execute
    timed(auth, "verify_token", "auth")
    timed(preferences, "get_preferences", "profile: preferences")
    timed(preferences, "recent_orders", "profile: recent orders")
    timed(runtime, "cart_summary", "profile: cart")
    timed(runtime, "closed_now", "profile: closed_now search")
    for name in ("purge_old", "create_conversation", "owns", "chats_last_hour", "claim",
                 "log_chat", "release"):  # fmt: skip
        timed(store.SqlStore, name, f"chat setup: {name}")
    timed(store.SqlStore, "append", "history: save message")
    timed(store.SqlStore, "load", "history: load")
    timed(store.SqlStore, "is_eval", "profile: is_eval")
    timed(store.SqlSpend, "reserve", "spend: reserve")
    timed(store.SqlSpend, "settle", "spend: settle")
    timed(ClientSession, "initialize", "mcp: initialize")
    timed(mcp_client.HttpMcp, "list_tools", "mcp: list_tools")
    call_tool = mcp_client.HttpMcp.call_tool

    async def traced_call(self, name, args):
        started = time.perf_counter()
        try:
            return await call_tool(self, name, args)
        finally:
            note(f"tool: {name}", started)

    mcp_client.HttpMcp.call_tool = traced_call


# --- the scripted model ----------------------------------------------------------------------


class Block(SimpleNamespace):
    def model_dump(self, **_):
        return dict(self.__dict__)


def last_result(messages: list[dict], key: str) -> str:
    for message in reversed(messages):
        for block in message["content"] if isinstance(message["content"], list) else []:
            if isinstance(block, dict) and block.get("type") == "tool_result":
                raw = block["content"]
                raw = raw if isinstance(raw, str) else raw[0]["text"]
                if key in raw:
                    return json.loads(raw)[key]
    raise LookupError(key)


class ScriptedModel:
    """Order turn: search, add, preview, reply (the shape the evals show). Yes: no model."""

    def __init__(self):
        self.messages, self.queue, self.n = self, [], 0

    def start(self, kind: str) -> None:
        self.queue = (
            [
                ("search_restaurants", {"query": "paneer"}),
                ("add_to_cart", {"dish_id": "D0001", "quantity": 1, "replace_cart": True}),
                ("preview_order", {}),
                "Here is your order. Reply yes to place it.",
            ]
            if kind == "order"
            else []  # D84: a yes needs no model
        )

    def stream(self, **request):
        REQUESTS.append({"turn": turn_label, **request})
        item = self.queue.pop(0)
        if isinstance(item, str):
            blocks, stop = [Block(type="text", text=item)], "end_turn"
        else:
            name, args = item
            if args is None:
                args = {"confirmation_id": last_result(request["messages"], "confirmation_id")}
            self.n += 1
            blocks = [Block(type="tool_use", id=f"t{self.n}", name=name, input=args)]
            stop = "tool_use"
        usage = SimpleNamespace(
            input_tokens=0, output_tokens=0,
            cache_read_input_tokens=0, cache_creation_input_tokens=0,
        )  # fmt: skip
        return _Stream(SimpleNamespace(content=blocks, stop_reason=stop, usage=usage))


class _Stream:
    def __init__(self, response):
        self.response = response

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    @property
    def text_stream(self):
        async def gen():
            for b in self.response.content:
                if b.type == "text":
                    yield b.text

        return gen()

    async def get_final_message(self):
        return self.response


# --- driving it ------------------------------------------------------------------------------


async def chat(client, token: str, message: str, conversation: str | None):
    body = {"message": message, "conversation_id": conversation}
    started, first, events = time.perf_counter(), None, []
    async with client.stream(
        "POST", "/api/chat", json=body, headers={"Authorization": f"Bearer {token}"}
    ) as response:
        async for line in response.aiter_lines():
            if line.startswith("event:"):
                first = first or (time.perf_counter() - started) * 1000
                events.append(line[6:].strip())
            elif line.startswith("data:"):
                data = json.loads(line[5:])
                conversation = data.get("conversation_id", conversation)
                if events[-1] in ("error", "guardrail"):
                    print("  !", events[-1], data)
    return conversation, (time.perf_counter() - started) * 1000, first, events


async def main(runs: int, out: str | None) -> None:
    global turn_label
    instrument()
    model = ScriptedModel()
    runtime.runtime.client = lambda: model
    server = uvicorn.Server(uvicorn.Config(app, port=PORT, log_level="warning"))
    serving = asyncio.create_task(server.serve())
    while not server.started:  # noqa: ASYNC110 (uvicorn has no event)
        await asyncio.sleep(0.05)
    turns = []
    async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{PORT}", timeout=90) as client:
        conn = await db.connect()
        rtt = []
        for _ in range(10):
            started = time.perf_counter()
            await conn.execute("SELECT 1")
            rtt.append((time.perf_counter() - started) * 1000)
        await conn.close()
        for i in range(runs):
            profile = {"diet": "nonveg", "allergens": [], "city": "Bengaluru"}
            token = (await client.post("/api/eval/token", json=profile)).json()["token"]
            conversation = None
            for kind, message in (("order", "order me a paneer dish"), ("yes", "yes")):
                turn_label = f"{kind}#{i}"
                model.start(kind)
                conversation, total, first, events = await chat(
                    client, token, message, conversation
                )
                await asyncio.sleep(0.5)  # let the lease release finish
                want = "order_placed" if kind == "yes" else "confirmation_required"
                ok = want in events
                turns.append({"turn": turn_label, "total_ms": total, "first_ms": first, "ok": ok})
    server.should_exit = True
    with contextlib.suppress(asyncio.CancelledError):
        await serving
    report(turns, statistics.median(rtt), out)


def tokens(obj) -> int:
    """Rough estimate, 3.6 characters a token. Not a tokenizer count."""
    return round(len(obj if isinstance(obj, str) else json.dumps(obj, default=str)) / 3.6)


def report(turns: list[dict], rtt: float, out: str | None) -> None:
    result = {"db_round_trip_ms": round(rtt, 1), "turns": turns, "kinds": {}}
    for kind in ("order", "yes"):
        mine = [t for t in turns if t["turn"].startswith(kind)]
        per_turn: dict[str, list[tuple[int, float]]] = defaultdict(list)
        for t in mine:
            steps: dict[str, list[float]] = defaultdict(list)
            for label, step, ms in SPANS:
                if label == t["turn"]:
                    steps["all queries" if step.startswith("query in") else step].append(ms)
                    if step.startswith("query in"):
                        steps[step].append(ms)
            for step, values in steps.items():
                per_turn[step].append((len(values), sum(values)))
        steps = {
            step: {
                "count": statistics.median(c for c, _ in v),
                "ms": round(statistics.median(ms for _, ms in v)),
            }
            for step, v in per_turn.items()
        }
        calls = [r for r in REQUESTS if r["turn"] == mine[0]["turn"]]
        result["kinds"][kind] = {
            "ok": sum(t["ok"] for t in mine),
            "runs": len(mine),
            "total_ms": round(statistics.median(t["total_ms"] for t in mine)),
            "first_event_ms": round(statistics.median(t["first_ms"] for t in mine)),
            "steps": steps,
            "model_calls": [
                {
                    "tools": tokens(c["tools"]),
                    "prompt": tokens(c["system"][0]["text"]),
                    "profile": tokens(c["system"][1]["text"]),
                    "history": tokens(c["messages"]),
                }
                for c in calls
            ],
        }
    if out:
        with open(out, "w", encoding="utf-8") as f:
            json.dump(result, f, indent=1)
    print(f"database round trip: {rtt:.0f} ms")
    for kind, k in result["kinds"].items():
        print(f"\n{kind} turn: {k['total_ms']} ms (first event {k['first_event_ms']} ms), "
              f"{k['ok']}/{k['runs']} ok")  # fmt: skip
        for step, v in sorted(k["steps"].items(), key=lambda kv: -kv[1]["ms"]):
            print(f"  {v['ms']:>6} ms  x{v['count']:g}  {step}")
        for c in k["model_calls"]:
            print("  model call, est. tokens:", c)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=5)
    ap.add_argument("--json")
    args = ap.parse_args()
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    asyncio.run(main(args.runs, args.json))
