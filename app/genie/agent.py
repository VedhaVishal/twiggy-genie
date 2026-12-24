"""Genie's agent: a manual Claude tool loop around our own /mcp (D21, D22). Owner: genie.

The model proposes; code decides. Around it, in code (not in the prompt):
- the yes-gate before place_order (D34, gate.py),
- the clarify cap (D24, policy.py),
- the tool-call cap per turn (D38) and the spend check before each model call (D38),
- typed error handling (D37): place_order is never retried after an ambiguous failure.

`Agent.run_turn` is an async generator of SSE-shaped events (contracts/sse_events.md).
Everything outside the model (MCP, the DB, spend) is injected, so tests use fakes.
"""

import asyncio
import contextlib
import importlib
import json
import re
import time
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

import anthropic

from app.genie.check import mismatch
from app.genie.gate import AWAITING, _human_text, check_place_order, is_negative
from app.genie.mcp_client import McpTools, McpUnavailable, ToolResult, to_anthropic_tools
from app.genie.policy import may_ask_clarifying_question, script_note
from app.genie.redact import redact
from app.genie.settings import PRICES, GenieSettings
from app.genie.timing import begin, lap, steps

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
    async def reserve(self, user_id: str, is_eval: bool, estimate: float) -> bool: ...
    async def settle(
        self, user_id: str, is_eval: bool, estimate: float, cost_usd: float
    ) -> None: ...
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
    turn_id: str = ""
    answered: bool = False  # replied without the model (D84)
    started: float = field(default_factory=time.monotonic)

    def elapsed_ms(self) -> int:
        return int((time.monotonic() - self.started) * 1000)

    tool_calls: int = 0
    pending_id: str | None = None
    placed: bool = False
    deadline: float = 0.0
    model: str = ""
    said: str = ""
    message_id: int | None = None
    unknown: bool = False  # place_order got no answer


def _transport_errors() -> tuple[type, ...]:
    found: list[type] = []
    for name in ("httpx", "httpx2"):  # whichever the installed SDK uses
        with contextlib.suppress(ImportError):
            found.append(importlib.import_module(name).TransportError)
    return tuple(found)


TRANSPORT_ERRORS = _transport_errors()


def is_timeout(exc: Exception) -> bool:
    return isinstance(exc, anthropic.APITimeoutError) or "Timeout" in type(exc).__name__


def error_for(exc: Exception) -> tuple[str, str]:
    """Typed model-call failures -> (code, plain sentence) (D37)."""
    busy = anthropic.APITimeoutError, anthropic.APIConnectionError, *TRANSPORT_ERRORS
    if isinstance(exc, busy):  # the transport ones happen mid-stream, unwrapped by the SDK
        return "MODEL_BUSY", "Genie is busy, try again in a moment."
    if isinstance(exc, anthropic.RateLimitError):
        return "MODEL_BUSY", "Genie is busy, try again in a moment."
    if isinstance(exc, anthropic.APIStatusError):
        body = exc.body if isinstance(exc.body, dict) else {}
        kind = (body.get("error") or body).get("type")  # an SSE error arrives on a 200
        if exc.status_code >= 500 or kind in ("overloaded_error", "api_error", "rate_limit_error"):
            return "MODEL_BUSY", "Genie is busy, try again in a moment."
        return "MODEL_ERROR", "Genie hit a problem and couldn't answer. Please try again."
    return "INTERNAL", "Something went wrong. Please try again."


BUSY = "Genie is busy, try again in a moment."
ESTIMATE_TOKENS = (12_000, 800)  # a typical call, for the spend reservation (D63)


def estimate_cost(model: str) -> float:
    p_in, p_out = PRICES.get(model, PRICES["claude-sonnet-5-5"])
    return (ESTIMATE_TOKENS[0] * p_in + ESTIMATE_TOKENS[1] * p_out) / 1_000_000


