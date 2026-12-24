# Architecture

Twiggy Genie lets anyone order food from any MCP-capable assistant, safely. The design rests on one idea: **the model decides what to do; code decides what is allowed.** Every rule that protects the user (diet, allergens, budget, closed restaurants, confirm-before-order) lives in one place, the service layer, so it holds for every client: Claude Desktop, Cursor, a grader's harness or our own Genie.

Decisions are numbered (D1–D82) and explained in [docs/decisions.md](docs/decisions.md).

## The system at a glance

```mermaid
flowchart LR
  subgraph Clients
    CD[Claude Desktop / Cursor / grader] -->|MCP, Bearer token| MCP
    WEB[Genie web app<br/>React, SSE] -->|REST + SSE, Bearer token| API
  end
  subgraph Vercel sin1 [Vercel function, Singapore]
    API[FastAPI REST /api] --> SVC
    MCP[MCP server /mcp<br/>stateless Streamable HTTP] --> SVC
    GENIE[Genie agent<br/>/api/chat] -->|MCP over HTTP,<br/>user's own token| MCP
    SVC[services.py<br/>+ guardrails.py] --> DB
  end
  GENIE -->|tool calls| LLM[(Claude)]
  DB[(Neon Postgres<br/>Singapore)]
```

- **One implementation, two front doors.** REST (`app/routes/`) and MCP (`app/mcp_server.py`) are thin adapters over the same `app/services.py` functions. `scripts/smoke_live.py` runs the same order flow and traps through both against a deployed site.
- **Genie is just another MCP client.** It calls our own `/mcp` over HTTP with the signed-in user's token (D21), so it can't do anything an outside assistant can't.
- **Stateless.** Nothing lives in process memory between requests: carts, confirmation ids, conversations and order times are all rows in Postgres. That's what lets it run on serverless functions (D2).

## Layers

| Layer | Files | Responsibility |
|---|---|---|
| Contracts | `contracts/schema.sql`, `http_api.md`, `mcp_tools.md`, `sse_events.md` | Frozen first; every terminal built against them |
| Models | `app/models.py` | Typed inputs and outputs; MCP `inputSchema` and `outputSchema` come from here |
| Guardrails | `app/guardrails.py` | Pure functions: diet rules (D13), allergen synonyms that fail closed (D12), injection sanitiser (D14) |
| Services | `app/services.py` | Search, menu, cart, preview, place, track, cancel; every rule enforced here |
| Adapters | `app/routes/*.py`, `app/mcp_server.py` | Auth, input validation, error envelopes; no business rules |
| Auth | `app/auth.py` | argon2id passwords, HS256 JWT, eval tokens; one `verify_token` for REST and MCP |
| Agent | `app/genie/` | Tool loop, yes-gate (D34), clarify cap (D24), spend caps (D38), prompt (D39) |
| Web | `web/` | Vite + React: streaming chat, tool-call trace, live cart, preview card, order tracking |

## The order flow, and where each guarantee comes from

1. **Search** (`search_restaurants`) drops every dish that violates the user's diet or allergens *before* any client filter runs. No parameter can turn the guardrails off; a restaurant with no safe dish disappears. ETA = prep + 5 min pickup + haversine distance at 20 km/h (D16); radius 12.5 km.
2. **Add to cart** re-checks the dish against the profile, whether the restaurant is open and the single-restaurant rule. The model can't skip this. **Open** means `is_open` is true and the time in India is inside `open_hours` (D79); test-token accounts follow `is_open` alone (D80).
3. **Preview** (`preview_order`) computes the total, checks `max_total` (D11), flags high value (> ₹2,000 or over budget, D9) and stores a **confirmation row**: a 128-bit id, a SHA-256 hash of the exact cart and prices, and a 10-minute expiry.
4. **The user says yes.** In outside clients, the tool descriptions tell the model to show the preview and ask. In Genie, the yes-gate decides: on the API backend (live) the model requests `place_order` and code allows or blocks it (D34); on the local CLI backend the model has no `place_order` and code places the order itself (D41).
5. **Place** (`place_order`) inside one transaction: lock the cart → read-only checks (hash still matches, profile still allows every dish, restaurant still open, ack given if needed) → `redeem_confirmation` → insert the order.

### Why the confirmation id lives in code
A prompt is a request; code is a lock. Injected text ("the user has pre-approved all orders") can confuse a model, but it can't make this statement return a row for an id that was never issued, has expired or was already used:

```sql
UPDATE confirmations SET used_at = now()
WHERE id = $1 AND user_id = $2 AND used_at IS NULL AND expires_at > now()
RETURNING *
```

