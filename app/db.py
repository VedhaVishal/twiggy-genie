"""Postgres access with raw SQL over async psycopg 3. Owner: core.

Serverless: open a connection per request against Neon's pooled endpoint; no long-lived pool.
"""

from collections.abc import AsyncIterator, Awaitable, Callable

import psycopg
from psycopg.rows import dict_row

from app.config import settings

CONNECT_TIMEOUT_S = 10


async def connect(url: str | None = None) -> psycopg.AsyncConnection:
    """Open one connection; `url` overrides DATABASE_URL (scripts and tests use the test DB)."""
    # prepare_threshold=None: prepared statements break behind a transaction-mode pooler.
    # autocommit=True: a lone statement commits by itself, and multi-statement work is
    # explicit (`async with conn.transaction()`). Without it, the first SELECT opens an implicit
    # transaction, a later conn.transaction() becomes a mere savepoint, and closing the
    # connection silently rolls the writes back.
    return await psycopg.AsyncConnection.connect(
        url or settings.database_url,
        row_factory=dict_row,
        prepare_threshold=None,
        autocommit=True,
        # Seconds; a dead database fails the request instead of hanging it. A statement timeout
        # can't be set here: Neon's pooler rejects it as a startup option (set it on the role).
        connect_timeout=CONNECT_TIMEOUT_S,
    )


async def get_conn() -> AsyncIterator[psycopg.AsyncConnection]:
    """FastAPI dependency: one connection per request, closed afterwards."""
    conn = await connect()
    try:
        yield conn
    finally:
        await conn.close()


Connector = Callable[[], Awaitable[psycopg.AsyncConnection]]


def get_connector() -> Connector:
    """FastAPI dependency for a stream that outlives its request (SSE) and opens its own
    connection. A dependency, not a direct connect() call, so tests can point it at the test
    DB the same way they override get_conn."""
    return connect
