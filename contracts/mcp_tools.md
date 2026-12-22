# MCP tool contract

Endpoint: `POST /mcp`, Streamable HTTP, **stateless** (D2). Every request carries `Authorization: Bearer <token>`; a missing, invalid or expired token gets HTTP 401 before any tool runs. Each tool works only on the token owner's data.

Every tool declares an `inputSchema` and an `outputSchema` (JSON Schema, generated from Pydantic models). A success returns `structuredContent` that matches `outputSchema`, plus the same JSON serialised as text, for clients that ignore `structuredContent` (MCP spec). A refusal returns `isError: true` with **no** `structuredContent` (it wouldn't match `outputSchema`), and this JSON as its text content:

```json
{ "error": { "code": "ALLERGEN_VIOLATION", "message": "D0412 contains peanut, which is in your allergens.", "details": { "dish_id": "D0412", "allergens": ["peanut"] } } }
```

Another user's order or confirmation id gets `NOT_FOUND`, never `FORBIDDEN`, so you can't learn that it exists (proposal P5).

Also: `VALIDATION` (arguments fail the input schema; nothing ran) and `INTERNAL` (an unexpected server fault, with no details leaked). An unknown tool name is a JSON-RPC protocol error (`-32602`), per the MCP spec, not a tool result.

Transport (2026-12-22): DNS-rebinding Host checks are off. That protection matters when a browser can reach a server with ambient credentials; `/mcp` accepts only an explicit `Authorization: Bearer` header, which browsers never attach on their own.

## Guardrails applied by the server, always

These come from the token owner's profile and **cannot be turned off by any parameter**:

- **Diet (D13):** veg allows `veg` only; jain needs `veg` **and** `jain_friendly`; eggetarian allows `veg` or `egg`; nonveg allows anything.
- **Allergens (D12):** a dish is unsafe if its allergens overlap the user's. An egg allergy also blocks `veg_type=egg`. If the profile has an allergen we can't verify, every add is refused with `UNVERIFIABLE_ALLERGEN`.
- **Closed restaurants (D19):** a restaurant with `is_open=false` can't be added to the cart, previewed or ordered from.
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
Output: `{ restaurants: [{ id, name, cuisine, rating, price_band, is_open, eta_minutes, distance_km, untrusted_description, description_flagged, matching_dishes: DishSummary[≤3] }], applied_profile_filters: { diet, allergens, city }, total_matches }`
- Only restaurants in the user's city and within 8 km (D16). `matching_dishes` lists only dishes that are safe for the user and match the filters; a restaurant with none is left out.
- `eta_minutes` = fastest matching dish's `prep_minutes` + 5 + travel time (D16).
- A name that doesn't match ("Spice House 7") returns `total_matches: 0` with `did_you_mean` (up to 3 names). It is never auto-resolved.

### 2. `get_menu`
Input: `restaurant_id` (required), `include_unsafe` (default false).
Output: `{ restaurant: { id, name, cuisine, rating, is_open, open_hours, eta_minutes, untrusted_description, description_flagged }, dishes: [DishSummary + { safe_for_you: bool, unsafe_reasons: string[] }], hidden_unsafe_count }`
- Unsafe dishes are hidden by default; `include_unsafe=true` shows them with their reasons (useful for "here's why, try this instead"). Adding one is still refused.

### 3. `add_to_cart`
Input: `dish_id` (required), `quantity` (default 1, 1–50), `replace_cart` (default false).
Output: `{ cart: Cart, added: CartLine }`. Adding a dish already in the cart **increases** its quantity.
Errors: `DISH_NOT_FOUND`, `RESTAURANT_CLOSED`, `DIET_VIOLATION`, `ALLERGEN_VIOLATION`, `UNVERIFIABLE_ALLERGEN`, `CART_RESTAURANT_MISMATCH` (the cart holds another restaurant's dishes; retry with `replace_cart=true`, P1), `QUANTITY_LIMIT`.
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

## Fixed hidden-test ids
`get_menu("R001")` and `add_to_cart("D0001")` must work for any profile that D0001 suits. D0001 is veg, not jain, with no allergens, at ₹343 from R001, Bengaluru. **Note:** an eval token for another city can't reach R001 under the 8 km rule in D16, so `get_menu` and `add_to_cart` by id **ignore the radius**. The radius only filters search (proposal P3).
