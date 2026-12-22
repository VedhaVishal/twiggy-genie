# contracts/ (schema.sql, mcp_tools.md, http_api.md, sse_events.md)
Owner: main, frozen · Status: frozen 2026-12-21 · Decisions: D6–D36

## What it does
The agreements every part builds against: the tables, the 9 MCP tools (inputs, outputs, error codes, check order), the REST endpoints and the streaming events. Written **before** code, so three terminals could build in parallel without guessing.

## Key lines (schema.sql)
- `confirmations.used_at TIMESTAMPTZ` (NULL = unused): single use is a column the redeem `UPDATE` flips exactly once.
- `orders.confirmation_id UNIQUE`: a second lock; even a bug in redeem can't create two orders from one id.
- `orders` stores `placed_at`, `prep_minutes`, `eta_minutes`, `cancelled_at`, but **no status column**: status is computed (D17).
- `order_items` snapshots name and price, so later menu changes don't rewrite order history.
- `messages.content JSONB`: Genie's memory stores raw model content blocks, so the server, never the browser, rebuilds the conversation (D23).

## Examiner questions
- **Q:** Why write contracts first? **A:** Parallel work needs fixed interfaces; it's also how the hidden tests see us. They only know the tool contract.
- **Q:** Why is there no status column? **A:** A stored status needs something to keep updating it. A computed one is always right and works on serverless.
