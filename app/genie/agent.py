"""Genie's agent: a manual Claude tool loop around our own /mcp (D21, D22). Owner: genie.

The model proposes; code decides. Around it, in code (not in the prompt):
- the yes-gate before place_order (D34, gate.py),
- the clarify cap (D24, policy.py),
- the tool-call cap per turn (D38) and the spend check before each model call (D38),
- typed error handling (D37): place_order is never retried after an ambiguous failure.

`Agent.run_turn` is an async generator of SSE-shaped events (contracts/sse_events.md).
Everything outside the model (MCP, the DB, spend) is injected, so tests use fakes.
"""

import json
import time
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

import anthropic

from app.genie.gate import AWAITING, check_place_order
from app.genie.mcp_client import McpTools, McpUnavailable, ToolResult, to_anthropic_tools
from app.genie.policy import may_ask_clarifying_question
from app.genie.settings import PRICES, GenieSettings

PROMPT_PATH = Path(__file__).with_name("prompt.md")
CART_TOOLS = {"add_to_cart", "update_cart_item", "view_cart"}
REPREVIEW = (
    "The user replied to the last preview with something other than a yes, so it can't be "
    "used any more. Call preview_order again and ask them to confirm the new preview."
)
NO_MORE_QUESTIONS = (
    "You have already asked the user a clarifying question in this request. Do not ask another. "
    "Act on reasonable defaults and the user's profile, and show a preview."
)


def load_prompt(path: Path = PROMPT_PATH) -> tuple[str, str]:
    """(version, text). Line 1 is `PROMPT_VERSION=<v>` (D39); the text excludes it, so the
    cached prefix is the same bytes on every request."""
    first, _, rest = path.read_text(encoding="utf-8").partition("\n")
    if not first.startswith("PROMPT_VERSION="):
        raise ValueError("prompt.md line 1 must be PROMPT_VERSION=<version>")
    return first.split("=", 1)[1].strip(), rest.strip() + "\n"


class Store(Protocol):
    async def load(self, conversation_id: str) -> list[dict]: ...

    async def append(
        self,
        conversation_id: str,
        role: str,
        content: list[dict],
        *,
        is_clarifying: bool = False,
        pending_confirmation_id: str | None = None,
        usage: dict | None = None,
    ) -> dict: ...


class Spend(Protocol):
    async def allowed(self, user_id: str, is_eval: bool) -> bool: ...
    async def record(self, user_id: str, is_eval: bool, cost_usd: float) -> None: ...


@dataclass
class Usage:
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    cost_usd: float = 0.0

    def add(self, u: Any, model: str) -> float:
        inp = getattr(u, "input_tokens", 0) or 0
        out = getattr(u, "output_tokens", 0) or 0
        read = getattr(u, "cache_read_input_tokens", 0) or 0
        write = getattr(u, "cache_creation_input_tokens", 0) or 0
        p_in, p_out = PRICES.get(model, PRICES["claude-sonnet-5-5"])
        cost = (inp * p_in + write * p_in * 1.25 + read * p_in * 0.1 + out * p_out) / 1_000_000
        self.input_tokens += inp
        self.output_tokens += out
        self.cache_read_tokens += read
        self.cache_write_tokens += write
        self.cost_usd += cost
        return cost


@dataclass
class UserCtx:
    user_id: str
    profile: dict[str, Any]  # diet, allergens, default_budget, city: goes AFTER the cached prefix
    is_eval: bool = False


@dataclass
class _Turn:
    usage: Usage = field(default_factory=Usage)
    tool_calls: int = 0
    pending_id: str | None = None
    placed: bool = False


