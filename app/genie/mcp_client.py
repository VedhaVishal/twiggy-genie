"""Genie's MCP client: our own /mcp over HTTP with the user's bearer token (D21). Owner: genie.

`McpTools` is the interface the agent uses, so tests can swap in a fake. `HttpMcp` is the
real one: it opens a Streamable HTTP session per turn (the server is stateless, D2).
"""

import json
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any, Protocol

from mcp import ClientSession
from mcp.client.streamable_http import create_mcp_http_client, streamable_http_client


@dataclass(frozen=True)
class ToolResult:
    ok: bool
    payload: dict[str, Any]  # parsed structuredContent, or the {"error": {...}} body


TOOL_TIMEOUT_S = 15.0  # D62


class McpUnavailable(Exception):
    """The /mcp call failed before we got an answer (network, timeout, 5xx)."""


class McpTools(Protocol):
    async def list_tools(self) -> list[dict[str, Any]]: ...
    async def call_tool(self, name: str, arguments: dict[str, Any]) -> ToolResult: ...


def to_anthropic_tools(mcp_tools: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """MCP tool defs -> Claude tool defs. Sorted by name so the cached prefix is byte-stable.

    Not `strict: true`: strict mode rejects minimum/maximum/exclusiveMinimum with a 400, and our
    schemas use them. The server validates every argument anyway. Objects stay closed.
    """
    out = []
    for t in sorted(mcp_tools, key=lambda t: t["name"]):
        out.append(
            {
                "name": t["name"],
                "description": t.get("description") or "",
                "input_schema": _close_objects(t.get("input_schema") or {"type": "object"}),
            }
        )
    return out


def _close_objects(schema: Any) -> Any:
    if isinstance(schema, dict):
        schema = {k: _close_objects(v) for k, v in schema.items()}
        if schema.get("type") == "object":
            schema["additionalProperties"] = False
        return schema
    if isinstance(schema, list):
        return [_close_objects(v) for v in schema]
    return schema


def parse_call_result(is_error: bool, structured: Any, texts: list[str]) -> ToolResult:
    """Success carries structuredContent; a refusal carries {"error": {...}} as text (contract)."""
    if not is_error and isinstance(structured, dict):
        return ToolResult(True, structured)
    text = "".join(texts)
    try:
        body = json.loads(text)
    except ValueError:
        body = None
    if isinstance(body, dict):
        if is_error and "error" not in body:
            body = {"error": {"code": "INTERNAL", "message": text[:200], "details": {}}}
        return ToolResult(not is_error, body)
    return ToolResult(
        False,
        {"error": {"code": "INTERNAL", "message": text[:200] or "empty result", "details": {}}},
    )


class HttpMcp:
    """A live session over one `async with open_mcp(...)` block."""

    def __init__(self, session: ClientSession):
        self._session = session

    async def list_tools(self) -> list[dict[str, Any]]:
        res = await self._session.list_tools()
        return [
            {"name": t.name, "description": t.description, "input_schema": t.input_schema}
            for t in res.tools
        ]

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> ToolResult:
        try:
            res = await self._session.call_tool(
                name, arguments, read_timeout_seconds=TOOL_TIMEOUT_S
            )
        except Exception as exc:  # transport faults, timeouts: outcome unknown to the caller
            raise McpUnavailable(str(exc)) from exc
        texts = [c.text for c in res.content if getattr(c, "type", "") == "text"]
        return parse_call_result(bool(res.is_error), res.structured_content, texts)


@asynccontextmanager
async def open_mcp(url: str, token: str):
    """Open an authenticated MCP session for one chat turn."""
    http = create_mcp_http_client(headers={"Authorization": f"Bearer {token}"})
    async with http, streamable_http_client(url, http_client=http) as streams:
        async with ClientSession(*streams[:2]) as session:
            await session.initialize()
            yield HttpMcp(session)
