# app/db.py
Owner: core · Status: built · Decisions: D2, D3, raw SQL with psycopg 3

## What it does
Opens one async Postgres connection per request to Neon and closes it afterwards. That's it: no ORM, no pool.

## Where it sits
`get_conn` is a FastAPI dependency; every route and MCP tool gets a connection from it and passes it to services.

## Key lines
- `prepare_threshold=None`: Neon's pooled endpoint runs PgBouncer in transaction mode, where a "prepared statement" made on one server connection may not exist on the next. Turning preparation off avoids random `prepared statement does not exist` errors.
- `connect(url=None)`: the optional `url` lets scripts and tests point at `TEST_DATABASE_URL` explicitly. Requests never pass it, so they always use `DATABASE_URL`.
- `autocommit=True`: a single statement commits by itself, and multi-statement work is explicit with `async with conn.transaction()`. Without it, a route's first `SELECT` silently opens a transaction, a later `conn.transaction()` becomes only a savepoint, and closing the connection rolls back the signup that was just written. Caught while writing signup, before it could show up as an intermittent "user vanished".
- `row_factory=dict_row`: rows come back as dicts (`row["price"]`), so SQL results map straight onto Pydantic models.
- One connection per request, no long-lived pool. **Why:** on serverless each function instance is short-lived and may be frozen between requests; a pool held across invocations goes stale. The pooler on Neon's side does the pooling.

## Measured latency (2026-12-22, from the author's machine in India to Neon Singapore)
Opening a connection: 300–400 ms (TCP + TLS + SCRAM password auth with channel binding, several round trips). Each query after that: about 50–60 ms (the first one about 100–130 ms). So connection setup, not queries, dominates a request's DB time; `/api/health` showed `db_ms` 370–510. On Vercel `sin1`, in the same region as Neon, each round trip is a few ms, so the same handshake should cost tens of ms. **Measured on the first Preview (2026-12-22, function in `sin1`): `/api/health` `db_ms` 16–37 ms over 6 calls, against 372–514 ms from India, about 15× faster.** Pinning the function next to the database (`vercel.json` `regions: ["sin1"]`) is the measured win; the connection handshake is cheap when each round trip is a few ms.

## If you changed it
Adding a client-side pool would work locally and fail unpredictably on Vercel.

## Examiner questions
- **Q:** Why raw SQL and not an ORM? **A:** The critical operations, the atomic `UPDATE … RETURNING` redeem and the allergen array overlap `allergens && $1`, are clearest as SQL. An ORM would hide exactly the lines the walkthrough asks about.
- **Q:** How do you avoid SQL injection without an ORM? **A:** Parameters are always passed separately (`%s` placeholders); user text is never formatted into the SQL string.
