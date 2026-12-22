# web/src/OrderCard.jsx
Owner: genie · Status: built; checked against the live API later · Decisions: D2, D17, D25, D36

## What it does
The order tracking card (G3): a step list from Placed to Delivered, minutes to go, and a Cancel button while the order is Placed or Accepted.

## Where it sits
Called by: `Chat.jsx` after `order_placed`. Calls: `GET /api/orders/{id}/events` (SSE) and `POST /api/orders/{id}/cancel`.

## Key lines
- The `while (live)` loop reopens the stream after the server closes it (~25 s, D25) until a terminal status, with a 1 s pause. The stream is the only source of status because status is computed from timestamps on the server (D17, D36).
- `cleanup`: `ctrl.abort()` on unmount, so no stream keeps running after the card goes away.
- Cancel is offered only for PLACED/ACCEPTED, matching the server rule; the server still refuses it otherwise and the message is shown.

## If you changed it
Checked by hand in the browser; the stream logic on the server side is tested in `tests/genie/test_sse.py`.

## Examiner questions
- **Q:** Why does the stream close every 25 s? **A:** Serverless can't hold connections open; the browser reconnects (D2).
