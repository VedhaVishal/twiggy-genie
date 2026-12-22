# app/genie/sse.py
Owner: genie · Status: built and tested · Decisions: D25, D2

## What it does
Formats Server-Sent Events frames and produces the `order_status` stream for the tracking card.

## Where it sits
Called by: `routes/chat.py`. Calls: nothing (the order lookup is passed in).

## Key lines
- `fmt()`: `event:` line, one `data:` line of JSON, blank line. `json.dumps` escapes newlines, so a token containing a line break can't break the frame. `ensure_ascii=False` keeps ₹ readable.
- `order_events()`: emits on the first read and on each status change, closes at DELIVERED/CANCELLED or after 25 s, and the browser reopens it (D2: serverless can't hold a connection open). `sleep` and `clock` are parameters so tests run without waiting.

## If you changed it
`tests/genie/test_sse.py`.

## Examiner questions
- **Q:** Why poll the status instead of pushing? **A:** Status is computed from timestamps (D17), so there is nothing to push from; each poll recomputes it.
- **Q:** Why close after 25 s? **A:** Serverless functions have time limits; the browser's reconnect makes it seamless.
