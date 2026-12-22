# app/usual.py
Owner: core · Status: built, tested on the test DB · Decisions: D48 (G2), D12, D13, D19

## What it does
`get_my_usual(conn, user)` answers "what do I usually order?". It returns the user's most-ordered dishes (up to 5), restaurants (up to 3) and typical spend, all built from **their own non-cancelled orders** (the newest 50). Exposed as `GET /api/me/usual` and, via T2, the MCP tool `get_my_usual`.

## Where it sits
Called by: `app/routes/bonus.py`, `app/mcp_server.py` (T2) · Calls: `services._dish`, `_violations`, `_distance_km`, `geo.eta_minutes` · Data it touches: reads `orders`, `order_items`, `restaurants`, `dishes`; writes nothing.

## Key lines
- `WHERE user_id = %s AND cancelled_at IS NULL`: a cancelled order is not a preference.
- `if _violations(user, d): unsafe += 1; continue`: history is re-checked against the **current** profile. Someone who ordered chicken last month and is veg today must not be offered the chicken. The same pure guardrail function as add and place, so the rule can't drift.
- Restaurants are dropped if they're closed (`is_open`, D19) or in a different city than the user's current one. The counts go in `hidden`, so the client can say "2 past favourites are closed" without showing them.
- `statistics.median(totals)`: one party order shouldn't define "typical". `round` keeps rupees whole (D20).
- A user with no orders gets empty lists and `typical_spend: null`: a normal state, not an error.
- A group order counts for its owner (it's the owner's row in `orders`). Lines someone added to a friend's group don't count (D48).

## If you changed it
Skip the read-time re-check and "usual" becomes a way to put an unsafe dish in front of the user. The add would still be refused, but the suggestion is already wrong.

## Examiner questions
- **Q:** Why re-check old orders against today's profile? **A:** Profiles change (a new allergy, going veg). The store of past orders is history; what we *suggest* must obey today's rules. `test_a_dish_unsafe_for_the_current_profile_is_hidden` covers it.
- **Q:** Why median, not mean? **A:** One ₹3,000 party order would drag the mean far above what the user normally spends.
- **Q:** How is closing a restaurant tested without breaking other suites on the shared test DB? **A:** Inside `conn.transaction(force_rollback=True)`: the change is invisible to other sessions and rolled back afterwards.