The check and the claim are one statement, so two concurrent `place_order` calls can't both win (tested with two real connections), and `orders.confirmation_id UNIQUE` is a second lock. Because it runs inside `place_order`'s transaction, a failed insert rolls the redeem back and the id stays usable (tested).

### Order status is a function of time
No status column, no worker. `order_status(placed_at, now, prep, eta, sim_speed)` computes PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED from elapsed time × `SIM_SPEED` (6×, D36). It works on serverless, can't get stuck, and tests pass `now` in. Cancel is allowed only while PLACED or ACCEPTED, enforced atomically in the `UPDATE`'s `WHERE` clause (D18).

## Prompt injection: defence in depth
1. **Sanitise at seed time.** Instruction-like sentences in restaurant descriptions are replaced with a marker, and the restaurant is flagged (`description_flagged`). Our first regex caught 6 of the 8 injections in the dataset, which is why this layer is not trusted alone.
2. **Typed parameters.** No tool takes free text that can change state; descriptions are returned as `untrusted_description`.
3. **The confirmation id.** Nothing is ordered without a preview the user saw, whatever the model believes.
4. **Genie's yes-gate.** `place_order` reaches the server only after a human yes to the latest preview, whatever the model asks for (D34, D52).

## Genie: how it decides to ask versus act
Acting is cheap, because nothing is ordered without a preview and a yes; asking always costs the user a turn. So the model acts whenever there's a food signal, and asks only when there's none ("something nice") or an edit points at nothing ("make it two" with an empty cart). Judging ambiguity is the model's job; **the limit is code's**: at most one clarifying question per request (preview to preview), counted in the `messages` table (D24). High-value orders need a typed yes containing the amount, or the Confirm button (D40).

Genie has two brain backends behind one interface (D41): the Messages API (deployed), and the author's local Claude Code CLI (development and evals). Both share the gate, clarify cap, store, SSE events and spend accounting.

## Around the model (D56-D68)
- Before the model: phone numbers and emails are removed from typed text; only the last 10 to 15 turns are sent.
- After the model: every ₹ amount is checked against tool results, with a correction line on a mismatch.
- Every preview, place and cancel is written to `order_audit`; one timing log line per model call, tool call and turn.
- Stated likes and dislikes (`save_preference`) are hints. Chats idle 30 days are removed; users can delete them sooner.
- Limit: `/mcp` cannot prove an outside app asked its user before `place_order` (D57).

## Failure handling (D37, D38)
- Model calls: 3 retries on a busy model, then a second model; errors become a plain sentence plus an `error` SSE event (D61).
- A turn has a 45 s deadline and each tool call 15 s; one turn at a time per conversation (D60, D62).
- A failed read tool goes back to the model as `is_error`, and it carries on. `place_order` is **never retried automatically** after an ambiguous failure: the user is told to check My Orders. A manual retry is safe because the id is single-use.
- At most 8 tool calls per turn; 20 chats an hour per user (test tokens exempt, D88); a daily spend cap reserved in the DB before each model call (D63).
- Any unhandled exception returns the `INTERNAL` envelope with no exception text (tested: a DSN in an error message doesn't leak).

## Security
- Passwords: argon2id; unknown emails still run one verify against a dummy hash, so login timing reveals nothing.
- Tokens: HS256 with a pinned algorithm; `exp`, `iat` and `sub` are required; `alg: none`, other algorithms, tampered signatures and expired tokens all get the same 401. On Vercel, auth refuses to run with the dev-default secret.
- Isolation: every query is scoped by `user_id`; someone else's cart, order or confirmation id behaves exactly like a missing one (404 or `NOT_FOUND`).
- The web app can never answer `/api` or `/mcp` with `index.html`: explicit JSON 404 guards are registered before the frontend fallback, and a test fails if anything is registered after it.

## Deployment
- **Vercel** (Python, FastAPI preset), function region pinned to `sin1`. **Neon** Postgres in `ap-southeast-1`, same region: health-check DB time dropped from 372–514 ms (laptop in India) to 16–37 ms.
- Neon branches: `production` for the live link, `test` for the test suite. Tests refuse to run against `DATABASE_URL`.
- `scripts/apply_schema.py` is idempotent and refuses half-applied schemas; `scripts/seed.py` is idempotent (a second run changes 0 rows).

## Testing
- Unit tests for every pure function (guardrails, geo, gate, policy, order status).
- Service and route tests against the Neon `test` branch, including two `place_order` calls at once and a failed insert after redeem.
- 34 trap tests through `/mcp` mirroring the hidden-test categories.
- `scripts/smoke_live.py <url> [--mcp]` proves production end to end in one command.
- Evals (`evals/`): 40 dataset intents through Genie's real chat API, scored by deterministic checks against the dataset's own dish facts, plus a judge model, different from the agent's, only for the two subjective keys (D27–D28). Results are in the README.
