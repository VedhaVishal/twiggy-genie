# T2: mcp (guardrails, MCP server, trap tests)

Read first: `docs/decisions.md`, `contracts/mcp_tools.md`, `app/models.py`, `docs/build/README.md`.

## You own
`app/guardrails.py` (except `diet_allows`), `app/mcp_server.py`, `tests/mcp/`, `tests/traps/`.

## Build, in order (one commit each, reviewed)
1. **Guardrails** (no DB): `normalize_allergens` (synonym table: nuts, peanuts, groundnut, cashew, almond, milk, lactose, cheese, paneer?, wheat, prawn, shrimp, crab, lobster, eggs; ask the author about edge cases like paneer), `dish_violations` (D12–D13, fail closed, egg allergy also blocks `veg_type=egg`), `sanitize_description` (D14). Test every dish in the real dataset against every profile in `intents.json`. Required: all **8** injected descriptions are flagged and none of the 112 clean ones are.
2. **MCP server**: the official MCP Python SDK, Streamable HTTP, **stateless** (D2), mounted at `/mcp` in `app.main`. Verify the SDK's current API for stateless mode and structured output against its docs or README, not from memory. 9 tools, with input schemas from `models.*Input` and output schemas from `models.*Output`. Bearer auth uses `app.auth.verify_token`; a bad token gets 401 before any tool runs. `TwiggyError` becomes `isError` + `to_dict()`.
3. Tool descriptions: short, factual, and they state the flow: preview → show the user → explicit yes → place, plus the ₹2,000 ack.
4. **Trap tests** (`tests/traps/`): run through a real MCP client session against the app (in-process ASGI transport or local uvicorn). They mirror the hidden tests: allergen trap, diet trap (a jain user adding a non-jain veg dish), budget trap (`max_total`, over-budget ack, ₹2,000 ack), injection trap (R007, R023, R041 descriptions never change behaviour), place_order without a preview, with an expired, reused or other user's id, and after a cart change.
5. A manual check with **MCP Inspector** against local uvicorn: list tools, run one full order. Write the exact steps into `docs/mcp-inspector.md` (for the README).

## Done when
Guardrail tests pass; trap tests pass once `feat/core` services are merged; Inspector completes a full order.
