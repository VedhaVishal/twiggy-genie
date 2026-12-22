# app/routes/auth.py
Owner: core · Status: tested · Decisions: D4, D12, D15

## What it does
The REST endpoints for accounts and location: `POST /api/eval/token` (graders), `POST /api/auth/signup`, `POST /api/auth/login`, `GET`/`PUT /api/me`, `GET /api/localities`. Each one validates its input, maps allergens through the D12 synonyms, and returns the contract's shapes.

## Where it sits
Called by: graders (eval token), the web app, T2's trap tests · Calls: `app.auth`, `app.guardrails.normalize_allergens`, `db.get_conn` · Data it touches: `users` (insert/update), `localities` (read)

## Key lines
- `canonical_city()`: "bengaluru " is stored as "Bengaluru". The contract matches cities case-insensitively, but later lookups (`City Centre` by `(city, name)`, the search filter on `restaurants.city`) compare exactly, so only the canonical spelling is stored.
- Eval token `INSERT ... SELECT ... FROM localities WHERE city = %s AND name = 'City Centre'`: one statement creates the user at the City Centre. If no row comes back, the localities aren't seeded, which is a server fault (`INTERNAL`), not the caller's.
- `budget: int | None = Field(None, gt=0)`: rejected at the edge as 422. Otherwise it would hit the schema's `CHECK (default_budget > 0)` and come back as a raw 500.
- `ON CONFLICT (email) DO NOTHING RETURNING id` → `EMAIL_TAKEN` (409). The `citext` column makes "A@x.com" and "a@x.com" the same row; emails are also lower-cased on input.
- `_check_locality()`: signup and `PUT /me` refuse a locality from another city. A Mumbai user placed in Koramangala would break the 8 km radius and every ETA.
- `PUT /me` builds `SET col = %(col)s` from `ProfileIn`'s fixed field names only (pydantic drops unknown keys), so the f-string can't be steered by the request body. Values are always parameters.
- `USER_SQL` never selects `password_hash`.

## If you changed it
Store the city as typed and eval users get no City Centre, so searches return nothing. `tests/core/test_auth_db.py` covers: the eval-token contract (keys, canonical city, City Centre, D12 synonyms, no hash), optional fields, the limiter tripping and resetting, signup/login with mixed-case email, duplicate email, identical 401s, cross-city locality, a deleted user's token, profile updates and nulls, and localities.

## Examiner questions
- **Q:** What happens with `{"allergens": ["nuts", "sesame"]}`? **A:** `nuts` becomes `peanut` + `tree_nut`; `sesame` can't be verified against the dataset, so it's returned in `unverifiable_allergens`, stored, and blocks every add (fail closed, D12).
- **Q:** Why does eval-token need its own rate limit? **A:** It's public and creates a DB row per call. 60/min per IP stops a script from filling the users table.
