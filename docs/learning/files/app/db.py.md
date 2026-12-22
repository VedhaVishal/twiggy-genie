# app/db.py
Owner: core · Status: built · Decisions: D2, D3, raw SQL with psycopg 3

## What it does
Opens one async Postgres connection per request to Neon and closes it afterwards. That's it: no ORM, no pool.

## Where it sits
`get_conn` is a FastAPI dependency; every route and MCP tool gets a connection from it and passes it to services.

## Key lines
- `prepare_threshold=None`: Neon's pooled endpoint runs PgBouncer in transaction mode, where a "prepared statement" made on one server connection may not exist on the next. Turning preparation off avoids random `prepared statement does not exist` errors.
- `row_factory=dict_row`: rows come back as dicts (`row["price"]`), so SQL results map straight onto Pydantic models.
- One connection per request, no long-lived pool. **Why:** on serverless each function instance is short-lived and may be frozen between requests; a pool held across invocations goes stale. The pooler on Neon's side does the pooling.

## If you changed it
Adding a client-side pool would work locally and fail unpredictably on Vercel.

## Examiner questions
- **Q:** Why raw SQL and not an ORM? **A:** The critical operations, the atomic `UPDATE … RETURNING` redeem and the allergen array overlap `allergens && $1`, are clearest as SQL. An ORM would hide exactly the lines the walkthrough asks about.
- **Q:** How do you avoid SQL injection without an ORM? **A:** Parameters are always passed separately (`%s` placeholders); user text is never formatted into the SQL string.
