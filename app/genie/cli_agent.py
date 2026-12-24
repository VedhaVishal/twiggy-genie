"""Genie's second brain: the author's local Claude Code (`claude -p`) over our /mcp (D41).

Same `run_turn` interface as `Agent`, same store, spend, SSE events, gate and clarify cap.
What differs: Claude Code runs the tool loop itself, with `place_order` taken away from it.
When the yes-gate passes, THIS code calls place_order on /mcp. So "waits for yes" is
structural: the model has no way to order, whatever a restaurant description says.

Local only. It uses the author's own Claude Code login, so it is for development, demos and
evals on their machine (D41). The public deployment needs the `api` backend.
"""

import contextlib
import json
import os
import shutil
import tempfile
import time
import uuid
from collections.abc import AsyncIterator

from app.genie.agent import (
    NO_MORE_QUESTIONS,
    REPREVIEW,
    Spend,
    Store,
    UserCtx,
    _first_reply_after,
    amount_reply,
    declined_reply,
    result_events,
    summarize,
)
from app.genie.check import mismatch
from app.genie.cli_runner import CliTimeout, CliUnavailable, start, stream_lines
from app.genie.cli_stream import Emit, Rows, StreamMapper, usage_of
from app.genie.gate import AWAITING, check_place_order, is_negative
from app.genie.mcp_client import McpTools, McpUnavailable, ToolResult
from app.genie.policy import may_ask_clarifying_question, script_note
from app.genie.redact import redact
from app.genie.settings import GenieSettings

CLI_PROMPT_REV = "cli2"
UNAVAILABLE = "Genie's local brain isn't available."
HISTORY_CHARS = 12_000  # newest history kept in the prompt
RESULT_CHARS = 700  # per old tool result
LIST_CHARS = 3_000  # per old search or menu result, after compacting

# Tools the CLI brain may use: everything on /mcp except place_order.
ALLOW = "mcp__twiggy__*"
DENY = "mcp__twiggy__place_order"

CLI_NOTE = (
    "You cannot place orders yourself: there is no place_order tool. After preview_order, show "
    "the preview and tell the user to reply 'yes' to order ('haan' only in Hinglish). The app "
    "places the order itself once they say yes. For a preview that needs the amount "
    "confirmed, tell them to reply 'yes' with the total, for example 'yes ₹2450'."
)
AUTH_HINTS = ("log in", "login", "logged in", "authenticate", "api key", "credit", "usage limit")


def _dish(d: dict) -> str:
    extra = f" spice {d['spice_level']}" if d.get("spice_level") else ""
    if d.get("allergens"):
        extra += f" [{','.join(d['allergens'])}]"
    return f"{d.get('id')} {d.get('name')} ₹{d.get('price')}{extra}"


def compact_result(content: str) -> str:
    """A search or menu result as one short line per restaurant, so a later "another one" can be
    answered from history. Cutting the JSON instead kept 700 of ~8,600 characters and made the
    model search again. Anything else is cut as before."""
    try:
        data = json.loads(content)
        if "restaurants" in data:
            lines = [
                f"{r['id']} {r['name']} ({r.get('rating')}★, {r.get('eta_minutes')} min"
                f"{'' if r.get('is_open', True) else ', closed'}): "
                + "; ".join(_dish(d) for d in r.get("matching_dishes", []))
                for r in data["restaurants"]
            ]
        elif "dishes" in data:
            lines = [_dish(d) for d in data["dishes"]]
        else:
            raise KeyError
        return "\n".join(lines)[:LIST_CHARS]
    except (ValueError, KeyError, TypeError, AttributeError):
        return content[:RESULT_CHARS] + ("…" if len(content) > RESULT_CHARS else "")


def render_history(rows: list[dict]) -> str:
    """The conversation as text for the prompt (the CLI is stateless per turn)."""
    lines: list[str] = []
    for r in sorted(rows, key=lambda r: r["id"]):
        content = r["content"] if isinstance(r["content"], list) else []
        for b in content:
            t = b.get("type")
            if t == "text" and b.get("text"):
                who = "User" if r["role"] == "user" else "Genie"
                lines.append(f"{who}: {b['text']}")
            elif t == "tool_use":
                lines.append(f"Genie called {b['name']}({_j(b.get('input', {}))})")
            elif t == "tool_result":
                c = b.get("content")
                c = c if isinstance(c, str) else json.dumps(c, ensure_ascii=False)
                lines.append(f"Tool result: {compact_result(c)}")
    text = "\n".join(lines)
    return text[-HISTORY_CHARS:]


