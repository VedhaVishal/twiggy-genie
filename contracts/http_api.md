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