def error_for(exc: Exception) -> tuple[str, str]:
    """Typed model-call failures -> (code, plain sentence) (D37)."""
    if isinstance(exc, anthropic.APITimeoutError | anthropic.APIConnectionError):
        return "MODEL_BUSY", "Genie is busy, try again in a moment."
    if isinstance(exc, anthropic.RateLimitError):
        return "MODEL_BUSY", "Genie is busy, try again in a moment."
    if isinstance(exc, anthropic.APIStatusError):
        if exc.status_code >= 500 or exc.status_code == 529:
            return "MODEL_BUSY", "Genie is busy, try again in a moment."
        return "MODEL_ERROR", "Genie hit a problem and couldn't answer. Please try again."
    return "INTERNAL", "Something went wrong. Please try again."


def summarize(name: str, res: ToolResult) -> str:
    p = res.payload
    if not res.ok:
        e = p.get("error", {})
        return f"{e.get('code', 'ERROR')}: {e.get('message', '')}"[:160]
    if name == "search_restaurants":
        return f"{p.get('total_matches', len(p.get('restaurants', [])))} restaurants"
    if name == "get_menu":
        return f"{len(p.get('dishes', []))} dishes"
    if name in CART_TOOLS:
        c = p.get("cart", {})
        return f"cart: {len(c.get('lines', []))} items, ₹{c.get('total', 0)}"
    if name == "preview_order":
        return f"preview ₹{p.get('total')}, {p.get('eta_minutes')} min"
    if name == "place_order":
        return f"order {p.get('order_id')} placed"
    return "ok"


PREVIEW_FIELDS = (
    "confirmation_id",
    "total",
    "eta_minutes",
    "cart",
    "requires_high_value_ack",
    "reasons",
    "expires_at",
    "deliver_to",  # the full address: for the user's screen, not the model (for_model)
)


def for_model(payload: dict) -> dict:
    """The model gets the area and city, never the street line (D55). delivery_label is
    "<address line>, <locality>, <city>", so the last two parts are safe to keep."""
    label = payload.get("deliver_to")
    if not isinstance(label, str):
        return payload
    return {**payload, "deliver_to": ", ".join(label.split(", ")[-2:])}


def result_events(name: str, res: ToolResult) -> list[tuple[str, dict]]:
    """SSE events a successful tool result implies, shared by both backends (D41)."""
    if not res.ok:
        return []
    p = res.payload
    if name in CART_TOOLS and "cart" in p:
        return [("cart_updated", {"cart": p["cart"]})]
    if name == "preview_order":
        return [("confirmation_required", {k: p.get(k) for k in PREVIEW_FIELDS})]
    if name == "place_order":
        return [
            (
                "order_placed",
                {
                    "order_id": p.get("order_id"),
                    "total": p.get("total"),
                    "eta_minutes": p.get("eta_minutes"),
                },
            )
        ]
    return []


def _dump(block: Any) -> dict:
    return block.model_dump(mode="json", exclude_none=True)


def _rows_to_messages(rows: list[dict]) -> list[dict]:
    return [
        {"role": r["role"], "content": r["content"]} for r in sorted(rows, key=lambda r: r["id"])
    ]


def _cache_last(messages: list[dict]) -> list[dict]:
    """A cache breakpoint on the newest message, so the next call reads the history from cache
    instead of paying for it again. Copies: the stored rows are never touched."""
    if not messages:
        return messages
    *head, last = messages
    *blocks, tail = last["content"]
    content = [*blocks, {**tail, "cache_control": {"type": "ephemeral"}}]
    return [*head, {**last, "content": content}]


def _err(code: str, message: str, details: dict | None = None) -> ToolResult:
    return ToolResult(
        False, {"error": {"code": code, "message": message, "details": details or {}}}
    )