def build_prompt(history: str, message: str) -> str:
    return (
        "Earlier in this conversation. Search and menu results are kept as short lists: when "
        "the user wants another option from the same search, pick it from the list, without "
        "searching again, and replace the item in the cart with it (add beside it only if they "
        "ask for more). Search again only if what they want changed, or the list lacks it."
        "\n<conversation>\n"
        f"{history}\n</conversation>\n\nThe user's new message:\n{message}"
        if history
        else message
    )


def build_argv(
    prefix: list[str], model: str, effort: str, system: str, append: str, mcp_cfg: str
) -> list[str]:
    """Every flag was checked against `claude --help` on 2.1.354 (see cli_agent.py.md).

    --setting-sources "" keeps the user's CLAUDE.md, hooks and settings out of the brain;
    --tools "" removes every built-in tool; --strict-mcp-config makes /mcp the only MCP server.
    (--safe-mode would also drop our MCP server, so it is not used.)
    """
    return [
        *prefix,
        "-p",
        "--output-format", "stream-json", "--verbose", "--include-partial-messages",
        "--model", model,
        "--effort", effort,
        "--system-prompt", system,
        "--append-system-prompt", append,
        "--setting-sources", "",
        "--disable-slash-commands",
        "--tools", "",
        "--strict-mcp-config", "--mcp-config", mcp_cfg,
        "--allowedTools", ALLOW,
        "--disallowedTools", DENY,
        "--permission-prompts", "none",
        "--no-session-persistence",
    ]  # fmt: skip


def write_mcp_config(url: str, token: str) -> str:
    """A temp file with the one MCP server and the user's bearer token. mkstemp creates it
    readable by this user only (on Windows it sits in the user's private temp folder).
    The caller deletes it in a finally block."""
    fd, path = tempfile.mkstemp(prefix="genie_mcp_", suffix=".json")
    cfg = {
        "mcpServers": {
            "twiggy": {"type": "http", "url": url, "headers": {"Authorization": f"Bearer {token}"}}
        }
    }
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(cfg, f)
    return path


def _j(value) -> str:
    return json.dumps(value, ensure_ascii=False)


def _cleanup(cfg_path: str, workdir: str) -> None:
    with contextlib.suppress(OSError):
        os.remove(cfg_path)
    shutil.rmtree(workdir, ignore_errors=True)


def clean_env() -> dict[str, str]:
    """Drop API credentials so Claude Code uses the author's login, not a key (D41)."""
    env = os.environ.copy()
    for k in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
        env.pop(k, None)
    return env


