"""scripts/apply_schema.py. DB tests run only against TEST_DATABASE_URL and reset it.

The "--reset refuses when orders exist" guard gets its test in step 8, which brings fixtures
that can create a real order.
"""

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


@needs_test_db
async def test_reset_create_then_rerun_is_a_no_op(test_conn):
    assert await apply(test_conn, SQL, reset=True, force=True) == "reset"
    assert await existing_tables(test_conn, TABLES) == set(TABLES)
    assert await apply(test_conn, SQL) == "unchanged"


@needs_test_db
async def test_half_applied_schema_is_refused(test_conn):
    await apply(test_conn, SQL, reset=True, force=True)
    await test_conn.execute("DROP TABLE usage_daily")
    await test_conn.commit()
    with pytest.raises(SchemaError, match="usage_daily"):
        await apply(test_conn, SQL)
    assert await apply(test_conn, SQL, reset=True, force=True) == "reset"


def test_production_guard_detects_the_same_url():
    assert _same_database("postgresql://a/b", "postgresql://a/b ")
    assert not _same_database("postgresql://a/test", "postgresql://a/b")
    assert not _same_database("", "")  # unset test URL: skipped elsewhere, not "same"
