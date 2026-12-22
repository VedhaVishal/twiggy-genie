# app/services.py
Owner: core (author writes 2 functions) · Status: stub (signatures frozen) · Decisions: D6–D11, D17–D19, D31–D36

## What it does
**All** commerce logic lives here: search, menu, cart, preview, place, track, cancel. REST routes and MCP tools are thin adapters that call these functions, so a rule enforced here is enforced for every client.

## Where it sits
Called by: REST routes, `mcp_server.py`. Calls: `guardrails.py` (diet, allergens), `geo.py` (ETA), the DB.

## Key lines
- Every function takes `(conn, user: UserCtx, q: <Input>)`: per-user by construction, typed input.
- `redeem_confirmation()` (**AUTHOR-WRITTEN**): `UPDATE confirmations SET used_at=now() WHERE id=… AND user_id=… AND used_at IS NULL AND expires_at>now() RETURNING *`. This is the lock: the database checks and sets in **one** step, so two parallel `place_order` calls can't both succeed.
- `place_order` order of work: read-only checks (expired? needs the ₹2,000 ack? cart changed? guardrails still pass?), then redeem, then insert the order, all in one transaction. **Why this order:** a fixable mistake like a missing ack shouldn't burn the id, but the final decision must be atomic.
- `order_status()` (**AUTHOR-WRITTEN**): a pure function of time. No worker updates statuses; it is computed whenever someone asks.

## If you changed it
Moving a rule out of here into a route or into Genie's prompt would leave the MCP door unguarded. The trap tests in `tests/traps/` exist to catch that.

## Examiner questions
- **Q:** Why does the confirmation id live in code, not the prompt? **A:** A prompt is a request and code is a lock. Injected text can talk the model into skipping a step, but it can't make `redeem_confirmation` return a row for an id that was never issued, has expired or was already used.
- **Q:** What if the price changes between preview and place? **A:** The cart hash includes unit prices, so the hash no longer matches and the result is `CART_CHANGED`; the user must preview again.
- **Q:** Why compute status instead of storing it? **A:** No background worker is needed (it works on serverless), it's trivially testable by passing in `now`, and it can never be "stuck".
