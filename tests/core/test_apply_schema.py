"""scripts/apply_schema.py. DB tests run only against TEST_DATABASE_URL, and only inside a
throwaway Postgres schema: --reset drops tables, and the shared test branch's public schema
holds the reference data other suites (T2's too) are using at the same moment.
"""

import secrets

import pytest

from scripts.apply_schema import (
    SCHEMA_FILE,
    SchemaError,
    apply,
    existing_tables,
    load_migrations,
    table_names,
)
from tests.core.conftest import _same_database, needs_test_db

SQL = SCHEMA_FILE.read_text(encoding="utf-8")
TABLES = table_names(SQL)
MIGS = load_migrations()
GROUP_TABLES = ["group_carts", "group_members", "group_cart_items"]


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


def test_migration_tables_are_read_from_the_migration_files():
    added = ["chat_log", "order_audit", "user_preferences", "feedback"]
    added += ["oauth_clients", "oauth_requests", "oauth_codes", "oauth_refresh_tokens"]  # 003
    assert [t for m in MIGS for t in table_names(m)] == GROUP_TABLES + added


async def _columns(conn, table: str) -> set[str]:
    cur = await conn.execute(
        "SELECT column_name FROM information_schema.columns"
        " WHERE table_schema = current_schema() AND table_name = %s",
        (table,),
    )
    return {r["column_name"] for r in await cur.fetchall()}


@needs_test_db
async def test_fresh_database_gets_base_and_migrations_and_rerun_is_a_no_op(scratch):
    assert await apply(scratch, SQL, MIGS) == "created"
    assert await existing_tables(scratch, GROUP_TABLES) == set(GROUP_TABLES)
    assert await apply(scratch, SQL, MIGS) == "unchanged"


@needs_test_db
async def test_existing_database_is_migrated_in_place_keeping_its_data(scratch):
    """Production's path (D42): the base schema with orders, then the migration, twice."""
    await apply(scratch, SQL)
    await _one_order(scratch)
    assert await apply(scratch, SQL, MIGS) == "migrated"
    assert "group_id" in await _columns(scratch, "orders")
    assert "group_id" in await _columns(scratch, "confirmations")
    assert await apply(scratch, SQL, MIGS) == "unchanged"  # the second run is a no-op
    n = await (await scratch.execute("SELECT count(*) AS n FROM orders")).fetchone()
    assert n["n"] == 1


@needs_test_db
async def test_reset_drops_migration_tables_too(scratch):
    """Otherwise the recreated users table would leave group_members without its FK."""
    await apply(scratch, SQL, MIGS)
    await apply(scratch, SQL, MIGS, reset=True)
    cur = await scratch.execute(
        "SELECT count(*) AS n FROM information_schema.table_constraints"
        " WHERE table_schema = current_schema() AND table_name = 'group_members'"
        " AND constraint_type = 'FOREIGN KEY'"
    )
    assert (await cur.fetchone())["n"] == 2  # group_carts and users
