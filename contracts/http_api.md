# HTTP API contract

All JSON. Errors use `{ "error": { "code", "message", "details" } }` with a matching HTTP status. Auth is `Authorization: Bearer <JWT>` (D4); the same token works for `/mcp`.

## Required by the graders

### `POST /api/eval/token`
Request: `{ "diet": "veg"|"jain"|"eggetarian"|"nonveg", "allergens": ["peanut", ...], "city": "Bengaluru", "budget": 500 }`
- `allergens` and `budget` are optional. `city` is matched case-insensitively against the 6 cities; anything else gets **422**.
- Allergens are mapped through synonyms (D12); unknown ones are stored in `unverifiable_allergens`.
- Creates a fresh `is_eval` user at the city's "City Centre" locality.

Response **200**: `{ "token": "...", "user_id": "...", "expires_at": "...", "unverifiable_allergens": [] }`. The token lasts 24 h (D4).
Rate limit: 60 requests a minute per IP.

## Auth and profile (M1)

| Method | Path | Body / result |
|---|---|---|
| POST | `/api/auth/signup` | `{ email, password (≥8), display_name, diet, allergens[], default_budget, city, locality_id, address_line }` → `{ token, user }`; an email already in use gives **409** `EMAIL_TAKEN` |
| POST | `/api/auth/login` | `{ email, password }` → `{ token, user }`; a wrong email or password gives the same 401 |
| GET | `/api/me` | → `user` (no password hash) |
| PUT | `/api/me` | profile fields → `user`, with `unverifiable_allergens` |
| GET | `/api/localities?city=` | → `[{ id, city, name }]` (public) |

The delivery label (`user.delivery_label`, stored on orders and returned as `preview_order.deliver_to`) is `"<address_line>, <locality>, <city>"`, e.g. `"12 MG Road, Koramangala, Bengaluru"`. Eval users have no address line: `"City Centre, Bengaluru"`.

Signup and login are limited to 10 a minute per client IP (**429** `RATE_LIMITED`), counted per server instance.

## Commerce (M2), for the UI and tests

The same service functions as the MCP tools, so guardrails behave identically.

| Method | Path | Same as tool |
|---|---|---|
| GET | `/api/restaurants?query&cuisine&max_price&min_rating&max_eta_minutes&min_spice&max_spice&include_closed&limit` | `search_restaurants` |
| GET | `/api/restaurants/{id}/menu?include_unsafe` | `get_menu` |
| GET | `/api/cart` | `view_cart` |
| POST | `/api/cart/items` `{ dish_id, quantity, replace_cart }` | `add_to_cart` |
| PATCH | `/api/cart/items/{dish_id}` `{ quantity }` | `update_cart_item` |
| POST | `/api/orders/preview` `{ max_total? }` | `preview_order` |
| POST | `/api/orders` `{ confirmation_id, high_value_ack }` | `place_order` |
| GET | `/api/orders` | the user's orders, newest first, at most 50: `[{ order_id, restaurant_name, status, total, eta_minutes, placed_at, cancelled_at }]`; `status` is computed from time (D16) |
| GET | `/api/orders/{id}` | `track_order` |
| POST | `/api/orders/{id}/cancel` | `cancel_order` |

## Genie (M4)

| Method | Path | Notes |
|---|---|---|
| POST | `/api/chat` `{ conversation_id?, message }` | Streams SSE events (see sse_events.md). Creates a conversation if none is given. |
| POST | `/api/chat/confirm` `{ conversation_id, confirmation_id, high_value_ack }` | The UI's **Confirm** button. Equivalent to the user typing "yes" (P4). |
| GET | `/api/conversations/{id}` | message history for reload |
| GET | `/api/orders/{id}/events` | SSE stream of `order_status` events; closes after 25 s or at a terminal status, and the browser reopens it (D2, D25) |

## Ops

| Method | Path | Notes |
|---|---|---|
| GET | `/api/health` | runs `SELECT 1`; → `{ ok, db_ms, version }` |

## Bonus: usual, suggestions, group orders (D42-D48)

