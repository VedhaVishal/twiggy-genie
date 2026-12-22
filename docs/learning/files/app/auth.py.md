# app/auth.py
Owner: core · Status: tested · Decisions: D4, D35

## What it does
Hashes and checks passwords (argon2id), issues and verifies HS256 JWTs, and turns `Authorization: Bearer <jwt>` into a `UserCtx` (diet, allergens, location, delivery label). `verify_token` is the single gate for REST (`current_user` dependency) and `/mcp`. It also holds the in-memory rate limiter for `/api/eval/token`.

## Where it sits
Called by: `app/routes/auth.py`, every authenticated REST route, `app/mcp_server.py` (T2) · Calls: `argon2`, `PyJWT`, `users JOIN localities` · Data it touches: `users` (read only)

## Key lines
- `jwt.decode(..., algorithms=["HS256"], options={"require": ["exp", "iat", "sub"]})`: the algorithm list is pinned, so an `alg: none` token or an HS512 token signed with our secret is rejected (both tested). Rejected: trusting the token header's `alg`, the classic JWT bypass.
- `str(uuid.UUID(claims["sub"]))`: a non-UUID `sub` fails as 401 before any SQL runs.
- `_unauthorized()`: one message for every failure (expired, tampered, unknown user, missing header). The caller can't tell which check failed.
- `_DUMMY_HASH` and `check_password_async(None, ...)`: login with an unknown email still runs one argon2 verify, so the response time doesn't reveal which emails have accounts. The route returns the identical 401 body (tested).
- `asyncio.to_thread(...)` around argon2: hashing takes tens of ms of CPU. On Vercel's Fluid compute one instance serves several requests at once, and a blocking hash would stall them all.
- `except (Argon2Error, InvalidHashError)`: a test found that a corrupt stored hash raises `InvalidHashError`, which is *not* an `Argon2Error`, and would have crashed login with a 500.
- `_secret()` refuses to sign or verify on Vercel with the public default secret. Otherwise, forgetting `JWT_SECRET` in Vercel would let anyone mint tokens for any user id.
- `delivery_label`: "address line, locality, city"; for eval users "City Centre, Bengaluru". It's copied onto orders (`orders.delivery_label`), so the history keeps the address used at the time.
- `RateLimiter`: a sliding 60-second window per IP, in memory. `limit = 0` turns it off and `reset()` clears it (T2's trap tests mint about 26 tokens from one address). **Cost:** it's per serverless instance, not global, so two warm instances each allow 60/min. Accepted: it only needs to stop a runaway client, a DB-backed limiter would add a write per token, and `contracts/schema.sql` is frozen.
- `client_ip`: on Vercel, `request.client` is Vercel's proxy, so the IP comes from `x-real-ip`/`x-forwarded-for`, which Vercel sets to the client's public IP. Vercel's docs (vercel.com/docs/headers/request-headers, checked 2026-12-22) say they "overwrite the `X-Forwarded-For` header and do not forward external IPs ... to prevent IP spoofing"; `x-real-ip` is documented as identical. Locally those headers are ignored because anyone could set them.

## If you changed it
Drop `algorithms=[...]` and forged tokens get in. `tests/core/test_auth_unit.py` covers expired, `alg=none`, HS512, tampered, wrong secret, missing `sub`/`exp`, a non-UUID `sub` and garbage, all with the same 401 and no DB access, plus the limiter. `tests/core/test_auth_db.py` covers the rest against the test DB.

## Examiner questions
- **Q:** How do you stop `alg: none`? **A:** `algorithms=["HS256"]` is passed to `decode`; the header is never trusted. Tested.
- **Q:** Can login reveal which emails are registered? **A:** No. Same 401 body, and an unknown email still pays for one argon2 verify against a dummy hash.
- **Q:** Is the rate limit real on serverless? **A:** Per instance. It stops a runaway loop but is not a global quota; that trade-off is recorded here.
- **Q:** No revocation? **A:** D4: expiry only. Login tokens last 12 h and eval tokens 24 h (`http_api.md`), so the exposure window is bounded.
