# web/src/chatState.js
Owner: genie · Status: built and tested (`node --test web/src`) · Decisions: D25

## What it does
One reducer that turns the server's SSE events into what the chat screen shows: message bubbles, the tool-call trace (G1), the live cart, preview cards and the placed order. No React in it, so it can be tested alone.

## Where it sits
Called by: `Chat.jsx` (`useReducer`). Fed by: `api.streamSSE` events named in `contracts/sse_events.md`.

## Key lines
- `tool_call` / `tool_result`: add a trace row, then flip it to ✓ or ✗ with the server's one-line summary. The user sees what Genie did, including refusals.
- `cart_updated` → `closePreviews(..., 'superseded')`: any cart change voids an open preview, mirroring the server (D7: the cart hash changes), so an old Confirm button can't be pressed.
- `confirmation_required` supersedes older previews and attaches the new one to the current assistant message.
- `order_placed`: closes the preview, clears the cart, and sets `order`, which mounts the tracking card.
- `fromHistory()`: rebuilds the chat after a reload from text rows only; tool rows and thinking are skipped.
- `error` ends the turn (`busy: false`) and shows the plain sentence from the server.

## If you changed it
`web/src/chatState.test.js` covers: streaming, failed tools, preview lifecycle, order placed, Confirm without a user bubble, errors, history, and the SSE parser.

## Examiner questions
- **Q:** Why can't a stale Confirm button order something? **A:** The UI voids it on any cart change, and the server and the yes-gate would refuse it anyway (single-use id bound to the cart hash, D6–D8; gate D34).
- **Q:** Why a reducer? **A:** Events arrive in many small pieces; one pure function makes the screen a function of the event list, which is easy to test.
