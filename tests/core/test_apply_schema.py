"""scripts/apply_schema.py. DB tests run only against TEST_DATABASE_URL, and only inside a
throwaway Postgres schema: --reset drops tables, and the shared test branch's public schema
holds the reference data other suites (T2's too) are using at the same moment.
"""

import secrets

import pytest

from scripts.apply_schema import SCHEMA_FILE, SchemaError, apply, existing_tables, table_names
from tests.core.conftest import _same_database, needs_test_db

SQL = SCHEMA_FILE.read_text(encoding="utf-8")
TABLES = table_names(SQL)


def test_table_names_read_from_the_frozen_schema():
    assert TABLES == [
        "localities", "restaurants", "dishes", "users", "carts", "cart_items",
        "confirmations", "orders", "order_items", "conversations", "messages", "usage_daily",
    ]  # fmt: skip


@pytest.fixture
async def scratch(test_conn):
    """A fresh, empty schema first on the search_path; dropped afterwards. `public` stays on
    the path only so the citext type (installed there) resolves."""
    name = "t_apply_" + secrets.token_hex(4)
    await test_conn.execute(f"CREATE SCHEMA {name}")
    await test_conn.execute(f"SET search_path TO {name}, public")
    try:
        yield test_conn
    finally:
        await test_conn.execute("SET search_path TO public")
        await test_conn.execute(f"DROP SCHEMA {name} CASCADE")


@needs_test_db
async def test_create_then_rerun_is_a_no_op(scratch):
    assert await existing_tables(scratch, TABLES) == set()
    assert await apply(scratch, SQL) == "created"
    assert await existing_tables(scratch, TABLES) == set(TABLES)
    assert await apply(scratch, SQL) == "unchanged"


@needs_test_db
async def test_half_applied_schema_is_refused(scratch):
    await apply(scratch, SQL)
    await scratch.execute("DROP TABLE usage_daily")
    with pytest.raises(SchemaError, match="usage_daily"):
        await apply(scratch, SQL)
    assert await apply(scratch, SQL, reset=True) == "reset"


async def _one_order(conn) -> None:
    await conn.execute(
        """
        INSERT INTO localities (city, name, lat, lng) VALUES ('Pune', 'City Centre', 18.5, 73.8);
        INSERT INTO restaurants (id, name, city, cuisine, description, description_safe, lat,
            lng, rating, open_hours, is_open, price_band)
          VALUES ('R001', 'x', 'Pune', 'x', 'x', 'x', 18.5, 73.8, 4.0, '10:00-23:00', true, 1);
        INSERT INTO users (id, diet, city, locality_id)
          SELECT '00000000-0000-4000-8000-000000000001', 'veg', 'Pune', id FROM localities;
        INSERT INTO confirmations (id, user_id, cart_hash, total, requires_high_value_ack,
            expires_at)
          VALUES ('cnf_t', '00000000-0000-4000-8000-000000000001', 'h', 100, false, now());
        INSERT INTO orders (id, user_id, restaurant_id, confirmation_id, total, prep_minutes,
            eta_minutes, delivery_lat, delivery_lng, delivery_label)
          VALUES ('ord_t', '00000000-0000-4000-8000-000000000001', 'R001', 'cnf_t', 100, 10,
            20, 18.5, 73.8, 'City Centre, Pune');
        """
    )


@needs_test_db
async def test_reset_refuses_when_orders_exist_unless_forced(scratch):
    await apply(scratch, SQL)
    await _one_order(scratch)
    with pytest.raises(SchemaError, match="has orders"):
        await apply(scratch, SQL, reset=True)
    assert await existing_tables(scratch, TABLES) == set(TABLES)  # nothing was dropped
    assert await apply(scratch, SQL, reset=True, force=True) == "reset"
    n = await (await scratch.execute("SELECT count(*) AS n FROM orders")).fetchone()
    assert n["n"] == 0


def test_production_guard_detects_the_same_url():
    assert _same_database("postgresql://a/b", "postgresql://a/b ")
    assert not _same_database("postgresql://a/test", "postgresql://a/b")
    assert not _same_database("", "")  # unset test URL: skipped elsewhere, not "same"


@needs_test_db
async def test_reset_never_drops_a_table_outside_the_current_schema(scratch):
    """Regression: reset once dropped public.usage_daily when the scratch copy was missing."""
    await apply(scratch, SQL)
    await scratch.execute("DROP TABLE usage_daily")  # now only public has one
    await apply(scratch, SQL, reset=True)
    public = await (
        await scratch.execute(
            "SELECT 1 FROM information_schema.tables"
            " WHERE table_schema = 'public' AND table_name = 'usage_daily'"
        )
    ).fetchone()
    assert public is not None
