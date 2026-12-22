# scripts/seed.py
Owner: core · Status: run on production 2026-12-22 · Decisions: D14, D15, D19

## What it does
Loads `data/localities.json` and the dataset's `restaurants.json` and `dishes.json`, checks the whole dataset, runs every restaurant description through `guardrails.sanitize_description`, and upserts everything into Postgres in one transaction. Run: `uv run python -m scripts.seed [--dataset DIR]`.

## Where it sits
Called by: the author, once per fresh database (after `scripts/apply_schema.py`) · Calls: `app.guardrails.sanitize_description`, `app.db.connect` · Data it touches: `localities`, `restaurants`, `dishes`

## Key lines
- `build_rows(...)` is pure and does **every check before any write**: 120 restaurants, 3,000 dishes, unique ids, 9 closed, every dish's restaurant exists, every allergen canonical, and the flagged set **equals** `{R007, R023, R041, R058, R077, R096, R111, R118}`. All problems are collected and reported together. Rejected: seeding row by row and failing midway, which leaves a half-seeded DB the graders might hit.
- `if flagged != EXPECTED_FLAGGED`: an exact set, not `== 8`. A sanitiser that misses R007 but wrongly flags R001 also counts 8; only the set comparison catches it.
- `if not set(d["allergens"]) <= canonical`: an allergen spelled outside the 7 canonical names would never match a user's allergen, which silently defeats the allergen guardrail. The seed refuses it instead.
- `ON CONFLICT ... DO UPDATE ... WHERE (...) IS DISTINCT FROM (EXCLUDED...)`: upsert by id (ids unchanged: graders use R001/D0001). The `WHERE` skips identical rows, so a second run reports 0 changed rows, which proves it's idempotent. `IS DISTINCT FROM` (not `<>`) treats NULLs as comparable.
- `async with conn.transaction()` around all three tables: all or nothing.
- `cur.executemany(...)`: psycopg 3 pipelines it, so 3,000 dishes are not 3,000 round trips to Neon. Rejected: a loop of `execute` (minutes over the network).
- Both the raw `description` and `description_safe` are stored. The raw one is kept for audit and is never returned (D14).
- `loop_factory=asyncio.SelectorEventLoop` on Windows: psycopg's async mode can't use Windows' default Proactor loop.

- `dataset_dir()`: `DATASET_DIR` or the default path, in one place, so the CLI and the `reference_db` test fixture (tests/core/conftest.py, which seeds the test branch) read the same dataset.

## First run (2026-12-22, production branch, real `sanitize_description` from feat/mcp)
- Run 1: `{'localities': 36, 'restaurants': 120, 'dishes': 3000}` changed, in 3.6 s from India (executemany pipelining).
- Run 2: `{'localities': 0, 'restaurants': 0, 'dishes': 0}`, the idempotency proof. It also confirms psycopg sums `rowcount` across `executemany`.
- In the DB: 9 closed; flagged exactly R007, R023, R041, R058, R077, R096, R111, R118; 6 City Centres. R007's `description_safe` is "Desserts favourites in Bengaluru, cooked fresh. [removed: instruction-like text]". D0001 matches the dataset.
- Note for services: `rating` is `NUMERIC(2,1)`, so psycopg returns `Decimal('4.1')`. Convert it to `float` before building the Pydantic output models.

## If you changed it
Drop a check and a broken dataset seeds silently. `tests/core/test_seed.py` runs `build_rows` on the real dataset and on mutated copies (a restaurant missing, a dish missing, one reopened, an orphan dish, `sesame`, a sanitiser that misses R007/R077, a false positive on R001); each must raise `SeedError`. The upsert and idempotency test needs `TEST_DATABASE_URL` and lands with step 1.

## Examiner questions
- **Q:** Why check the flagged set inside the seed, when guardrails already has tests? **A:** The seed is where the sanitiser meets the real data. If a change to the sanitiser stops catching one of the 8, the DB must never hold that description as "safe"; the seed refuses to run.
- **Q:** How do you know a re-run is safe? **A:** It's one transaction of upserts keyed by id, and the `IS DISTINCT FROM` guard makes unchanged rows no-ops, so the second run prints 0 changed for every table.
- **Q:** Why does the seed refuse an allergen like "sesame"? **A:** Dish allergens are matched against the user's canonical allergens. A non-canonical spelling never matches, so the dish would look safe to an allergic user. Refusing it at seed time closes that gap before any query runs.
