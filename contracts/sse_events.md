# SSE event contract (D25)

`POST /api/chat` answers with `Content-Type: text/event-stream`. Each event is `event: <name>\ndata: <json>\n\n`. One stream covers one user turn; it ends with `done` or `error`.

| Event | Data | UI use |
|---|---|---|
| `turn_start` | `{ conversation_id, turn_id }` | store the conversation id |
| `token` | `{ text }` | append to the assistant bubble |
| `tool_call` | `{ call_id, name, input }` | trace row "calling search_restaurants…" |
| `tool_result` | `{ call_id, name, ok, summary, error_code? }` | trace row ✓ or ✗ with a one-line summary (G1) |
| `cart_updated` | `{ cart: Cart }` | redraw the live cart panel |
| `confirmation_required` | `{ confirmation_id, total, eta_minutes, cart: Cart, requires_high_value_ack, reasons[], expires_at, deliver_to }` | show the order preview card with **Confirm** / **Change** buttons |
| `order_placed` | `{ order_id, total, eta_minutes }` | open the tracking card and subscribe to `/api/orders/{id}/events` (G3) |
| `guardrail` | `{ code, message }` | e.g. a blocked place_order (P4) or an injection warning; shown as a system note |
| `error` | `{ code, message }` | end of stream |
| `done` | `{ turn_id, message_id, usage: { input_tokens, output_tokens, cache_read_tokens, cost_usd }, tool_calls, latency_ms }` | metrics; the eval harness reads these too |

`GET /api/orders/{id}/events`: `order_status { order_id, status, eta_remaining_minutes, at }` on every change, then it closes.

`GET /api/groups/{code}/events` (D45): `group_updated { group: GroupInfo, cart: Cart }` on every change, `group_closed { status, order_id }` at PLACED, CLOSED or EXPIRED, then it closes; otherwise it closes after 25 s and the browser reopens it.

## Genie's confirmation gate in code (proposal P4)

The LLM can *request* `place_order`, but Genie's orchestrator runs it only if:
1. this conversation's latest preview (`messages.pending_confirmation_id`) matches the requested `confirmation_id`, and
2. the user's latest message came **after** that preview and is an explicit yes: the Confirm button, or text matching a fixed affirmative list (yes, yeah, confirm, place it, go ahead, haan, haan ji, theek hai, kar do).

Anything else returns the error `AWAITING_USER_CONFIRMATION` to the model and sends a `guardrail` event, without calling the server. The server's confirmation id (D6) protects every MCP client; this gate makes "waits for yes" a code fact inside Genie too.
## Added 2026-12-23
- `error` codes `TURN_TIMEOUT` (45 s, D60) and, unchanged, `MODEL_BUSY` after retries and fallback (D61).
- `guardrail` code `PRICE_CHECK`: a correction line follows as a `token` (D56).
- `done.message_id` is the stored reply, for `POST /api/feedback`.
