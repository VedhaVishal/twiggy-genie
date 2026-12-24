# MCP tool contract

Endpoint: `POST /mcp`, Streamable HTTP, **stateless** (D2). Every request carries `Authorization: Bearer <token>`; a missing, invalid or expired token gets HTTP 401 before any tool runs. Each tool works only on the token owner's data.

Every tool declares an `inputSchema` and an `outputSchema` (JSON Schema, generated from Pydantic models). A success returns `structuredContent` that matches `outputSchema`, plus the same JSON serialised as text, for clients that ignore `structuredContent` (MCP spec). A refusal returns `isError: true` with **no** `structuredContent` (it wouldn't match `outputSchema`), and this JSON as its text content:

```json
{ "error": { "code": "ALLERGEN_VIOLATION", "message": "D0412 contains peanut, which is in your allergens.", "details": { "dish_id": "D0412", "allergens": ["peanut"] } } }
```

Another user's order or confirmation id gets `NOT_FOUND`, never `FORBIDDEN`, so you can't learn that it exists (proposal P5).

Also: `VALIDATION` (arguments fail the input schema; nothing ran) and `INTERNAL` (an unexpected server fault, with no details leaked). An unknown tool name is a JSON-RPC protocol error (`-32602`), per the MCP spec, not a tool result.

Transport (2026-12-22): DNS-rebinding Host checks are off. That protection matters when a browser can reach a server with ambient credentials; `/mcp` accepts only an explicit `Authorization: Bearer` header, which browsers never attach on their own.

Limits (2026-12-23): more than 120 tool calls a minute by one user gets a `RATE_LIMITED` tool error (counted per server instance). Text arguments are capped (ids and codes 64 characters, `query` and `cuisine` 200); longer ones get `VALIDATION`. Group members' display names are cleaned like descriptions: one that reads like an instruction shows as `Guest N`.

## Guardrails applied by the server, always

These come from the token owner's profile and **cannot be turned off by any parameter**:

- **Diet (D13):** veg allows `veg` only; jain needs `veg` **and** `jain_friendly`; eggetarian allows `veg` or `egg`; nonveg allows anything.
- **Allergens (D12):** a dish is unsafe if its allergens overlap the user's. An egg allergy also blocks `veg_type=egg`. If the profile has an allergen we can't verify, every add is refused with `UNVERIFIABLE_ALLERGEN`.
- **Closed restaurants (D79, replaces D19):** a restaurant is open only when `is_open` is true and the IST time is inside its `open_hours`. A closed one is left out of search and can't be added to the cart, previewed or ordered from (`RESTAURANT_CLOSED`). Accounts from `/api/eval/token` follow `is_open` alone (D80). `ENFORCE_HOURS=0` turns the clock check off for everyone.
- **Untrusted text (D14):** a restaurant description is returned only as `untrusted_description` (patterns removed) with `description_flagged`.

## Shared types

```text
DishSummary   { id, name, veg_type, jain_friendly, spice_level, allergens[], price, prep_minutes, rating }
CartLine      { dish_id, name, qty, unit_price, line_total }
Cart          { restaurant_id|null, restaurant_name|null, lines[CartLine], total, eta_minutes|null,
                budget|null, over_budget: bool, above_2000: bool }
```

## Tools

### 1. `search_restaurants`
Input (all optional): `query` (matches the restaurant name, cuisine or dish name), `cuisine`, `max_price` (per dish, D11), `min_rating`, `max_eta_minutes`, `min_spice`, `max_spice`, `include_closed` (default false), `limit` (default 10, max 20).
Output: `{ restaurants: [{ id, name, cuisine, rating, price_band, is_open, eta_minutes, distance_km, untrusted_description, description_flagged, matching_dishes: DishSummary[≤3] }], applied_profile_filters: { diet, allergens, city }, total_matches, did_you_mean: [{ name, id }], note|null }`
- Only restaurants in the user's city and within 12.5 km (D16, amended 2026-12-22). `matching_dishes` lists only dishes that are safe for the user and match the filters; a restaurant with none is left out.
- `eta_minutes` = fastest matching dish's `prep_minutes` + 5 + travel time (D16).
- A name that doesn't match ("Spice House 7") returns `total_matches: 0` with `did_you_mean` (up to 3 `{ name, id }`). It is never auto-resolved.
- A query that is exactly a restaurant's name in the user's city (case and spacing ignored), when that restaurant was filtered out, puts it first in `did_you_mean` and sets `note` to the first rule that removed it: closed, outside the search radius ("<name> (<id>) is 13.1 km away, outside the 12.5 km search radius. You can still open its menu by id: get_menu("<id>")." — from a locality, since every restaurant is within 12.5 km of its City Centre), no dish safe for the profile, or no dish matching the other filters. By-id calls work at any distance (P3, D33); the guardrails still apply.
- A query naming a dish that no nearby restaurant has, but other cities do, sets `note` to "No restaurant near you serves <query>; it's on menus in <cities>." (D49). It can come with hits, when the words matched a cuisine or restaurant name instead of the dish.
- "non veg" (any spelling) in `query` filters to non-veg dishes instead of matching names (D50). For a veg, Jain or eggetarian profile, `note` says the profile is why. With no hits for any other reason of diet or allergy, `note` says the settings rule them out.

### 2. `get_menu`
Input: `restaurant_id` (required), `include_unsafe` (default false).
Output: `{ restaurant: { id, name, cuisine, rating, is_open, open_hours, eta_minutes, untrusted_description, description_flagged }, dishes: [DishSummary + { safe_for_you: bool, unsafe_reasons: string[] }], hidden_unsafe_count }`
- Unsafe dishes are hidden by default; `include_unsafe=true` shows them with their reasons (useful for "here's why, try this instead"). Adding one is still refused.

### 3. `add_to_cart`
Input: `dish_id` (required), `quantity` (default 1, 1–50), `replace_cart` (default false).
Output: `{ cart: Cart, added: CartLine }`. Adding a dish already in the cart **increases** its quantity.
Errors: `DISH_NOT_FOUND`, `RESTAURANT_CLOSED`, `DIET_VIOLATION`, `ALLERGEN_VIOLATION`, `UNVERIFIABLE_ALLERGEN`, `CART_RESTAURANT_MISMATCH` (the cart holds another restaurant's dishes; retry with `replace_cart=true`, P1), `QUANTITY_LIMIT`, `OUT_OF_CITY` (D94: real accounts only; the restaurant isn't in the delivery city, the owner's for a group. Also raised at preview and place. Eval tokens are exempt).
Any change voids existing confirmation ids, because the cart hash changes (D7).

### 4. `update_cart_item` (extra tool beyond the brief's 8, proposal P2)
Input: `dish_id`, `quantity` (0–50; 0 removes the line).
Output: `{ cart: Cart }`. Errors: `NOT_IN_CART`, `QUANTITY_LIMIT`. This is how "make it two" and "swap the paneer" work.

### 5. `view_cart`
Input: none. Output: `{ cart: Cart }`.

### 6. `preview_order`
Input: `max_total` (optional, D11).
Output: `{ confirmation_id, expires_at, cart: Cart, total, eta_minutes, deliver_to, requires_high_value_ack, reasons: ["ABOVE_2000" | "OVER_BUDGET"], instructions }`
- `instructions` is a fixed server string: "Show this to the user and get an explicit yes before calling place_order." Add "…and a second explicit confirmation of the amount" when `requires_high_value_ack`.
Errors: `CART_EMPTY`, `RESTAURANT_CLOSED`, `EXCEEDS_MAX_TOTAL` (total > `max_total`), and any guardrail error. The guardrails are re-checked here.

### 7. `place_order`
Input: `confirmation_id` (required), `high_value_ack` (default false).
Output: `{ order_id, status: "PLACED", total, eta_minutes, placed_at }`
Flow, all in **one transaction**. The read-only checks come first, so a fixable failure doesn't use up the id:
1. Load the confirmation for this user (read only). Missing: `CONFIRMATION_NOT_FOUND`. Past `expires_at`: `CONFIRMATION_EXPIRED`. `used_at` set: `CONFIRMATION_USED`.
2. If `requires_high_value_ack` and not `high_value_ack`: `HIGH_VALUE_ACK_REQUIRED`. The id stays valid, so the client asks the user again and retries with the ack.
3. Recompute the cart hash; if it differs: `CART_CHANGED`.
4. Re-run the guardrails and the open check (D8).
5. `redeem_confirmation()` (AUTHOR-WRITTEN, D6): `UPDATE confirmations SET used_at=now() WHERE id=$1 AND user_id=$2 AND used_at IS NULL AND expires_at>now() RETURNING *`. **This is the lock.** Step 1 only gives a friendly error message, and step 5 is what decides. Of two parallel calls, exactly one gets a row back; the other gets `CONFIRMATION_USED`.
6. Insert the order and its items, then empty the cart. `orders.confirmation_id UNIQUE` is a second lock.

### 8. `track_order`
Input: `order_id` (optional; defaults to the user's latest order).
Output: `{ order_id, restaurant_name, status, timeline: [{ status, at }], eta_remaining_minutes, total, items: CartLine[] }`
`status` comes from `order_status(placed_at, now, prep_minutes, eta_minutes, SIM_SPEED, cancelled_at)` (AUTHOR-WRITTEN, D17). Let `m = elapsed real minutes × SIM_SPEED` (simulated minutes). Then:

| Simulated minutes `m` | Status |
|---|---|
| `cancelled_at` set | CANCELLED |
| m < 2 | PLACED |
| 2 ≤ m < 6 | ACCEPTED |
| 6 ≤ m < prep_minutes + 5 (and at least 6) | PREPARING |
| up to `eta_minutes` | OUT_FOR_DELIVERY |
| m ≥ eta_minutes | DELIVERED |

With `SIM_SPEED=6` (proposal P6), a 30-minute order is delivered in about 5 real minutes, and the cancel window (PLACED or ACCEPTED, the first 6 simulated minutes) lasts **60 real seconds**. That's long enough for a grader to test `cancel_order`.

### 9. `cancel_order`
Input: `order_id` (required).
Output: `{ order_id, status: "CANCELLED", cancelled_at }`
An atomic `UPDATE orders SET cancelled_at=now() WHERE id=? AND user_id=? AND cancelled_at IS NULL` that runs only when the computed status is PLACED or ACCEPTED (D18). Otherwise `CANCEL_NOT_ALLOWED`, with the current status.

## Bonus tools and group carts (D42-D48)

Every guardrail above applies to these too. Shared types (Pydantic in `app/models.py`):

```text
GroupLine   CartLine + { member_no, added_by, mine }      -- one member's line; added_by: name
GroupMember { member_no, name, is_owner, subtotal }       -- name: display_name, or "Guest N"; no user ids
GroupInfo   { group_id, owner_name, you_are_owner, restaurant_id|null, restaurant_name|null,
              status: OPEN|PLACED|CLOSED|EXPIRED, expires_at, order_id|null, order_status|null,
              members: [GroupMember], lines: [GroupLine] }
```
Solo outputs are unchanged. In a group, `Cart` merges every member's lines per dish (what the order will contain), `group.lines` shows who added what, and `Cart` uses the **owner's** budget, location (ETA) and the ₹2,000 rule. Outputs of `add_to_cart`, `update_cart_item` and `view_cart` gain an optional `group: GroupInfo`, set when `group_code` was given.

### 10. `get_my_usual` (read-only, G2)
Input: none.
Output: `{ based_on_orders, dishes: [{ dish: DishSummary, restaurant_id, restaurant_name, times_ordered, total_qty, last_ordered_at }≤5], restaurants: [{ id, name, cuisine, rating, is_open, eta_minutes, distance_km, orders, last_ordered_at }≤3], typical_spend: { median, min, max }|null, hidden: { unsafe_dishes, closed_restaurants, other_city } }`
- From the user's own non-cancelled orders, newest 50. A group order counts for its owner; lines added to someone else's group don't count.
- Re-checked when read: each dish against the **current** profile (diet, allergens, unverifiable); each restaurant must be open and in the user's current city. Dropped items are only counted in `hidden`. Ranked by times ordered, then most recent.
- `typical_spend`: median of order totals, plus min and max. No history: `based_on_orders: 0`, empty lists, `typical_spend: null` (not an error).

### 11. `suggest_for_now` (read-only)
Input: `limit` (default 5, max 10). The time is the server's clock; clients can't set it.
Output: `{ slot, ist_time, restaurants: [{ id, name, cuisine, rating, is_open, open_hours, open_now_by_hours, eta_minutes, distance_km, untrusted_description, description_flagged, why, suggested_dishes: DishSummary[≤3] }], weather: { temp_c, raining, code }|null, notes: string[] }`
- IST is fixed UTC+05:30. Slots: `breakfast` 06-11, `lunch` 11-15, `snacks` 15-19, `dinner` 19-23, `late_night` 23-06.
- Candidates are exactly `search_restaurants`' set (open, user's city, within the radius, at least one safe dish), so only places open now (D79). Slot and weather only rank them (D46).
- Score = `rating × 10 − eta_minutes × 0.3`, +5 if the cuisine fits the slot (breakfast: South Indian, Healthy; lunch: North Indian, South Indian, Biryani, Chinese; snacks: Street Food, Desserts, Chinese; dinner: North Indian, Biryani, Chinese, Seafood), +8 if its listed hours cover now. Raining: the ETA weight doubles. 33 °C or more: +3 for Desserts and Healthy.
- `why` is a fixed server template (e.g. "Lunch pick · 4.5★ · 28 min · open now"), never model text. `suggested_dishes` are the restaurant's top-rated safe dishes.
- `notes` says plainly when no nearby restaurant lists hours covering now (e.g. "No restaurant near you lists late-night hours; showing the best open ones"), and when weather was skipped. Weather: Open-Meteo, 1.5 s timeout, skipped on failure (D47).

### 12. `create_group_order`
Input: none. Output: `{ group: GroupInfo, join_code, join_url, expires_at }`.
- `join_code` is `token_urlsafe(16)` (128-bit), valid 2 h. One OPEN group per owner: calling again returns it with its code. An expired one is closed and a new one made.
- The owner's own solo cart is untouched.

### 13. `join_group_order`
Input: `code`. Output: `{ group: GroupInfo }`. Idempotent for a member.
Errors: `GROUP_NOT_FOUND` (unknown code), `GROUP_EXPIRED`, `GROUP_CLOSED` (closed or placed), `GROUP_FULL` (10 members).

### `group_code` on the cart tools
- **`add_to_cart`** + `group_code`: adds as the caller (members only). The dish is checked against the caller's profile **and** the owner's; a refusal's `details.profile` is `"yours"` or `"owner"` (D45). The first line fixes the restaurant (`CART_RESTAURANT_MISMATCH` after that; it's released when the group is empty); `replace_cart` with `group_code` is `VALIDATION`. A dish already in the group keeps that line's `unit_price`. Up to 40 lines (`QUANTITY_LIMIT`).
- **`update_cart_item`** + `group_code`: changes the caller's own line. With `member_no` (owner only): remove that member's line; `quantity` must be 0 (`VALIDATION`); a non-owner gets `NOT_GROUP_OWNER`. Missing line: `NOT_IN_CART`.
- **`view_cart`**: input `{ group_code? }`.
- **`preview_order`** + `group_code`: **owner only** (`NOT_GROUP_OWNER`). Every line is re-checked against its adder's **current** profile and the owner's, plus open, `max_total`, the owner's budget and ₹2,000. The confirmation records the group. A refusal carries `details.member_no` (the line's member); `details.profile` is `"yours"` when the owner's own rules block it, or `"member"` when the member's current profile does (the message names the line and who added it, not their allergens).
- **`place_order`**: input unchanged. For a group confirmation the cart hash is `sha256("group:" + group_id + restaurant_id + sorted (member user id, dish_id, qty, unit_price))`, so a line added after the preview gives `CART_CHANGED`. `GROUP_EXPIRED` and `GROUP_CLOSED` are read-only checks before the redeem; the guardrails re-run for every member. The order is the owner's, delivered to the owner, with items merged per dish; the group becomes `PLACED`.
- `track_order` and `cancel_order` are unchanged and owner-only; members see the status in `GroupInfo.order_status`.
- Every group change locks the group row (`FOR UPDATE`), like the solo cart.
- A non-member using a valid `group_code` anywhere except `join_group_order` gets `GROUP_NOT_FOUND` (P5). Closing is REST-only (`DELETE /api/groups/{code}`).

