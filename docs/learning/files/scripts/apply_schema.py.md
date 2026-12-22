# scripts/apply_schema.py
Owner: core · Status: base run on production 2026-12-22, migration 001 run on the test DB; DB tests run on the test branch inside a throwaway schema · Decisions: D5, contracts/schema.sql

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

## Migrations (D42, 2026-12-22)
Production already had every base table, so adding the group-order tables to `schema.sql` would have made it "half-applied" and refused. Instead new DDL lives in `contracts/migrations/NNN_*.sql`, written additively and idempotently (`CREATE TABLE IF NOT EXISTS`, `ADD COLUMN IF NOT EXISTS`, nullable columns). After the base step, `apply` runs every migration in name order, in the same transaction.
- `fingerprint(conn)`: the current schema's columns, indexes and constraints. Equal before and after the migrations means `unchanged`; different means `migrated`. So "the second run is a no-op" is checked, not assumed.
- `--reset` drops the migration tables first. Dropping `users ... CASCADE` removes only the foreign keys pointing at it, so without this a reset would recreate the base and leave `group_members` with no FK to `users` (`test_reset_drops_migration_tables_too`).
- Test DB: `migrated`, then `unchanged`. Production: not yet run (needs the author: `uv run python -m scripts.apply_schema`, twice).

## If you changed it
Make it patch a half-applied schema and the DB can end up not matching the contract with no error. `tests/core/test_apply_schema.py`: the table list read from the schema; reset → create → re-run gives `unchanged`; a dropped table is refused. These DB tests run only against `TEST_DATABASE_URL`.

## A test that found a real bug (2026-12-22)
Writing the deferred "--reset refuses when orders exist" test meant running `--reset` inside a throwaway schema (`t_apply_<hex>`, first on the `search_path`). The half-applied test drops `usage_daily` from that schema, then resets. The reset ran `DROP TABLE IF EXISTS usage_daily CASCADE` **unqualified**, so Postgres resolved the name through the `search_path` to the next schema that had one, `public`, and dropped the shared test branch's real `usage_daily`. Production was never touched; the table was recreated from `schema.sql`.
- Fix: every drop is `DROP TABLE IF EXISTS "<current_schema()>".<table>`, and `existing_tables` reads `current_schema()` instead of a hard-coded `'public'`.
- Regression test: `test_reset_never_drops_a_table_outside_the_current_schema`.
- Side fix: the DB tests had been resetting the shared test branch's `public` schema on every run, which would break T2's suite running at the same time. They now run only in the throwaway schema.

## Examiner questions
- **Q:** Tell me about a bug your tests found. **A:** `apply_schema --reset` dropped tables by bare name; when a table was missing from the target schema, the name resolved through `search_path` to another schema and dropped the wrong table. A test running in a scratch schema exposed it. Fix: schema-qualified drops, plus a regression test.
- **Q:** How is this idempotent if `schema.sql` uses plain `CREATE TABLE`? **A:** It checks `information_schema` first: all present means a no-op, none means create, and anything in between is refused.
- **Q:** What stops someone resetting the production database? **A:** `--reset` must be passed explicitly, and it refuses if any order exists unless `--force` is added too. Tests only ever use `TEST_DATABASE_URL`.
