# Contracts

Frozen on `main` before the three worktrees start. Every branch builds against these. Change them only through a reviewed commit to `main`, then merge `main` into each branch.

| File | Owned by | Used by |
|---|---|---|
| [schema.sql](schema.sql) | core | all |
| [mcp_tools.md](mcp_tools.md) | mcp | genie, evals |
| [http_api.md](http_api.md) | core (REST), genie (chat) | web UI, evals |
| [sse_events.md](sse_events.md) | genie | web UI, evals |
| [migrations/](migrations/) | core | all; additive changes applied after `schema.sql` (D42) |

## Proposals (all approved by the author on 2026-12-21; recorded as D31–D36 in docs/decisions.md)

| # | Proposal |
|---|---|
| P1 | The cart holds one restaurant at a time; adding from another gives `CART_RESTAURANT_MISMATCH` unless `replace_cart=true` |
| P2 | Add a 9th tool, `update_cart_item(dish_id, quantity)`, for "make it two", removals and swaps |
| P3 | The search radius (12.5 km, D16) filters search only; `get_menu` and `add_to_cart` by id work at any distance, so the fixed test ids R001/D0001 work for any eval city |
| P4 | Genie's code-level yes-gate in front of `place_order` |
| P5 | Another user's resources return `NOT_FOUND`, not `FORBIDDEN` |
| P6 | `SIM_SPEED=6`: a 30-minute order is delivered in about 5 real minutes, with a 60-second cancel window |
