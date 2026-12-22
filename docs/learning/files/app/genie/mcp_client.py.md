# app/genie/mcp_client.py
Owner: genie · Status: built; only the pure helpers are tested (the HTTP session needs the live `/mcp`) · Decisions: D21, D2

## What it does
Genie's connection to our own `/mcp` as a real MCP client with the user's bearer token, so Genie hits exactly what the hidden graders hit. It also turns MCP tool definitions into Claude tool definitions and parses tool results.

## Where it sits
Called by: `agent.py` (through the `McpTools` interface). Calls: the official `mcp` client over Streamable HTTP.

## Key lines
- `open_mcp(url, token)`: one session per chat turn, because the server is stateless (D2). The token goes in an `Authorization` header on the HTTP client.
- `to_anthropic_tools`: sorted by name (stable cache prefix), `strict: True`, and `additionalProperties: false` added to every object schema, which strict mode needs. Not yet checked against the live API.
- `parse_call_result`: success = `structuredContent`; a refusal = `{"error": {...}}` JSON in the text content (contract). Anything unparseable becomes an `INTERNAL` error instead of crashing the loop.
- `call_tool` wraps transport faults as `McpUnavailable`: the agent treats that as "outcome unknown".

## If you changed it
`tests/genie/test_agent.py::test_parse_call_result_*` and `test_to_anthropic_tools_*`. The session itself is exercised only after `/mcp` is merged (day 2).

## Examiner questions
- **Q:** Why call our own `/mcp` instead of the service functions directly? **A:** The evals then measure the same server the graders test, and Genie can't cheat past the guardrails.
- **Q:** Why a new session per turn? **A:** Stateless server on serverless; nothing to keep alive.