| Method | Path | Same as tool / notes |
|---|---|---|
| GET | `/api/me/usual` | `get_my_usual` |
| GET | `/api/suggestions/now?limit` | `suggest_for_now` |
| POST | `/api/groups` | `create_group_order` → `{ group, join_code, join_url, expires_at }`; idempotent (an owner's OPEN group comes back with its code) |
| POST | `/api/groups/join` `{ code }` | `join_group_order` → `{ group }`; idempotent for a member |
| GET | `/api/groups/{code}` | `{ cart, group }`, same as `view_cart` with `group_code`; members only, others get `GROUP_NOT_FOUND` |
| GET | `/api/groups/{code}/restaurants` | what the group page offers: open places in the OWNER's city, dishes filtered for the member asking; members only (D94) |
| DELETE | `/api/groups/{code}` | owner closes an OPEN group → `{ group }` (status `CLOSED`); later joins and adds get `GROUP_CLOSED` |
| GET | `/api/groups/{code}/events` | SSE for members: `group_updated { group, cart }` on every change, `group_closed { status, order_id }` at PLACED, CLOSED or EXPIRED; closes after 25 s and the browser reopens it. Auth as `/api/orders/{id}/events`: fetch with `Authorization: Bearer`, never a token in the URL |

Existing routes take an optional `group_code` (body for writes, query for reads), mapped to the same tool inputs:
`POST /api/cart/items { dish_id, quantity, replace_cart, group_code? }`,
`PATCH /api/cart/items/{dish_id} { quantity, group_code?, member_no? }`, `GET /api/cart?group_code=`,
`POST /api/orders/preview { max_total?, group_code? }`. `POST /api/orders` is unchanged: the confirmation already records which cart it covers.

Guests joining a group get a token from the existing `POST /api/eval/token` (diet, allergens, the group's city). `join_url` is the web route `/g/<code>`, served by the frontend fallback (outside `/api`).
## Added 2026-12-23
- `POST /api/voice/rewrite` `{ text }` → `{ text }`: fixes speech mishearings before they are shown (D81). Returns the words unchanged on any failure or when the daily cap is reached; 20 a minute per user.
- `POST /api/chat` takes an optional `voice: true` for spoken messages; a Devanagari one is answered in Roman Hinglish (D75).
- `GET /api/map?restaurant_id=|order_id=`: restaurant and delivery points for the map; an order must be the caller's.
- `POST /api/chat` and `/api/chat/confirm` answer **409** `CONVERSATION_BUSY` while a turn is running in that conversation (D60).
- `DELETE /api/conversations` deletes all of the caller's chats: `{ deleted }` (D64).
- `POST /api/feedback` `{ message_id, rating: 1 | -1 }`; **404** unless it is an assistant reply of the caller (D68).
- `GET /api/preferences` and `DELETE /api/preferences/{item}`: `{ likes, dislikes }` (D67).

## OAuth for MCP clients (D85, only when `OAUTH_ENABLED=1`)

- `GET /.well-known/oauth-protected-resource[/mcp]`, `GET /.well-known/oauth-authorization-server`
- `POST /register` (public clients, allowlisted redirect URIs), `GET|POST /authorize`, `POST /token` (form-encoded, OAuth errors)
- `GET /api/oauth/request?request=` -> `{ app_name, redirect_host, account_name, account_email }` (user token)
- `POST /api/oauth/decision { request, approve }` -> `{ redirect_to }` (user token)
- Access tokens have `aud = <PUBLIC_URL>/mcp`; REST refuses any token with an `aud`.

## Sign in with Google (D90)

- `GET /api/auth/config` -> `{ google_client_id | null }`
- `POST /api/auth/google { credential, display_name?, diet?, allergens?, default_budget?, city?, locality_id?, address_line? }` -> `{ token, user }`, or `{ needs_profile: true, email, name }` for a new user without a profile. **409** `EMAIL_TAKEN` if the email has a password account.

D96: each entry of `allergens` is at most 40 characters (422 otherwise).
