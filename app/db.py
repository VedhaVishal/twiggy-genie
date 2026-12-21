"""Postgres access with raw SQL over async psycopg 3. Owner: core.

Serverless: open a connection per request against Neon's pooled endpoint; no long-lived pool.
"""

from collections.abc import AsyncIterator

import psycopg
from psycopg.rows import dict_row

from app.config import settings


async def connect() -> psycopg.AsyncConnection:
    # prepare_threshold=None: prepared statements break behind a transaction-mode pooler.
    return await psycopg.AsyncConnection.connect(
        settings.database_url, row_factory=dict_row, prepare_threshold=None
    )


async def get_conn() -> AsyncIterator[psycopg.AsyncConnection]:
    """FastAPI dependency: one connection per request, closed afterwards."""
    conn = await connect()
    try:
        yield conn
    finally:
        await conn.close()
