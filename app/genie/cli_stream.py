"""Map `claude -p --output-format stream-json` lines to Genie's SSE events and stored rows.

Pure: no process, no network, so it is tested with canned lines. Shapes (checked against
Claude Code 2.1.354 over our /mcp):
- stream_event: event.type content_block_delta, delta {type: text_delta, text}
- assistant: message.content holds ONE block: thinking | text | tool_use {id, name, input}
- user: message.content holds tool_result blocks {tool_use_id, content: <json string>}
- result: subtype, is_error, total_cost_usd, usage {...}, result (the final text)
MCP tools arrive as `mcp__twiggy__<tool>`; rows are stored under the plain tool name, in the
same shape the API backend stores, so the gate and the clarify cap read either.
"""

import json
from dataclasses import dataclass, field
from typing import Any

from app.genie.agent import result_events, summarize
from app.genie.mcp_client import ToolResult, parse_call_result

PREFIX = "mcp__twiggy__"


@dataclass
class Emit:
    event: str
    data: dict


@dataclass
class Rows:
    """Rows to append to `messages`, in order."""

    rows: list[dict]


def plain(name: str) -> str:
    return name[len(PREFIX) :] if name.startswith(PREFIX) else name


def _result_payload(block: dict) -> ToolResult:
    content = block.get("content")
    if isinstance(content, list):  # [{"type": "text", "text": ...}]
        content = "".join(c.get("text", "") for c in content if isinstance(c, dict))
    is_error = bool(block.get("is_error"))
    return parse_call_result(is_error, None, [content if isinstance(content, str) else ""])


@dataclass
class StreamMapper:
    tool_calls: int = 0
    result: dict | None = None
    rate_limited: bool = False
    _delta_seen: bool = False
    _group: list[dict] = field(default_factory=list)  # assistant blocks awaiting their results
    _awaiting: dict[str, str] = field(default_factory=dict)  # tool_use_id -> plain name
    _results: list[dict] = field(default_factory=list)
    _pending_id: str | None = None

    def feed(self, obj: dict) -> list[Emit | Rows]:
        kind = obj.get("type")
        if kind == "stream_event":
            return self._stream_event(obj.get("event") or {})
        if kind == "assistant":
            return self._assistant(obj["message"].get("content") or [])
        if kind == "user":
            return self._user(obj["message"].get("content") or [])
        if kind == "result":
            self.result = obj
        elif kind == "rate_limit_event":
            info = obj.get("rate_limit_info") or {}
            self.rate_limited = info.get("status") not in (None, "allowed", "allowed_warning")
        return []

    def _stream_event(self, e: dict) -> list[Emit | Rows]:
        if e.get("type") == "message_start":
            self._delta_seen = False
        elif e.get("type") == "content_block_delta":
            d = e.get("delta") or {}
            if d.get("type") == "text_delta" and d.get("text"):
                self._delta_seen = True
                return [Emit("token", {"text": d["text"]})]
        return []

    def _assistant(self, blocks: list[dict]) -> list[Emit | Rows]:
        out: list[Emit | Rows] = []
        for b in blocks:
            t = b.get("type")
            if t == "text" and b.get("text"):
                if not self._delta_seen:  # no partial deltas arrived: send it whole
                    out.append(Emit("token", {"text": b["text"]}))
                self._group.append({"type": "text", "text": b["text"]})
            elif t == "tool_use":
                name = plain(b["name"])
                self.tool_calls += 1
                self._awaiting[b["id"]] = name
                self._group.append(
                    {"type": "tool_use", "id": b["id"], "name": name, "input": b.get("input", {})}
                )
                out.append(
                    Emit(
                        "tool_call", {"call_id": b["id"], "name": name, "input": b.get("input", {})}
                    )
                )
            # thinking blocks are neither shown nor stored: they can't be replayed to another model
        return out

    def _user(self, blocks: list[dict]) -> list[Emit | Rows]:
        out: list[Emit | Rows] = []
        for b in blocks:
            if b.get("type") != "tool_result" or b.get("tool_use_id") not in self._awaiting:
                continue
            name = self._awaiting.pop(b["tool_use_id"])
            res = _result_payload(b)
            ev = {
                "call_id": b["tool_use_id"],
                "name": name,
                "ok": res.ok,
                "summary": summarize(name, res),
            }
            if not res.ok:
                ev["error_code"] = res.payload.get("error", {}).get("code", "ERROR")
            out.append(Emit("tool_result", ev))
            for event, data in result_events(name, res):
                out.append(Emit(event, data))
            if res.ok and name == "preview_order":
                self._pending_id = res.payload.get("confirmation_id")
            self._results.append(
                {
                    "type": "tool_result",
                    "tool_use_id": b["tool_use_id"],
                    "content": json.dumps(res.payload, ensure_ascii=False),
                    **({} if res.ok else {"is_error": True}),
                }
            )
        if self._results and not self._awaiting:
            out.append(self._flush_group())
        return out

    def _flush_group(self) -> Rows:
        rows = [
            {
                "role": "assistant",
                "content": self._group,
                "pending_confirmation_id": self._pending_id,
            },
            {"role": "user", "content": self._results},
        ]
        self._group, self._results, self._pending_id = [], [], None
        return Rows(rows)

    def unanswered(self, reason: str) -> list[Emit | Rows]:
        """The process stopped (cap, timeout) with tool calls unanswered: close each with an
        error result, so the stored history stays valid for the next turn."""
        out: list[Emit | Rows] = []
        for tid, name in list(self._awaiting.items()):
            err = ToolResult(
                False, {"error": {"code": "TOOL_CALL_LIMIT", "message": reason, "details": {}}}
            )
            out.append(
                Emit(
                    "tool_result",
                    {
                        "call_id": tid,
                        "name": name,
                        "ok": False,
                        "summary": reason,
                        "error_code": "TOOL_CALL_LIMIT",
                    },
                )
            )
            self._results.append(
                {
                    "type": "tool_result",
                    "tool_use_id": tid,
                    "content": json.dumps(err.payload, ensure_ascii=False),
                    "is_error": True,
                }
            )
        self._awaiting.clear()
        if self._results:
            out.append(self._flush_group())
        return out

    def final_text_blocks(self) -> list[dict]:
        """Text the model said after its last tool result (the closing answer)."""
        blocks, self._group = self._group, []
        return blocks


def usage_of(result: dict | None) -> dict[str, Any]:
    """Usage in the `done` event's shape, from the CLI's result line."""
    u = (result or {}).get("usage") or {}
    return {
        "input_tokens": u.get("input_tokens", 0) + u.get("cache_creation_input_tokens", 0),
        "output_tokens": u.get("output_tokens", 0),
        "cache_read_tokens": u.get("cache_read_input_tokens", 0),
        "cost_usd": round(float((result or {}).get("total_cost_usd") or 0.0), 6),
    }
