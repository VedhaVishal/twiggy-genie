"""Shared test-DB wiring for tests/core (T2 copies this pattern).

DB tests run only against TEST_DATABASE_URL, never DATABASE_URL:
- `needs_test_db` skips a test cleanly when TEST_DATABASE_URL is unset;
- `test_conn` refuses to run if TEST_DATABASE_URL equals DATABASE_URL (the production guard).
"""

import os

import pytest
from dotenv import load_dotenv

from app import db

load_dotenv()
TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "")

needs_test_db = pytest.mark.skipif(not TEST_DATABASE_URL, reason="TEST_DATABASE_URL not set")


def _same_database(a: str, b: str) -> bool:
    return bool(a) and a.strip() == b.strip()


@pytest.fixture
async def test_conn():
    """One connection to the test database, closed after the test."""
    if not TEST_DATABASE_URL:
        pytest.skip("TEST_DATABASE_URL not set")
    if _same_database(TEST_DATABASE_URL, os.environ.get("DATABASE_URL", "")):
        pytest.fail("TEST_DATABASE_URL equals DATABASE_URL: refusing to run tests on production")
    conn = await db.connect(TEST_DATABASE_URL)
    try:
        yield conn
    finally:
        await conn.close()
