"""Shared test-DB wiring for tests/core (T2 copies this pattern).

DB tests run only against TEST_DATABASE_URL, never DATABASE_URL:
- `needs_test_db` skips a test cleanly when TEST_DATABASE_URL is unset;
- `test_conn` refuses to run if TEST_DATABASE_URL equals DATABASE_URL (the production guard).
"""

import asyncio
import os

import httpx
import pytest
from dotenv import load_dotenv

from app import auth, db, guardrails
from app.main import app

load_dotenv()
TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "")

needs_test_db = pytest.mark.skipif(not TEST_DATABASE_URL, reason="TEST_DATABASE_URL not set")


def _same_database(a: str, b: str) -> bool:
    return bool(a) and a.strip() == b.strip()


@pytest.fixture
async def test_conn():
    """One connection to the test database, closed after the test."""
    _guard()
    conn = await db.connect(TEST_DATABASE_URL)
    try:
        yield conn
    finally:
        await conn.close()


def _guard() -> None:
    if not TEST_DATABASE_URL:
        pytest.skip("TEST_DATABASE_URL not set")
    if _same_database(TEST_DATABASE_URL, os.environ.get("DATABASE_URL", "")):
        pytest.fail("TEST_DATABASE_URL equals DATABASE_URL: refusing to run tests on production")


@pytest.fixture(scope="session")
def reference_db() -> str:
    """The test DB with the schema and the dataset's reference rows (localities, restaurants,
    dishes). Both steps are idempotent, so this is cheap after the first run. Tests create
    their own users, carts and orders on top."""
    _guard()
    from scripts import apply_schema, seed

    async def setup() -> None:
        conn = await db.connect(TEST_DATABASE_URL)
        try:
            sql = apply_schema.SCHEMA_FILE.read_text(encoding="utf-8")
            await apply_schema.apply(conn, sql, apply_schema.load_migrations())
            rows = seed.build_rows(
                seed.load_json(seed.LOCALITIES_FILE),
                seed.load_json(seed.dataset_dir() / "restaurants.json"),
                seed.load_json(seed.dataset_dir() / "dishes.json"),
                guardrails.sanitize_description,
            )
            await seed.write(conn, *rows)
        finally:
            await conn.close()

    try:
        asyncio.run(setup())  # tests/conftest.py already set the selector loop on Windows
    except seed.SeedError as e:
        pytest.skip(f"reference data unavailable: {e}")
    return TEST_DATABASE_URL


@pytest.fixture
async def api(reference_db):
    """An httpx client on the ASGI app, with every request's connection on the test DB and
    the eval-token rate limiter off (tests mint many tokens from one client address)."""

    async def test_db_conn():
        conn = await db.connect(reference_db)
        try:
            yield conn
        finally:
            await conn.close()

    app.dependency_overrides[db.get_conn] = test_db_conn
    app.dependency_overrides[db.get_connector] = lambda: lambda: db.connect(reference_db)
    limit = auth.eval_token_limiter.limit
    auth.eval_token_limiter.limit = 0
    auth.eval_token_limiter.reset()
    try:
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            yield client
    finally:
        app.dependency_overrides.pop(db.get_conn, None)
        app.dependency_overrides.pop(db.get_connector, None)
        auth.eval_token_limiter.limit = limit
        auth.eval_token_limiter.reset()
