# T1: core (Commerce API, auth, data, deploy)

Read first: `docs/decisions.md`, `contracts/schema.sql`, `contracts/http_api.md`, `contracts/mcp_tools.md`, `docs/build/README.md`.

## You own
`app/config.py`, `app/db.py`, `app/geo.py`, `app/auth.py`, `app/errors.py`, `app/services.py` (except the AUTHOR-WRITTEN functions), `app/main.py`, `app/routes/` (except `chat.py`), `scripts/`, `data/localities.json`, `vercel.json`, `api/`, `tests/core/`, `.env.example`.

## Build, in order (one commit each, reviewed)
0. **De-risk the deploy first.** Get the skeleton live on Vercel today: `api/index.py` exposing `app.main:app`, a `vercel.json` routing `/api/*` (and later `/mcp`) to it, `GET /api/health` answering on the public URL, and `DATABASE_URL` reaching Neon (`SELECT 1`). Record the Python version Vercel supports in D5. Unknown platform problems should surface on day 1, not day 5.
1. `scripts/apply_schema.py`: applies `contracts/schema.sql` to `DATABASE_URL`; idempotent (drop and recreate in dev only, behind a `--reset` flag).
2. `data/localities.json`: about 5 named localities per city inside the dataset's lat/lng box, plus **"City Centre"** (the centroid of that city's restaurants).
3. `scripts/seed.py`: loads restaurants and dishes from `DATASET_DIR` with ids unchanged, and fills `description_safe` and `description_flagged` using `app.guardrails.sanitize_description`. Assert 120 restaurants, 3,000 dishes, 9 closed, all 8 injected descriptions flagged.
4. `geo.py` + tests: haversine, ETA (D16), with hand-checked numbers.
5. `auth.py` + routes: signup, login, `/api/me`, `/api/localities`, **`POST /api/eval/token`** (exactly as in `contracts/http_api.md`; synonym mapping via `normalize_allergens`), and a 60/min per-IP rate limit.
6. `services.py`: search (city + 8 km + profile guardrails + filters + `did_you_mean`; D33: by-id calls ignore the radius), menu, cart (D31 single restaurant, `replace_cart`), preview (cart hash D7, ₹2,000 / over-budget reasons D9–D10, `max_total` D11, 10-minute expiry), place (the exact check order in `mcp_tools.md`; calls `redeem_confirmation`), track, cancel (atomic, D18).
7. REST routes mirroring the services (the table in `http_api.md`); `/api/health` with `SELECT 1`.
8. Tests in `tests/core/`, which need a test DB (`TEST_DATABASE_URL`, a Neon branch). Required: per-user isolation (user B can't see A's cart or orders → NOT_FOUND), closed restaurant refused at add, preview and place, a cart change voids the confirmation, a double `place_order` gives exactly one order, and cancel is blocked after ACCEPTED.
9. Vercel: `api/index.py` exposing the FastAPI app, `vercel.json` routing `/api/*` and `/mcp` to it and everything else to `web/dist`. Check which Python version Vercel supports and record it in D5.

## Done when
A fresh Neon database plus `apply_schema` + `seed` gives a working REST API; all `tests/core` pass; `curl /api/eval/token` returns a token.
