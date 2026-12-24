# Architecture

Twiggy Genie lets anyone order food from any MCP-capable assistant, safely. The design rests on one idea: **the model decides what to do; code decides what is allowed.** Every rule that protects the user (diet, allergens, budget, closed restaurants, confirm-before-order) lives in one place, the service layer, so it holds for every client: Claude, ChatGPT, Cursor, a grader's harness or our own Genie.

Decisions are numbered (D1–D95) and explained in [docs/decisions.md](docs/decisions.md).

## The system at a glance

```mermaid
flowchart LR
  subgraph Clients
    CD[Claude / ChatGPT / Cursor / grader] -->|MCP, Bearer token| MCP
    CD -.->|OAuth sign-in| API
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
| Contracts | `contracts/schema.sql`, `migrations/`, `http_api.md`, `mcp_tools.md`, `sse_events.md` | Frozen first; every terminal built against them |
| Models | `app/models.py` | Typed inputs and outputs; MCP `inputSchema` and `outputSchema` come from here |
| Guardrails | `app/guardrails.py` | Pure functions: diet rules (D13), allergen synonyms that fail closed (D12), injection sanitiser (D14) |
| Services | `app/services.py` | Search, menu, cart, preview, place, track, cancel; every rule enforced here |
| Adapters | `app/routes/*.py`, `app/mcp_server.py` | Auth, input validation, error envelopes; no business rules |
| Auth | `app/auth.py`, `app/oauth.py`, `app/google_login.py` | argon2id passwords, Google sign-in, OAuth for connectors, HS256 JWT, eval tokens; one `verify_token` for REST and MCP |
| Extras | `app/groups.py`, `app/suggest.py`, `app/usual.py`, `app/preferences.py`, `app/genie/rewrite.py` | Group orders, time and weather suggestions, "the usual", likes and dislikes, voice transcript tidy-up |
| Agent | `app/genie/` | Tool loop, yes-gate (D34), clarify cap (D24), spend caps (D38), prompt (D39) |
| Web | `web/` | Vite + React: streaming chat, tool-call trace, live cart, preview card, order tracking |

## Signing in

| Caller | How it gets a token | Where the token works |
|---|---|---|
| Web app | email and password, or Google | REST and `/mcp` |
| Grader or script | `POST /api/eval/token` | REST and `/mcp` |
| Claude or ChatGPT connector | OAuth: register, sign in on Twiggy, press Allow | `/mcp` only |

- **Connectors (D85).** The assistant is given only the `/mcp` address. It registers itself, sends the user to Twiggy's consent page, which names the account being connected, and receives a one-hour token whose audience is `/mcp`; REST refuses it. PKCE is required, return addresses are allow-listed, codes work once, refresh tokens are replaced on every use, and only hashes are stored.
- **Google (D90).** The browser gets an ID token and the server checks its signature, audience, issuer, expiry and verified email. A new user fills in diet and allergies before the account exists. An email that already has a password account is not linked, because signup never proved who owns it.

## The order flow, and where each guarantee comes from

1. **Search** (`search_restaurants`) drops every dish that violates the user's diet or allergens *before* any client filter runs. No parameter can turn the guardrails off; a restaurant with no safe dish disappears. ETA = prep + 5 min pickup + haversine distance at 20 km/h (D16); radius 12.5 km. Outside assistants send whole phrases, so words that describe the request are not matched against names: "veg" and "spicy" become filters, "food" and "meal" are dropped, and "high protein" picks dishes by name and says so, since the data has no protein figures (D92, D93). An empty result says why.
2. **Add to cart** re-checks the dish against the profile, whether the restaurant is open and the single-restaurant rule. The model can't skip this. **Open** means `is_open` is true and the time in India is inside `open_hours` (D79); test-token accounts follow `is_open` alone (D80). Real accounts can order only from restaurants in the delivery city, which for a group is the owner's; test tokens are exempt, so graders' fixed dish ids work from anywhere (D94).
3. **Preview** (`preview_order`) computes the total, checks `max_total` (D11), flags high value (> ₹2,000 or over budget, D9) and stores a **confirmation row**: a 128-bit id, a SHA-256 hash of the exact cart and prices, and a 10-minute expiry.
4. **The user says yes.** In outside clients, the tool descriptions tell the model to show the preview and ask. In Genie, the yes-gate decides: on the API backend (live) the model requests `place_order` and code allows or blocks it (D34). A yes counts only while it is the newest message, so an old one can't send an order twice (D89); on the local CLI backend the model has no `place_order` and code places the order itself (D41).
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
4. **Genie's yes-gate.** `place_order` reaches the server only after a human yes to the latest preview, whatever the model asks for (D34, D52, D89).

## Genie: how it decides to ask versus act
Acting is cheap, because nothing is ordered without a preview and a yes; asking always costs the user a turn. So the model acts whenever there's a food signal, and asks only when there's none ("something nice") or an edit points at nothing ("make it two" with an empty cart). If one named dish isn't sold nearby, Genie previews the closest one and says it is a substitute; if several were named, it asks (D95). Judging ambiguity is the model's job; **the limit is code's**: at most one clarifying question per request (preview to preview), counted in the `messages` table (D24). High-value orders need a typed yes containing the amount, or the Confirm button (D40).

Genie has two brain backends behind one interface (D41): the Messages API (deployed), and the author's local Claude Code CLI (development and evals). Both share the gate, clarify cap, store, SSE events and spend accounting.

## Group orders (D43-D45)
The owner starts a group and shares a code that lasts 2 hours, for up to 10 members. Each dish is checked against the person adding it and against the owner. Only the owner previews and places, and any later change voids the preview.

## Around the model (D56-D68)
- Before the model: phone numbers and emails are removed from typed text; only the last 10 to 15 turns are sent.
- After the model: every ₹ amount is checked against tool results, with a correction line on a mismatch.
- Every preview, place and cancel is written to `order_audit`; one timing log line per model call, tool call and turn.
- Stated likes and dislikes (`save_preference`) are hints. Chats idle 30 days are removed; users can delete them sooner.
- While a reply is being prepared, the chat shows the app's own progress line, at no model cost (D87).
- Limit: `/mcp` cannot prove an outside app asked its user before `place_order` (D57).
- Limit: the connector's instructions ask outside assistants to offer only Twiggy's dishes; we can't stop one browsing the web itself.

## Data model

```mermaid
erDiagram
  localities ||--o{ users : "delivery area"
  restaurants ||--o{ dishes : serves
  users ||--o| carts : has
  carts ||--o{ cart_items : holds
  dishes ||--o{ cart_items : in
  users ||--o{ confirmations : gets
  confirmations ||--o| orders : "places once"
  users ||--o{ orders : places
  restaurants ||--o{ orders : receives
  orders ||--|{ order_items : snapshot
  users ||--o{ conversations : has
  conversations ||--o{ messages : contains
  users ||--o{ group_carts : owns
  group_carts ||--o{ group_members : has
  group_members ||--o{ group_cart_items : adds
  users ||--o{ oauth_refresh_tokens : connects
```

- **One cart per user, one restaurant per cart** (`carts.user_id` is the primary key).
- **`orders.confirmation_id` is unique**, so one confirmation can never make two orders.
- **Order lines are copies** of name and price, so a menu change doesn't rewrite history.
- **No order status column:** it is computed from `placed_at`.
- **Other tables:** `user_preferences`, `order_audit`, `chat_log`, `feedback`, `usage_daily` (spend), `oauth_clients`, `oauth_requests`, `oauth_codes`.

Schema: `contracts/schema.sql` and `contracts/migrations/`.

## Trade-offs

| Chose | Over | Cost we accept |
|---|---|---|
| Stateless functions, all state in Postgres (D2) | a long-running server | a database round trip for every step; streams are kept short and reopened |
| Genie calls our own `/mcp` over HTTP (D21) | calling the services directly | extra latency, in return for one path for every client |
| Order status computed from time (D17) | a worker updating rows | status can't depend on real kitchen events |
| Unknown allergy blocks every dish (D12) | guessing | a typo hides the whole menu until fixed; the reply names the word |
| Radius limits search only, city limits real orders (D33, D94) | one strict rule | test tokens can order across cities, so graders' fixed ids work |
| Google accounts not linked to password accounts (D90) | merging by email | a password user can't switch to Google |
| Preview a substitute for one missing dish (D95) | asking first | the cart can hold a dish the user didn't name, until they say no |
| Rate limits held in memory | a shared store | counted per server instance |
| `/mcp` trusts the client to ask before ordering (D57) | a second approval step | the confirmation id binds the order to one previewed cart, not to a human click |

## Failure handling (D37, D38)
- Model calls: 3 retries on a busy model, then a second model; errors become a plain sentence plus an `error` SSE event (D61).
- A turn has a 45 s deadline and each tool call 15 s; one turn at a time per conversation (D60, D62).
- A failed read tool goes back to the model as `is_error`, and it carries on. `place_order` is **never retried automatically** after an ambiguous failure: the user is told to check My Orders. A manual retry is safe because the id is single-use.
- At most 8 tool calls per turn; 20 chats an hour per user (test tokens exempt, D88); a daily spend cap ($10 for users, $2 shared by test tokens) reserved in the DB before each model call (D63). `scripts/spend.py` shows what has been spent (D91).
- Any unhandled exception returns the `INTERNAL` envelope with no exception text (tested: a DSN in an error message doesn't leak).

## Security
- Passwords: argon2id; unknown emails still run one verify against a dummy hash, so login timing reveals nothing.
- Tokens: HS256 with a pinned algorithm; `exp`, `iat` and `sub` are required; `alg: none`, other algorithms, tampered signatures and expired tokens all get the same 401. On Vercel, auth refuses to run with the dev-default secret.
- Isolation: every query is scoped by `user_id`; someone else's cart, order or confirmation id behaves exactly like a missing one (404 or `NOT_FOUND`).
- The OAuth consent page can't be framed by another site.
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
- Evals (`evals/`): 40 dataset intents through Genie's real chat API, scored by deterministic checks against the dataset's own dish facts, plus a judge model, different from the agent's, only for the two subjective keys (D27–D28). On the live site on 24 Dec: 37 of 40 with no constraint violations, after tuning on those intents; details in the README.
