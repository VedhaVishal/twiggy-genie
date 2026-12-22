# app/main.py
Owner: core (routes); mcp mounts `/mcp`; genie adds `/api/chat` · Status: built · Decisions: D2, D5

## What it does
Creates the single FastAPI app that serves both front doors: REST under `/api` and (later) the MCP server at `/mcp`. It turns every `TwiggyError` into the contract's `{ "error": { code, message, details } }` JSON, and exposes `/api/health`, which proves the database is reachable.

## Where it sits
Called by: uvicorn locally, `api/index.py` on Vercel · Calls: `app.db.connect` · Data it touches: none (health runs `SELECT 1`)

## Key lines
- `await conn.execute("SELECT 1")` inside health: a health check that doesn't touch the DB says "the function booted", not "the app works". On serverless the DB connection is the most likely thing to break (wrong `DATABASE_URL`, Neon asleep, pooler refusing prepared statements), so health checks it. Rejected: a static `{ok: true}`.
- `db_ms = round((time.perf_counter() - start) * 1000, 1)`: the timer covers connect + query + close, i.e. what every request pays for its one connection (serverless, no pool). `perf_counter` is monotonic; `time.time()` can jump.
- `except Exception: ... status_code=503`: any DB failure means unhealthy. The body is a fixed shape with no exception text, because a psycopg error can echo the DSN (host, user). 503 lets uptime monitors and Vercel see the failure; a 200 with `ok:false` would look green.

- `@app.exception_handler(RequestValidationError)`: FastAPI's own 422 body is `{"detail": [...]}`, which doesn't match the contract's `{error: {code: "VALIDATION", ...}}`. The handler keeps only `loc` and `msg` from each pydantic error, because pydantic also includes the rejected `input`, which for signup would echo the password back (tested).

- `@app.exception_handler(Exception)`: any unhandled fault becomes the contract's `INTERNAL` envelope (500) with a fixed message, never the exception text, which could contain a connection string (tested). Without it, Starlette returns a plain-text 500 that no client can parse as a contract error.

- `mount_frontend(app, WEB_DIST)` (step 9), **the last lines of the file**: it serves T3's Vite build (`web/dist`) through FastAPI's `app.frontend("/", fallback="index.html")`, which Vercel's FastAPI preset promotes to its CDN. Before that it registers plain routes for `/api/{rest:path}`, `/mcp` and `/mcp/{rest:path}` that answer with the contract's `NOT_FOUND` envelope. So **an API or MCP client never receives index.html**, even with `Accept: text/html` (the hard rule). Real routes registered above still win, because Starlette matches in registration order. That's also why this must stay last: a route added below it would be shadowed, and `test_the_real_app_registers_the_frontend_last` fails if a merge does that. With no build present it registers only the guards and returns False; it never crashes at import. Rejected: a catch-all SPA rewrite in `vercel.json`, which broke routing on the first deploy, and `fallback="auto"`, whose behaviour depends on which files exist.

## Local run on Windows
`uv run uvicorn app.main:app --loop asyncio:SelectorEventLoop`. uvicorn 0.58 has no `selector` loop name, and its `asyncio` loop is Proactor on Windows, which psycopg async refuses. (`--reload` happens to work because the reloader's subprocess mode picks the selector loop.)

## If you changed it
Remove the DB call and health stays green while every real request fails. `tests/test_smoke.py::test_health` needs a reachable `DATABASE_URL` (it gets a 503 without one).

## Examiner questions
- **Q:** Why does health open a fresh connection instead of reusing one? **A:** There is no pool on Vercel serverless (see `app/db.py`); each request opens one connection to Neon's pooled endpoint, so health measures exactly that path.
- **Q:** Why hide the exception message? **A:** Driver errors can include the connection string. A public endpoint must not leak it.
