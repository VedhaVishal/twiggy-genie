"""DB wiring for Genie's SQL tests (same pattern as tests/core/conftest.py).

These run only against TEST_DATABASE_URL, never DATABASE_URL, and skip cleanly without it.
"""

import asyncio
import os

import pytest
from dotenv import load_dotenv

from app import db

load_dotenv()
TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "")


def _guard() -> None:
    if not TEST_DATABASE_URL:
        pytest.skip("TEST_DATABASE_URL not set")
    if TEST_DATABASE_URL.strip() == os.environ.get("DATABASE_URL", "").strip():
        pytest.fail("TEST_DATABASE_URL equals DATABASE_URL: refusing to run tests on production")


@pytest.fixture(scope="session")
def genie_db() -> str:
    """The test DB with the schema applied (idempotent)."""
    _guard()
    from scripts import apply_schema

    async def setup() -> None:
        conn = await db.connect(TEST_DATABASE_URL)
        try:
            sql = apply_schema.SCHEMA_FILE.read_text(encoding="utf-8")
            await apply_schema.apply(conn, sql, apply_schema.load_migrations())
        finally:
            await conn.close()

    asyncio.run(setup())
    return TEST_DATABASE_URL


@pytest.fixture
async def conn(genie_db):
    c = await db.connect(genie_db)
    try:
        yield c
    finally:
        await c.close()


@pytest.fixture
async def user_id(conn):
    """A throwaway eval-style user on any existing locality; removed afterwards."""
    cur = await conn.execute("SELECT id, city FROM localities LIMIT 1")
    loc = await cur.fetchone()
    if loc is None:
        pytest.skip("no localities in the test DB (run scripts/seed.py first)")
    cur = await conn.execute(
        "INSERT INTO users (diet, city, locality_id, is_eval) VALUES ('veg', %s, %s, true) "
        "RETURNING id::text",
        (loc["city"], loc["id"]),
    )
    uid = (await cur.fetchone())["id"]
    try:
        yield uid
    finally:
        await conn.execute("DELETE FROM users WHERE id = %s::uuid", (uid,))
        await conn.execute("DELETE FROM usage_daily WHERE scope = %s", (uid,))