def trim(rows: list[dict], keep: int) -> list[dict]:
    """Send only the recent turns (D65). Cuts at a message the user typed, so a tool_use is
    never parted from its result, and in chunks of half the window, so the cached prefix
    stays the same for several turns. Keeps between `keep` and 1.5 x `keep` turns."""
    ordered = sorted(rows, key=lambda r: r["id"])
    starts = [i for i, r in enumerate(ordered) if _human_text(r) is not None]
    step = max(keep // 2, 1)
    drop = max(len(starts) - keep, 0) // step * step
    return ordered[starts[drop] :] if drop else ordered


class TurnTimeout(Exception):
    pass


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


_ROMAN_HINDI = {"nahi", "nahin", "ruko", "ruk", "mat", "karo", "abhi", "rehne", "na"}


def _hinglish(text: str) -> bool:
    """Roman-script Hindi words or any Devanagari: reply in kind."""
    words = set(re.findall(r"\w+", text.casefold()))
    return bool(words & _ROMAN_HINDI) or any("ऀ" <= ch <= "ॿ" for ch in text)


def _first_reply_after(rows: list[dict], preview_id: str) -> bool:
    """True when the newest user text row is the first human reply after that preview."""
    seen = False
    replies = 0
    for r in sorted(rows, key=lambda r: r["id"]):
        if r.get("pending_confirmation_id") == preview_id:
            seen, replies = True, 0
        elif seen and r["role"] == "user":
            blocks = r["content"] if isinstance(r["content"], list) else []
            if any(b.get("type") == "text" for b in blocks) and not any(
                b.get("type") == "tool_result" for b in blocks
            ):
                replies += 1
    return seen and replies == 1


def amount_reply(amount: int) -> str:
    return (
        f"This order is ₹{amount}, which needs a second confirmation. "
        f'Reply "yes ₹{amount}" to place it, or tell me what to change.'
    )


def declined_reply(message: str) -> str:
    if _hinglish(message):
        return "Theek hai, order nahi kiya. Kya badalna hai batao."
    return "Okay, I haven't ordered anything. What would you like to change?"


def placed_reply(payload: dict, message: str | None) -> str:
    order, total, eta = payload.get("order_id"), payload.get("total"), payload.get("eta_minutes")
    if message and _hinglish(message):
        return f"Ho gaya! Order {order} place ho gaya: ₹{total}, lagbhag {eta} minute mein."
    return f"Done! Order {order} is placed: ₹{total}, arriving in about {eta} minutes."


UNKNOWN_REPLY = "I couldn't confirm the order. Please check My Orders before trying again."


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
        voice: bool = False,  # the message came from the microphone (D75)
    ) -> AsyncIterator[tuple[str, dict]]:
        """One user turn. A typed message, or a Confirm click (equivalent to "yes", D34)."""
        t0 = time.monotonic()
        begin()
        turn = _Turn(deadline=t0 + self.cfg.turn_deadline_s, model=self.model)
        turn_id = turn.turn_id = turn_id or uuid.uuid4().hex[:12]
        button_id, button_ack = confirm_button or (None, False)
        text = redact(message) if message is not None else "yes"
        await self.store.append(conversation_id, "user", [{"type": "text", "text": text}])
        rows = await self.store.load(conversation_id)
        # D84: the gate's answers need no model. A yes places the order here, in code.
        async for ev in self._code_path(conversation_id, rows, message, confirm_button, turn):
            yield ev
        if turn.answered:
            lap("turn", t0, tools=turn.tool_calls, model="code")
            yield "done", self._done_data(turn_id, turn, t0)
            return
        if turn.tool_calls:  # a refused order: the model reads the result and explains
            rows = await self.store.load(conversation_id)
        tools = to_anthropic_tools(await self.mcp.list_tools())
        extra_system = None if may_ask_clarifying_question(rows) else NO_MORE_QUESTIONS
        corrected = False
        note = script_note(message, voice)

        while True:
            if time.monotonic() > turn.deadline:
                yield self._timeout_event(turn)
                return
            final = turn.tool_calls >= self.cfg.max_tool_calls_per_turn
            resp = None
            extra = "\n".join(filter(None, (extra_system, note))) or None
            async for kind, val in self._ask(rows, user, tools, extra, final, turn):
                if kind == "token":
                    turn.said += val
                    yield "token", {"text": val}
                elif kind == "error":
                    yield "error", val
                    return
                else:
                    resp = val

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
                fix = mismatch(turn.said, rows, user.profile)
                if fix:  # D56: the text already streamed, so correct it in the same reply
                    yield "guardrail", {"code": "PRICE_CHECK", "message": "Checked an amount."}
                    yield "token", {"text": fix}
                    blocks = [*blocks, {"type": "text", "text": fix}]
                await self._store_assistant(conversation_id, blocks, turn, asked)
                break

            results = []
            for use in uses:
                turn.tool_calls += 1
                over = turn.tool_calls > self.cfg.max_tool_calls_per_turn
                yield "tool_call", {"call_id": use.id, "name": use.name, "input": use.input}
                started = time.monotonic()
                if started > turn.deadline:  # not started, so nothing is half-done
                    res = _err("TURN_TIMEOUT", "Out of time; this tool was not run.")
                elif over:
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
                lap("tool", started, name=use.name, ok=res.ok)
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

        lap("turn", t0, tools=turn.tool_calls, model=turn.model)
        yield "done", self._done_data(turn_id, turn, t0)

    def _done_data(self, turn_id: str, turn: _Turn, t0: float) -> dict:
        u = turn.usage
        return {
            "turn_id": turn_id,
            "message_id": turn.message_id,
            "usage": {
                "input_tokens": u.input_tokens,
                "output_tokens": u.output_tokens,
                "cache_read_tokens": u.cache_read_tokens,
                "cost_usd": round(u.cost_usd, 6),
            },
            "tool_calls": turn.tool_calls,
            "latency_ms": int((time.monotonic() - t0) * 1000),
        }

    async def _code_path(self, cid: str, rows: list[dict], message, confirm_button, turn: _Turn):
        """What the gate alone can answer. Sets `turn.answered` when no model call is needed."""
        latest = next(
            (
                r["pending_confirmation_id"]
                for r in reversed(rows)
                if r.get("pending_confirmation_id")
            ),
            None,
        )
        if not latest:
            return
        button_id, button_ack = confirm_button or (None, False)
        decision = check_place_order(latest, rows, button_id, button_ack)
        if decision.allowed:
            async for ev in self._place(cid, latest, decision.high_value_ack, message, turn):
                yield ev
            return
        if decision.needs_amount is not None:
            yield "guardrail", {"code": AWAITING, "message": decision.reason}
            reply = amount_reply(decision.needs_amount)
        elif message is not None and is_negative(message) and _first_reply_after(rows, latest):
            reply = declined_reply(message)
        else:
            return
        yield "token", {"text": reply}
        await self._say(cid, reply, turn)

    async def _place(self, cid: str, confirmation_id: str, ack: bool, message, turn: _Turn):
        call_id = f"code_{uuid.uuid4().hex[:8]}"
        args = {"confirmation_id": confirmation_id, "high_value_ack": ack}
        turn.tool_calls += 1
        yield "tool_call", {"call_id": call_id, "name": "place_order", "input": args}
        started = time.monotonic()
        try:
            res = await self.mcp.call_tool("place_order", args)
        except McpUnavailable:  # outcome unknown: never retried automatically (D37)
            turn.unknown = True
            res = _err("ORDER_OUTCOME_UNKNOWN", "The ordering service didn't answer.")
        lap("tool", started, name="place_order", ok=res.ok)
        for ev in result_events("place_order", res):
            yield ev
        yield (
            "tool_result",
            {
                "call_id": call_id,
                "name": "place_order",
                "ok": res.ok,
                "summary": summarize("place_order", res),
                **({} if res.ok else {"error_code": res.payload["error"]["code"]}),
            },
        )
        use = {"type": "tool_use", "id": call_id, "name": "place_order", "input": args}
        await self.store.append(cid, "assistant", [use])
        result = {
            "type": "tool_result",
            "tool_use_id": call_id,
            "content": json.dumps(for_model(res.payload), ensure_ascii=False),
            **({} if res.ok else {"is_error": True}),
        }
        await self.store.append(cid, "user", [result])
        if not res.ok and not turn.unknown:
            return  # the model explains why and offers a fresh preview
        turn.placed = res.ok
        reply = placed_reply(res.payload, message) if res.ok else UNKNOWN_REPLY
        yield "token", {"text": reply}
        await self._say(cid, reply, turn)

    async def _say(self, cid: str, reply: str, turn: _Turn) -> None:
        turn.model = "code"
        await self._store_assistant(cid, [{"type": "text", "text": reply}], turn, False)
        turn.answered = True

    async def _store_assistant(self, cid: str, blocks: list[dict], turn: _Turn, clarifying: bool):
        u = turn.usage
        row = await self.store.append(
            cid,
            "assistant",
            blocks,
            is_clarifying=clarifying,
            pending_confirmation_id=turn.pending_id,
            usage={
                "prompt_version": self.prompt_version,
                "model": turn.model,
                "input_tokens": u.input_tokens,
                "output_tokens": u.output_tokens,
                "cache_read_tokens": u.cache_read_tokens,
                "cache_write_tokens": u.cache_write_tokens,
                "cost_usd": round(u.cost_usd, 6),
                # so far in this turn: the last reply row has them all
                "steps": [*steps(), {"step": "turn", "ms": turn.elapsed_ms()}],
                "turn_id": turn.turn_id,
            },
        )
        turn.pending_id = None  # a preview flags only the row that carried it
        turn.message_id = row["id"] if row else None

    def _timeout_event(self, turn: _Turn) -> tuple[str, dict]:
        msg = "That took too long, so I stopped. Please try again."
        if turn.unknown:
            msg = "I couldn't confirm the order. Check My Orders before trying again."
        elif turn.placed:
            msg = "Your order is placed; I ran out of time writing the reply."
        return "error", {"code": "TURN_TIMEOUT", "message": msg}

    async def _ask(self, rows, user: UserCtx, tools, extra_system, final: bool, turn: _Turn):
        """One model reply (D61): retry the primary model on busy errors, then the fallback.
        Yields ("token", text), then ("final", response) or ("error", event data). Nothing is
        retried once text has reached the user."""
        spare = self.cfg.fallback_model
        attempts = [turn.model] * (1 + self.cfg.primary_retries)
        if spare and spare != turn.model:
            attempts.append(spare)
        n = 0
        while n < len(attempts):
            model = attempts[n]
            estimate = estimate_cost(model)
            if not await self.spend.reserve(user.user_id, user.is_eval, estimate):
                msg = "Genie is resting for today. Please try again tomorrow."
                yield "error", {"code": "SPEND_CAP", "message": msg}
                return
            started, resp, streamed = time.monotonic(), None, False
            try:
                async for kind, val in self._model_call(
                    rows, user, tools, extra_system, final, model, turn.deadline
                ):
                    if kind == "token":
                        streamed = True
                        yield "token", val
                    else:
                        resp = val
            except TurnTimeout:
                await self.spend.settle(user.user_id, user.is_eval, estimate, estimate)
                yield "error", self._timeout_event(turn)[1]
                return
            except Exception as exc:  # typed below; never leak provider text to the user
                await self.spend.settle(user.user_id, user.is_eval, estimate, 0.0)
                code, msg = error_for(exc)
                lap("model_error", started, model=model, code=code)
                last = n == len(attempts) - 1
                if code != "MODEL_BUSY" or streamed or last or time.monotonic() > turn.deadline:
                    yield "error", {"code": code, "message": msg}
                    return
                await asyncio.sleep(self.cfg.retry_backoff_s * 2 ** min(n, 2))
                # A hang costs 15 of the 45 s: don't repeat it, go straight to the fallback.
                n = len(attempts) - 1 if is_timeout(exc) else n + 1
                continue
            cost = turn.usage.add(resp.usage, model)
            await self.spend.settle(user.user_id, user.is_eval, estimate, cost)
            lap("model", started, model=model)
            turn.model = model  # once on the fallback, stay there for this turn
            yield "final", resp
            return

    async def _model_call(
        self, rows, user: UserCtx, tools, extra_system, final: bool, model: str, deadline: float
    ):
        system = [
            {"type": "text", "text": self.prompt_text, "cache_control": {"type": "ephemeral"}},
            {"type": "text", "text": "User profile: " + json.dumps(user.profile, sort_keys=True)},
        ]
        messages = _cache_last(_rows_to_messages(trim(rows, self.cfg.history_turns)))
        if extra_system:
            messages.append({"role": "system", "content": extra_system})
        kwargs: dict[str, Any] = {
            "model": model,
            "timeout": max(min(self.cfg.model_timeout_s, deadline - time.monotonic()), 1.0),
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

        async def in_time(step):
            """The deadline also covers silent thinking, when no text arrives."""
            limit = asyncio.timeout(max(deadline - time.monotonic(), 0))
            try:
                async with limit:
                    return await step
            except TimeoutError:
                if limit.expired():
                    raise TurnTimeout from None
                raise

        async with self.client.messages.stream(**kwargs) as stream:
            texts = stream.text_stream.__aiter__()
            while True:
                try:
                    t = await in_time(texts.__anext__())
                except StopAsyncIteration:
                    break
                yield "token", t
            yield "final", await in_time(stream.get_final_message())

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
                turn.unknown = True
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
