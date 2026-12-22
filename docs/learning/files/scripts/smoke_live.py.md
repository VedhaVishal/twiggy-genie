# scripts/smoke_live.py
Owner: core · Status: run on production 2026-12-22 (12/12 ✓) · Decisions: D6–D9, D12, D13, D18, D33

## What it does
Replays the first end-to-end proof against any deployed URL: health → eval token → search with the headline constraints → add D0001 ×2 → preview (`max_total` 800) → place → reuse the id (409 `CONFIRMATION_USED`) → track → cancel → cancel again (409 `CANCEL_NOT_ALLOWED`), plus an allergen trap ("peanuts" vs a peanut dish → 409 `ALLERGEN_VIOLATION`) and a diet trap (veg vs a non-veg dish → 409 `DIET_VIOLATION`). Prints one ✓/✗ line per step with its latency, and exits 1 if anything failed.

Run: `uv run python -m scripts.smoke_live https://twiggy-genie-red.vercel.app` (REST), or add `--mcp` to send the same flow through `/mcp`. Use it after every merge to main and for the uptime checks until 31 Jan 2027.

## Where it sits
Called by: the author or coordinator by hand · Calls: the public REST API over HTTPS with `httpx` (already a dependency) · Data it touches: creates 3 `is_eval` users and 1 cancelled order per run on whatever database the target uses, the same kind of rows the graders create.

## Key lines
- The flow is written **once**, in terms of the MCP tool names (`search_restaurants`, `place_order`, ...). `Rest` maps each tool to its route from `http_api.md`; `Mcp` sends a JSON-RPC `tools/call` to `/mcp` (stateless Streamable HTTP with JSON responses, so plain `httpx` works). Both raise the same `Refused(code)` for a contract refusal, which is how "one implementation, two front doors" gets proven on the live deployment.
- In MCP mode a refusal must be `isError: true`, with the error envelope as its text and **no** `structuredContent` (`mcp_tools.md`); the script fails the step otherwise.
- Every id (token, confirmation, order, trap dishes) is read from the API's JSON. The first manual run built a request from shell output and sent `D0002\r` (a Windows line ending), which failed as a JSON decode error. Taking ids from JSON removes that class of bug.
- The search step doesn't just check for a 200: it checks every returned dish against the constraints (veg, no peanut, ≤ ₹400, spice ≥ 3, ETA ≤ 40, ≤ 8 km), so a guardrail regression fails the smoke test.
- Trap dishes are found through `GET /restaurants/R001/menu?include_unsafe=true`, not hard-coded, so a data change can't make a trap silently test nothing. The allergen trap uses a non-veg user, so the refusal can only come from the allergen rule.
- Dependent steps run only if their prerequisite passed, so one failure gives one clear ✗, not a cascade; the traps always run.
- `sys.stdout.reconfigure(encoding="utf-8")`: ✓, ✗ and ₹ print on a Windows console (cp1252 by default).

## First production run (2026-12-22, main at 04cf435)
12/12 ✓, exit 0. Health `db_ms` 64 (cold start); most steps 140–400 ms from India, through the `bom1` edge to the `sin1` function. Against a dead URL: ✗ on every step that ran, exit 1 (checked).

## Both front doors on production (2026-12-22, main at 9efc174 with feat/mcp)
REST 12/12 and MCP 12/12, exit 0 for both. Same refusals on both doors: CONFIRMATION_USED, CANCEL_NOT_ALLOWED, ALLERGEN_VIOLATION (D0010), DIET_VIOLATION (D0002). Warm steps about 140–210 ms from India, and health `db_ms` about 20.

## If you changed it
Drop the per-dish checks in the search step and a guardrail regression would pass the smoke test. Hard-code trap dish ids and a data change could make the traps test nothing.

## Examiner questions
- **Q:** How do you know production works, not just your tests? **A:** This script runs the real flow over HTTPS against the deployed URL, including the reuse-id and cancel refusals and two traps, and exits non-zero on any failure. It passed 12/12 on production on 22 Dec.
- **Q:** How do you know MCP and REST enforce the same rules? **A:** The same scripted flow and traps run through both doors against production and get the same refusal codes; both are thin adapters over `app/services.py`.
- **Q:** Doesn't it pollute production? **A:** It creates eval users and a cancelled order, the same rows graders create. They're marked `is_eval`, so they can be filtered out.
