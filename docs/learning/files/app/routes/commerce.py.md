# app/routes/commerce.py
Owner: core · Status: tested · Decisions: D1, D2, D35

## What it does
The REST side of the commerce API (`contracts/http_api.md`, M2): search, menu, cart, preview, place, list, track, cancel. Each route checks the bearer token, parses the query or body into the same Pydantic input model the MCP tool uses, calls the service, and returns the service's output model.

## Where it sits
Called by: the web app (T3), tests · Calls: `app.services`, `app.auth.current_user`, `db.get_conn` · Data it touches: only through services

## Key lines
- Every handler is one call into `services`, so a guardrail can't exist on one front door and be missing on the other. Rejected: any check in a route, which `/mcp` would silently skip.
- `q: Annotated[m.SearchInput, Query()]`: the query string is validated by the **same** model as the MCP `search_restaurants` input (`limit` ≤ 20, `max_price` > 0, …), so the bounds live in `app/models.py` once.
- `PATCH /api/cart/items/{dish_id}` builds `UpdateCartItemInput` inside the handler (the path gives `dish_id`, the body gives `quantity`). A bad quantity raises pydantic's `ValidationError` there, which is converted to `RequestValidationError` → 422 `VALIDATION`. Rejected: a global `ValidationError` handler, which would also turn *our* bugs (a response model that fails to build) into a 422 that blames the client instead of a 500.
- `POST /api/orders/preview` takes an optional body: `{}` or no body means "no `max_total`".
- `GET /api/orders` → `list[OrderSummary]` (`{order_id, restaurant_name, status, total, eta_minutes, placed_at, cancelled_at}`), newest first, at most 50, with status computed (D17). The shape is in `http_api.md` (a709d61). `OrderSummary` is defined in this file, not in the frozen `app/models.py`: as a response model it is documented in OpenAPI, and a missing or wrong field fails the route test instead of shipping silently.
- Status codes come from `TwiggyError` (`app/errors.py`): 401 auth, 404 for the not-found codes, 422 validation, 429 rate limit, 409 for every business refusal, 500 `INTERNAL`.

## If you changed it
Add a rule here and REST and MCP drift apart. `tests/core/test_routes_db.py`: all 10 commerce routes return 401 without a token; search query parsing and a 422 on `limit=99`; menu and a 404; the full flow (add → "make it two" → `max_total` refusal → preview → place → a reused id is 409 → list → track → cancel); PATCH bounds 422 and `NOT_IN_CART` 404; an allergen refusal is 409; another user's order is 404 and their list is empty.

## Examiner questions
- **Q:** Where are the guardrails in the REST layer? **A:** Nowhere, on purpose. Routes only adapt HTTP to the service call; the guardrails run inside `services`, which `/mcp` calls too.
- **Q:** Why 409 for refusals? **A:** The request was understood and well-formed, but it conflicts with a rule (allergen, budget, closed). 500 would mean we broke; 422 would mean the input was malformed.
