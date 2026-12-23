"""Test doubles for the agent: no live API, no network, no DB."""

from types import SimpleNamespace
from typing import Any

from app.genie.mcp_client import McpUnavailable, ToolResult


class Block(SimpleNamespace):
    def model_dump(self, **_):
        return {k: v for k, v in self.__dict__.items() if v is not None}


def text(t: str) -> Block:
    return Block(type="text", text=t)


def use(call_id: str, name: str, **inp: Any) -> Block:
    return Block(type="tool_use", id=call_id, name=name, input=inp)


class Resp:
    def __init__(self, *blocks: Block, stop="end_turn", inp=100, out=20, read=0):
        self.content = list(blocks)
        self.stop_reason = "tool_use" if any(b.type == "tool_use" for b in blocks) else stop
        self.usage = SimpleNamespace(
            input_tokens=inp,
            output_tokens=out,
            cache_read_input_tokens=read,
            cache_creation_input_tokens=0,
        )


class _Stream:
    def __init__(self, resp: Resp):
        self._resp = resp

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    @property
    def text_stream(self):
        async def gen():
            for b in self._resp.content:
                if b.type == "text":
                    yield b.text

        return gen()

    async def get_final_message(self):
        return self._resp


class FakeClient:
    """Plays scripted responses (or raises scripted exceptions) in order; records requests."""

    def __init__(self, *script):
        self.script = list(script)
        self.requests: list[dict] = []
        self.messages = self

    def stream(self, **kwargs):
        self.requests.append(kwargs)
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return _Stream(item)


class FakeMcp:
    def __init__(self, results: dict[str, ToolResult | Exception], tools=None):
        self.results = results
        self.calls: list[tuple[str, dict]] = []
        self.tools = tools or [
            {"name": n, "description": n, "input_schema": {"type": "object", "properties": {}}}
            for n in ("search_restaurants", "preview_order", "place_order", "add_to_cart")
        ]

    async def list_tools(self):
        return self.tools

    async def call_tool(self, name, arguments):
        self.calls.append((name, arguments))
        r = self.results[name]
        if isinstance(r, Exception):
            raise r
        return r


class MemStore:
    def __init__(self, rows=None):
        self.rows: list[dict] = list(rows or [])

    async def load(self, conversation_id):
        return list(self.rows)

    async def append(self, conversation_id, role, content, **kw):
        row = {
            "id": len(self.rows) + 1,
            "role": role,
            "content": content,
            "is_clarifying": kw.get("is_clarifying", False),
            "pending_confirmation_id": kw.get("pending_confirmation_id"),
            "usage": kw.get("usage"),
        }
        self.rows.append(row)
        return row


class MemSpend:
    def __init__(self, ok=True):
        self.ok, self.recorded = ok, []

    async def allowed(self, user_id, is_eval):
        return self.ok

    async def record(self, user_id, is_eval, cost_usd):
        self.recorded.append(cost_usd)

    async def reserve(self, user_id, is_eval, estimate):
        return self.ok

    async def settle(self, user_id, is_eval, estimate, cost_usd):
        if cost_usd:
            self.recorded.append(cost_usd)


def ok(payload: dict) -> ToolResult:
    return ToolResult(True, payload)


def refused(code: str, message="no") -> ToolResult:
    return ToolResult(False, {"error": {"code": code, "message": message, "details": {}}})


UNAVAILABLE = McpUnavailable("boom")
