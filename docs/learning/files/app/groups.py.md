# app/groups.py
Owner: core · Status: built, tested on the test DB · Decisions: D43, D44, D45 (and D6–D9, D12, D13, D19 reused)

## What it does
Group orders. The owner creates a group cart and shares `/g/<code>`. Friends, signed in or with a guest eval token, join and add their own lines. Only the owner previews and places, through the **same** single-use confirmation id as a solo cart. Reached through the existing cart tools with `group_code`, plus `create_group_order`, `join_group_order`, and REST `/api/groups/...`.

## Where it sits
Called by: `services.add_to_cart` / `update_cart_item` / `view_cart` / `preview_order` (when `group_code` is set), `services.place_order` (when the confirmation has a `group_id`), `app/routes/bonus.py`, the MCP tools (T2) · Calls: `services` helpers (`_cart`, `_violations`, `_refuse_unsafe`, `_insert_order`, `redeem_confirmation`) · Data: `group_carts`, `group_members`, `group_cart_items` (migration 001), plus `confirmations.group_id` and `orders.group_id`.

## Key lines
- **Separate tables (D43).** `carts` is one per user and `cart_items` is keyed by (user, dish), so it can't hold two friends' lines for the same dish. Separate tables leave the graded solo path's code and tests unchanged.
- **`_check_line(adder, owner, dish)`**: a line must suit the adder **and** the owner, who pays and receives. A refusal's `details.profile` says whose rule fired. For the owner's rules the message reveals only what explains it ("contains peanut, which the group owner can't have"), and never their unverifiable list.
- **`_check_orderable`** re-checks every line at preview **and** place against each adder's **current** profile and the owner's. A friend who changes their allergies after adding blocks the preview. The message names the line and who added it, not the friend's profile.
- **`group_hash`** = sha256 of `["group", group_id, restaurant, sorted (adder, dish, qty, unit_price)]`. A friend adding after the owner's preview changes it, so `place_order` refuses with `CART_CHANGED`. That's the existing D7 mechanism, not a new rule.
- **`place_from_confirmation`** runs inside `place_order`'s transaction: lock the group row, check it's open (read-only, so a refusal keeps the id), compare the hash, re-run the guardrails, `redeem_confirmation`, insert the order (the owner's, delivered to the owner, `clear_cart=False` so their solo cart is untouched), then mark the group `PLACED`.
- **`SELECT ... FOR UPDATE`** on the group row in every write: concurrent adds and a place can't interleave between the hash check and the insert.
- **One price per dish per group**: a second member adding a dish copies the existing line's `unit_price`, so merging per dish into `order_items` (PK order, dish) is always well defined.
- **`create_group_order` is idempotent**: `ON CONFLICT (owner_id) WHERE status = 'OPEN' DO NOTHING` on a partial unique index, then re-select. A retrying client gets the same group and code; two parallel creates can't make two open groups.
- **Plain-text code (D44)**: 128-bit `token_urlsafe(16)`, 2 h. It only lets someone add lines to a cart the owner must still review and confirm, so hashing it buys nothing and would stop the owner re-sharing the link.
- **P5**: a non-member with a code can join (that's what the link is for), but every other call gets `GROUP_NOT_FOUND`. A member calling an owner-only action gets `NOT_GROUP_OWNER` (403), since they already know the group exists.

## The SSE stream (`GET /api/groups/{code}/events`)
It polls `updated_at` and the effective status every 1.5 s and sends `group_updated` when either changes. At PLACED, CLOSED or EXPIRED it sends `group_closed` and ends, and it ends anyway after 25 s (D2: short streams on serverless; the browser reopens). The stream opens its own connection through the `db.get_connector` dependency. **Found while testing:** the first version called `db.connect()` directly, so the route test's stream read from `DATABASE_URL` (production) instead of the test DB. It was a read and failed harmlessly, but a dependency the tests override keeps tests off production.

## If you changed it
Check only the adder and a friend could put the owner's allergen in the owner's order. Skip the re-check at preview and a profile change after adding goes unnoticed. Drop the adder from the hash and moving a line between members wouldn't void the preview.

## Examiner questions
- **Q:** A friend adds a dish after the owner sees the total. What happens? **A:** The group hash changes, so `place_order` refuses with `CART_CHANGED` and the owner must preview again. The id isn't used up. Tested (`test_only_the_owner_previews_and_a_late_add_voids_the_preview`).
- **Q:** Whose allergies count? **A:** Both the adder's and the owner's, at add, preview and place.
- **Q:** Why not extend the existing cart table? **A:** Its primary key is the user; a group needs lines per member, and two members can add the same dish. Separate tables kept the graded solo flow and its tests untouched.