class Agent:
    def __init__(
        self,
        client: Any,  # anthropic.AsyncAnthropic (or a fake with the same surface)
        mcp: McpTools,
        store: Store,
        spend: Spend,
        cfg: GenieSettings,
        model: str,
        prompt: tuple[str, str] | None = None,
    ):
        self.client, self.mcp, self.store, self.spend = client, mcp, store, spend
        self.cfg, self.model = cfg, model
        self.prompt_version, self.prompt_text = prompt or load_prompt()

    async def run_turn(
        self,
        conversation_id: str,
        user: UserCtx,
        message: str | None = None,
        *,
        confirm_button: tuple[str, bool] | None = None,  # (confirmation_id, high_value_ack)
        turn_id: str | None = None,
    ) -> AsyncIterator[tuple[str, dict]]:
        """One user turn. A typed message, or a Confirm click (equivalent to "yes", D34)."""
        t0 = time.monotonic()
        turn = _Turn()
        turn_id = turn_id or uuid.uuid4().hex[:12]
        button_id, button_ack = confirm_button or (None, False)
        text = message if message is not None else "yes"
        await self.store.append(conversation_id, "user", [{"type": "text", "text": text}])
        tools = to_anthropic_tools(await self.mcp.list_tools())

        rows = await self.store.load(conversation_id)
        extra_system = None if may_ask_clarifying_question(rows) else NO_MORE_QUESTIONS
        corrected = False

        while True:
            if not await self.spend.allowed(user.user_id, user.is_eval):
                yield (
                    "error",
                    {
                        "code": "SPEND_CAP",
                        "message": "Genie is resting for today. Please try again tomorrow.",
                    },
                )
                return
            final = turn.tool_calls >= self.cfg.max_tool_calls_per_turn
            try:
                resp = None
                async for kind, val in self._model_call(rows, user, tools, extra_system, final):
                    if kind == "token":
                        yield "token", {"text": val}
                    else:
                        resp = val
            except Exception as exc:  # typed below; never leak provider text to the user
                code, msg = error_for(exc)
                yield "error", {"code": code, "message": msg}
                return
            cost = turn.usage.add(resp.usage, self.model)
            await self.spend.record(user.user_id, user.is_eval, cost)

            blocks = [_dump(b) for b in resp.content]
            uses = [b for b in resp.content if b.type == "tool_use"]
            text_out = "".join(b.text for b in resp.content if b.type == "text")

            if resp.stop_reason == "refusal":
                yield (
                    "error",
                    {"code": "MODEL_REFUSED", "message": "I can't help with that request."},
                )
                await self._store_assistant(conversation_id, blocks, turn, False)
                return

            if not uses:
                asked = (
                    text_out.rstrip().endswith("?") and turn.tool_calls == 0 and not turn.pending_id
                )
                if asked and extra_system and not corrected:
                    # Cap reached but the model asked anyway: one corrective retry, not stored.
                    corrected = True
                    yield (
                        "guardrail",
                        {"code": "CLARIFY_CAP", "message": "Asked again after the cap; retrying."},
                    )
                    continue
                await self._store_assistant(conversation_id, blocks, turn, asked)
                break

            results = []
            for use in uses:
                turn.tool_calls += 1
                over = turn.tool_calls > self.cfg.max_tool_calls_per_turn
                yield "tool_call", {"call_id": use.id, "name": use.name, "input": use.input}
                if over:
                    res = _err(
                        "TOOL_CALL_LIMIT", "Too many tool calls this turn; stop and summarise."
                    )
                else:
                    res = None
                    async for ev in self._dispatch(use, rows, button_id, button_ack, turn):
                        if isinstance(ev, ToolResult):
                            res = ev
                        else:
                            yield ev
                yield (
                    "tool_result",
                    {
                        "call_id": use.id,
                        "name": use.name,
                        "ok": res.ok,
                        "summary": summarize(use.name, res),
                        **({} if res.ok else {"error_code": res.payload["error"]["code"]}),
                    },
                )
                results.append(
                    {
                        "type": "tool_result",
                        "tool_use_id": use.id,
                        "content": json.dumps(for_model(res.payload), ensure_ascii=False),
                        **({} if res.ok else {"is_error": True}),
                    }
                )
            await self._store_assistant(conversation_id, blocks, turn, False)
            await self.store.append(conversation_id, "user", results)
            rows = await self.store.load(conversation_id)

        u = turn.usage
        yield (
            "done",
            {
                "turn_id": turn_id,
                "usage": {
                    "input_tokens": u.input_tokens,
                    "output_tokens": u.output_tokens,
                    "cache_read_tokens": u.cache_read_tokens,
                    "cost_usd": round(u.cost_usd, 6),
                },
                "tool_calls": turn.tool_calls,
                "latency_ms": int((time.monotonic() - t0) * 1000),
            },
        )

    async def _store_assistant(self, cid: str, blocks: list[dict], turn: _Turn, clarifying: bool):
        u = turn.usage
        await self.store.append(
            cid,
            "assistant",
            blocks,
            is_clarifying=clarifying,
            pending_confirmation_id=turn.pending_id,
            usage={
                "prompt_version": self.prompt_version,
                "model": self.model,
                "input_tokens": u.input_tokens,
                "output_tokens": u.output_tokens,
                "cache_read_tokens": u.cache_read_tokens,
                "cost_usd": round(u.cost_usd, 6),
            },
        )
        turn.pending_id = None  # a preview flags only the row that carried it

    async def _model_call(self, rows, user: UserCtx, tools, extra_system, final: bool):
        system = [
            {"type": "text", "text": self.prompt_text, "cache_control": {"type": "ephemeral"}},
            {"type": "text", "text": "User profile: " + json.dumps(user.profile, sort_keys=True)},
        ]
        messages = _cache_last(_rows_to_messages(rows))
        if extra_system:
            messages.append({"role": "system", "content": extra_system})
        kwargs: dict[str, Any] = {
            "model": self.model,
            "max_tokens": self.cfg.max_tokens,
            "system": system,
            "tools": tools,
            "tool_choice": {"type": "none"} if final else {"type": "auto"},
            # The clarify-cap message isn't stored and the profile can change mid-chat, so a
            # past thinking block may fail Anthropic's prefix check: drop it, don't 400.
            "thinking": {
                "type": "adaptive",
                "block_binding": {"prefix_mismatch_behavior": "drop_block"},
            },
            "extra_headers": {"anthropic-beta": "thinking-binding-controls-2026-08-01"},
            "output_config": {"effort": self.cfg.effort},
            "messages": messages,
        }
        async with self.client.messages.stream(**kwargs) as stream:
            async for t in stream.text_stream:
                yield "token", t
            yield "final", await stream.get_final_message()

    async def _dispatch(self, use, rows, button_id, button_ack, turn: _Turn):
        """Run one tool call; yields side-effect events, then the ToolResult."""
        name, args = use.name, dict(use.input)
        if name == "place_order":
            decision = check_place_order(
                str(args.get("confirmation_id", "")), rows, button_id, button_ack
            )
            if not decision.allowed:
                yield "guardrail", {"code": AWAITING, "message": decision.reason}
                if decision.needs_amount is not None:  # D40: ask for the amount, don't order
                    msg = (
                        "This order needs a second confirmation of the amount. Restate the "
                        "total and the reason, and ask the user to reply 'yes' with "
                        f"₹{decision.needs_amount}."
                    )
                elif decision.stale:
                    msg = REPREVIEW
                else:
                    msg = "Wait for the user's explicit yes to the latest preview."
                yield _err(AWAITING, msg)
                return
            args["high_value_ack"] = decision.high_value_ack  # only the gate can set it (D40)
        try:
            res = await self.mcp.call_tool(name, args)
        except McpUnavailable:
            if name == "place_order":  # outcome unknown: never retry automatically (D37)
                res = _err(
                    "ORDER_OUTCOME_UNKNOWN",
                    "The ordering service didn't answer, so the order may or may not exist. "
                    "Tell the user to check My Orders before trying again.",
                )
            else:
                res = _err("MCP_UNAVAILABLE", "The ordering service is unreachable right now.")
            yield res
            return
        if res.ok and name == "preview_order":
            turn.pending_id = res.payload.get("confirmation_id")
        if res.ok and name == "place_order":
            turn.placed = True
        for ev in result_events(name, res):
            yield ev
        yield res
