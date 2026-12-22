# scripts/apply_schema.py
Owner: core · Status: run on production 2026-12-22 (DB tests wait for TEST_DATABASE_URL) · Decisions: D5, contracts/schema.sql

## What it does
Creates every table in the frozen `contracts/schema.sql` on a chosen database. Run: `uv run python -m scripts.apply_schema [--target DATABASE_URL|TEST_DATABASE_URL] [--reset] [--force]`. Running it again is safe: if all tables exist, it does nothing.

## Where it sits
Called by: the author, once per fresh Neon database or branch; the `tests/core` DB tests (test branch only) · Calls: `app.db.connect(url)` · Data it touches: every table in the schema

## Key lines
- `table_names(sql)` reads `CREATE TABLE` names from `schema.sql`. Rejected: a hand-kept list, which would drift when the contract changes on main.
- Three states, three outcomes: all tables present → `unchanged`; none → create all; some → **refuse**. Rejected: `CREATE TABLE IF NOT EXISTS` (the frozen schema doesn't use it, and it would silently "succeed" over a half-built or outdated schema).
- `async with conn.transaction()`: Postgres DDL is transactional, so a failure halfway through `schema.sql` leaves no tables at all, never half a schema.
- `--reset` drops every contract table, in reverse order with `CASCADE`, then recreates them. It refuses when `orders` has rows unless `--force` is added, so a stray `--reset` can't wipe the live demo's orders. The table names come from our own schema file, never user input, so the f-string `DROP` is not an injection risk.
- `--target` picks which env var to use and never prints the connection string.

## First run (2026-12-22, Neon production branch, ap-southeast-1)
First run: `schema created on DATABASE_URL`; second run: `schema unchanged`. 12 tables plus the `citext` extension. Neon reports Postgres 18.7, while `schema.sql`'s header says 16; nothing in the schema depends on the difference.

## If you changed it
Make it patch a half-applied schema and the DB can end up not matching the contract with no error. `tests/core/test_apply_schema.py`: the table list read from the schema; reset → create → re-run gives `unchanged`; a dropped table is refused. These DB tests run only against `TEST_DATABASE_URL`.

## Examiner questions
- **Q:** How is this idempotent if `schema.sql` uses plain `CREATE TABLE`? **A:** It checks `information_schema` first: all present means a no-op, none means create, and anything in between is refused.
- **Q:** What stops someone resetting the production database? **A:** `--reset` must be passed explicitly, and it refuses if any order exists unless `--force` is added too. Tests only ever use `TEST_DATABASE_URL`.