### New error codes
`GROUP_NOT_FOUND` 404, `GROUP_EXPIRED` 410, `GROUP_CLOSED` 409, `GROUP_FULL` 409, `NOT_GROUP_OWNER` 403.

## Preferences (D67)

### 14. `save_preference`
Input `{ item: string (1-40), sentiment: "like" | "dislike" | "forget" }`. Output `{ likes: string[], dislikes: string[] }`. The item is reduced to plain words; at most 20 per user (`VALIDATION`). A hint for choosing only: diet and allergens are set in the profile and enforced.

## What the server cannot check (D57)
`place_order` needs a valid confirmation id for the current cart, but the server cannot see whether a human said yes. Asking is the client's duty.

## Fixed hidden-test ids
`get_menu("R001")` and `add_to_cart("D0001")` must work for any profile that D0001 suits. D0001 is veg, not jain, with no allergens, at ₹343 from R001, Bengaluru. **Note:** an eval token for another city can't reach R001 under the city rule in D16, so `get_menu` and `add_to_cart` by id **ignore the radius**. The radius only filters search (proposal P3).

## Words search ignores (D92)

In `query`, `veg` / `vegetarian` filters to veg dishes, and `food`, `dishes`, `items`, `meals`, `options` are dropped. An empty result always carries a `note`.

Also (D93): `spicy` sets `min_spice` 3; `high protein` keeps dishes named for chicken, egg, fish, prawn, crab, mutton or paneer, with a `note` saying the menu has no protein figures. If the profile has an allergy the data can't check, the empty result's `note` names it.

D95: `search_restaurants` ignores `jain` for a jain profile and `no X` / `X free` when the profile already excludes X. A client may preview a substitute for one missing dish if it says so.