class CliAgent:
    def __init__(
        self,
        mcp: McpTools,  # for the code-placed order
        store: Store,
        spend: Spend,
        cfg: GenieSettings,
        mcp_url: str,
        token: str,
        prompt: tuple[str, str],
        argv_prefix: list[str] | None = None,
    ):
        self.mcp, self.store, self.spend, self.cfg = mcp, store, spend, cfg
        self.mcp_url, self.token = mcp_url, token
        self.prompt_version, self.prompt_text = prompt
        self.prefix = argv_prefix or [shutil.which(cfg.claude_bin) or cfg.claude_bin]

    async def run_turn(
        self,
        conversation_id: str,
        user: UserCtx,
        message: str | None = None,
        *,
        confirm_button: tuple[str, bool] | None = None,
        turn_id: str | None = None,
        voice: bool = False,  # the message came from the microphone (D75)
    ) -> AsyncIterator[tuple[str, dict]]:
        t0 = time.monotonic()
        turn_id = turn_id or uuid.uuid4().hex[:12]
        button_id, button_ack = confirm_button or (None, False)
        text = redact(message) if message is not None else "yes"
        await self.store.append(conversation_id, "user", [{"type": "text", "text": text}])
        rows = await self.store.load(conversation_id)

        # 1) The code path: a yes that passes the gate places the order. No model involved.
        latest = next(
            (
                r["pending_confirmation_id"]
                for r in reversed(rows)
                if r.get("pending_confirmation_id")
            ),
            None,
        )
        if latest:
            decision = check_place_order(latest, rows, button_id, button_ack)
            if decision.allowed:
                async for ev in self._place(
                    conversation_id, latest, decision.high_value_ack, t0, turn_id
                ):
                    yield ev
                return
            if decision.needs_amount is not None:
                yield "guardrail", {"code": AWAITING, "message": decision.reason}
                reply = amount_reply(decision.needs_amount)
                yield "token", {"text": reply}
                await self._store_text(conversation_id, reply, 0.0)
                yield "done", self._done(turn_id, 0, 0.0, t0, {})
                return

            if message is not None and is_negative(message) and _first_reply_after(rows, latest):
                # A bare "nahi / ruko / no" to a fresh preview: nothing to order, nothing to ask
                # the model. Answer in the user's language (D34: only a yes places an order).
                reply = declined_reply(message)
                yield "token", {"text": reply}
                await self._store_text(conversation_id, reply, 0.0)
                yield "done", self._done(turn_id, 0, 0.0, t0, {})
                return

        # 2) The model path.
        if latest and decision.stale:
            text = f"{text}\n\n(System note: {REPREVIEW})"
        if note := script_note(message, voice):
            text = f"{text}\n\n(System note: {note})"
        async for ev in self._think(conversation_id, user, rows, text, t0, turn_id):
            yield ev

    # --- code-placed order ----------------------------------------------------------------

    async def _place(self, cid: str, confirmation_id: str, ack: bool, t0: float, turn_id: str):
        call_id = f"code_{uuid.uuid4().hex[:8]}"
        args = {"confirmation_id": confirmation_id, "high_value_ack": ack}
        yield "tool_call", {"call_id": call_id, "name": "place_order", "input": args}
        try:
            res = await self.mcp.call_tool("place_order", args)
        except McpUnavailable:  # outcome unknown: never retried automatically (D37)
            res = ToolResult(
                False,
                {
                    "error": {
                        "code": "ORDER_OUTCOME_UNKNOWN",
                        "message": "The ordering service didn't answer; the order may not exist.",
                        "details": {},
                    }
                },
            )
        ev = {
            "call_id": call_id,
            "name": "place_order",
            "ok": res.ok,
            "summary": summarize("place_order", res),
        }
        if not res.ok:
            ev["error_code"] = res.payload["error"]["code"]
        yield "tool_result", ev
        for event, data in result_events("place_order", res):
            yield event, data

        if res.ok:
            p = res.payload
            reply = (
                f"Done! Order {p.get('order_id')} is placed: ₹{p.get('total')}, "
                f"arriving in about {p.get('eta_minutes')} minutes."
            )
        elif res.payload["error"]["code"] == "ORDER_OUTCOME_UNKNOWN":
            reply = "I couldn't confirm the order. Please check My Orders before trying again."
        else:
            reply = (
                f"I couldn't place that order: {res.payload['error']['message']} "
                "Ask me to preview it again and I'll start over."
            )
        yield "token", {"text": reply}
        await self.store.append(
            cid,
            "assistant",
            [{"type": "tool_use", "id": call_id, "name": "place_order", "input": args}],
        )
        await self.store.append(
            cid,
            "user",
            [
                {
                    "type": "tool_result",
                    "tool_use_id": call_id,
                    "content": json.dumps(res.payload, ensure_ascii=False),
                    **({} if res.ok else {"is_error": True}),
                }
            ],
        )
        await self._store_text(cid, reply, 0.0)
        yield "done", self._done(turn_id, 1, 0.0, t0, {})

    # --- the model path ---------------------------------------------------------------------

    async def _think(
        self, cid: str, user: UserCtx, rows: list[dict], text: str, t0: float, turn_id: str
    ):
        if not await self.spend.allowed(user.user_id, user.is_eval):
            yield (
                "error",
                {
                    "code": "SPEND_CAP",
                    "message": "Genie is resting for today. Please try again tomorrow.",
                },
            )
            return
        profile = json.dumps(user.profile, sort_keys=True, ensure_ascii=False)
        append = f"{CLI_NOTE}\nUser profile: {profile}"
        if not may_ask_clarifying_question(rows):
            append += f"\n{NO_MORE_QUESTIONS}"
        history = render_history([r for r in rows if r is not rows[-1]])
        prompt = build_prompt(history, text)

        cfg_path = write_mcp_config(self.mcp_url, self.token)
        workdir = tempfile.mkdtemp(
            prefix="genie_cwd_"
        )  # an empty folder: no project files in reach
        mapper = StreamMapper()
        cap = self.cfg.max_tool_calls_per_turn
        capped = False
        try:
            argv = build_argv(
                self.prefix, self.cfg.cli_model, self.cfg.effort, self.prompt_text, append, cfg_path
            )
            proc = start(argv, workdir, clean_env(), prompt)
            try:
                async for line in stream_lines(
                    proc, self.cfg.model_timeout_s, lambda: mapper.tool_calls > cap
                ):
                    try:
                        obj = json.loads(line)
                    except ValueError:
                        continue
                    for item in mapper.feed(obj):
                        if isinstance(item, Emit):
                            yield item.event, item.data
                        elif isinstance(item, Rows):
                            await self._append_rows(cid, item.rows)
            except CliTimeout:
                yield (
                    "error",
                    {
                        "code": "MODEL_BUSY",
                        "message": "Genie's local brain stopped responding. Try again.",
                    },
                )
                await self._close_unanswered(cid, mapper, "The model stopped responding.")
                return
            capped = mapper.tool_calls > cap
        except CliUnavailable:
            yield "error", {"code": "BRAIN_UNAVAILABLE", "message": UNAVAILABLE}
            return
        finally:
            _cleanup(cfg_path, workdir)

        if capped:
            for item in mapper.unanswered(f"Stopped at the {cap}-step limit."):
                if isinstance(item, Emit):
                    yield item.event, item.data
                elif isinstance(item, Rows):
                    await self._append_rows(cid, item.rows)
            mapper.final_text_blocks()
            msg = f"I stopped after {cap} steps. Tell me to continue if you'd like."
            yield "token", {"text": msg}
            await self._store_text(cid, msg, 0.0)
            yield "done", self._done(turn_id, mapper.tool_calls, 0.0, t0, {})
            return

        result = mapper.result
        if result is None or result.get("is_error"):
            why = (result or {}).get("result", "") or "".join(proc.stderr)
            auth = any(h in str(why).lower() for h in AUTH_HINTS)
            busy = mapper.rate_limited
            code = (
                "BRAIN_UNAVAILABLE"
                if (auth or result is None)
                else ("MODEL_BUSY" if busy else "MODEL_ERROR")
            )
            msg = (
                UNAVAILABLE
                if code == "BRAIN_UNAVAILABLE"
                else "Genie hit a problem and couldn't answer. Please try again."
            )
            yield "error", {"code": code, "message": msg}
            await self._close_unanswered(cid, mapper, "The model stopped.")
            return

        usage = usage_of(result)
        await self.spend.record(user.user_id, user.is_eval, usage["cost_usd"])
        blocks = mapper.final_text_blocks()
        if not blocks and result.get("result"):
            blocks = [{"type": "text", "text": result["result"]}]
        said = "".join(b["text"] for b in blocks if b["type"] == "text")
        asked = said.rstrip().endswith("?") and mapper.tool_calls == 0
        fix = mismatch(said, await self.store.load(cid), user.profile)
        if fix:  # D56
            yield "guardrail", {"code": "PRICE_CHECK", "message": "Checked an amount."}
            yield "token", {"text": fix}
            blocks = [*blocks, {"type": "text", "text": fix}]
        row = await self.store.append(
            cid,
            "assistant",
            blocks or [{"type": "text", "text": ""}],
            is_clarifying=asked,
            usage=self._row_usage(
                {
                    **usage,
                    "turn_id": turn_id,
                    "steps": [{"step": "turn", "ms": int((time.monotonic() - t0) * 1000)}],
                }
            ),
        )
        done = self._done(turn_id, mapper.tool_calls, usage["cost_usd"], t0, usage)
        yield "done", {**done, "message_id": row["id"] if row else None}

    # --- helpers ---------------------------------------------------------------------------------

    async def _append_rows(self, cid: str, rows: list[dict]) -> None:
        for r in rows:
            await self.store.append(
                cid,
                r["role"],
                r["content"],
                pending_confirmation_id=r.get("pending_confirmation_id"),
            )

    async def _close_unanswered(self, cid: str, mapper: StreamMapper, reason: str) -> None:
        for item in mapper.unanswered(reason):
            if isinstance(item, Rows):
                await self._append_rows(cid, item.rows)

    async def _store_text(self, cid: str, text: str, cost: float) -> None:
        await self.store.append(
            cid,
            "assistant",
            [{"type": "text", "text": text}],
            usage=self._row_usage({"cost_usd": cost}),
        )

    def _row_usage(self, usage: dict) -> dict:
        return {
            "prompt_version": f"{self.prompt_version}+{CLI_PROMPT_REV}",
            "backend": "cli",
            "model": self.cfg.cli_model,
            **usage,
        }

    @staticmethod
    def _done(turn_id: str, tool_calls: int, cost: float, t0: float, usage: dict) -> dict:
        return {
            "turn_id": turn_id,
            "usage": {
                "input_tokens": usage.get("input_tokens", 0),
                "output_tokens": usage.get("output_tokens", 0),
                "cache_read_tokens": usage.get("cache_read_tokens", 0),
                "cost_usd": cost,
            },
            "tool_calls": tool_calls,
            "latency_ms": int((time.monotonic() - t0) * 1000),
        }
