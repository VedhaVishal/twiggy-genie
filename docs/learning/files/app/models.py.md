# app/models.py
Owner: mcp (frozen on main) · Status: built · Decisions: D2, D11, D32

## What it does
Defines every shape that crosses a boundary: what each MCP tool accepts (`*Input`), what it returns (`*Output`), and the shared pieces (`Cart`, `DishSummary`, `UserCtx`). It is the executable version of `contracts/mcp_tools.md`.

## Where it sits
Used by: `services.py` (returns these), `mcp_server.py` (turns them into `inputSchema` and `outputSchema`), REST routes, Genie, the evals. It calls nothing; it's pure data.

## Key lines
- `class UserCtx`: the token owner, loaded once per request and passed to every service. **Why:** a service can never "forget" whose cart it is, because there is no way to call one without a user. This is the per-user isolation design.
- `quantity: int = Field(1, ge=1, le=50)`: validation happens **before** any code runs. A model asking for quantity 0 or 9,999 is rejected by the schema, not by an `if`.
- `max_total: int | None = Field(None, gt=0, description=...)` on `PreviewInput`: the user's spoken limit ("under ₹300") becomes a typed, server-checked parameter (D11).
- `reasons: list[Literal["ABOVE_2000", "OVER_BUDGET"]]`: a closed set, so a client can branch on it reliably instead of parsing text.
- `CANONICAL_ALLERGENS`: the dataset's 7 allergens; anything else is "unverifiable" (D12).

## If you changed it
Every terminal depends on it, so a change here would break the contract graders and Genie rely on. That's why it's frozen and changes go to `main` only. `tests/test_smoke.py` pins the allergen list.

## Examiner questions
- **Q:** Why Pydantic models instead of hand-written JSON Schema? **A:** One source of truth: the same class validates input at runtime **and** generates the schema the MCP client sees, so the two can't drift apart.
- **Q:** Why does every service take `UserCtx`? **A:** Isolation by construction: no service function exists that could read another user's cart.
- **Q:** What does `strict` tool use buy you on top of this? **A:** The model's arguments are guaranteed to match the schema; Pydantic then re-checks on the server, because a non-Genie MCP client might not be strict.
