"""Apply contracts/schema.sql, then contracts/migrations/*.sql, to a database. Owner: core.

    uv run python -m scripts.apply_schema [--target DATABASE_URL|TEST_DATABASE_URL] [--reset]

Idempotent: if none of the base tables exist it creates them; if all exist it leaves them; a
half-applied base schema is refused, never patched. Then every migration runs in name order;
each is additive and idempotent (D42), so a re-run changes nothing and reports "unchanged".
All of it is one transaction. `--reset` (dev only) drops every contract table first, and
refuses when the database holds orders unless `--force`. The connection string is never printed.
"""

import argparse
import asyncio
import os
import re
import sys
from pathlib import Path

import psycopg
from dotenv import load_dotenv

from app import db

SCHEMA_FILE = Path(__file__).resolve().parents[1] / "contracts" / "schema.sql"
MIGRATIONS_DIR = SCHEMA_FILE.parent / "migrations"


class SchemaError(Exception):
    """The target database is in a state we won't touch automatically."""


def table_names(sql: str) -> list[str]:
    """Tables in creation order, read from the frozen schema so this list can't drift from it."""
    return re.findall(r"^CREATE TABLE (?:IF NOT EXISTS )?(\w+)", sql, flags=re.M)


def load_migrations() -> list[str]:
    """Migration SQL in file-name order (001_..., 002_...)."""
    return [f.read_text(encoding="utf-8") for f in sorted(MIGRATIONS_DIR.glob("*.sql"))]


async def fingerprint(conn: psycopg.AsyncConnection) -> list[tuple]:
    """Columns, indexes and constraints of the current schema: equal before and after a
    migration run means the run changed nothing."""
    cur = await conn.execute(
        """
        SELECT 'c', table_name, column_name || ':' || data_type || ':' || is_nullable
          FROM information_schema.columns WHERE table_schema = current_schema()
        UNION ALL
        SELECT 'i', tablename, indexname FROM pg_indexes WHERE schemaname = current_schema()
        UNION ALL
        SELECT 'k', table_name, constraint_name FROM information_schema.table_constraints
         WHERE table_schema = current_schema()
        ORDER BY 1, 2, 3
        """
    )
    return [tuple(r.values()) for r in await cur.fetchall()]


async def existing_tables(conn: psycopg.AsyncConnection, names: list[str]) -> set[str]:
    rows = await conn.execute(
        "SELECT table_name FROM information_schema.tables "
        "WHERE table_schema = current_schema() AND table_name = ANY(%s)",
        (names,),
    )
    return {r["table_name"] for r in await rows.fetchall()}


async def apply(
    conn: psycopg.AsyncConnection,
    sql: str,
    migrations: list[str] | tuple[str, ...] = (),
    *,
    reset: bool = False,
    force: bool = False,
) -> str:
    """Bring the DB to the schema plus migrations. Returns what happened: 'created',
    'unchanged', 'migrated' (base present, a migration changed something) or 'reset'."""
    async with conn.transaction():  # Postgres DDL is transactional: all of it or none
        result = await _apply_base(conn, sql, migrations, reset=reset, force=force)
        before = await fingerprint(conn)
        for m in migrations:
            await conn.execute(m)
        if result == "unchanged" and await fingerprint(conn) != before:
            result = "migrated"
        return result


async def _apply_base(
    conn: psycopg.AsyncConnection, sql: str, migrations, *, reset: bool, force: bool
) -> str:
    names = table_names(sql)
    present = await existing_tables(conn, names)
    if reset and present:
        if "orders" in present and not force:
            cur = await conn.execute(
                "SELECT count(*) AS n FROM orders"  # present, so current_schema()'s own
            )
            if (await cur.fetchone())["n"] > 0:
                raise SchemaError("refusing --reset: the database has orders (add --force)")
        # Schema-qualified: an unqualified name missing from this schema would resolve to
        # the next schema on the search_path and drop a table there. Identifiers come from
        # schema.sql and the server, never from input. Reverse order, CASCADE for the FKs.
        schema = (await (await conn.execute("SELECT current_schema() AS s")).fetchone())["s"]
        # Migration tables first: dropping a base table CASCADE removes only their FKs,
        # and a recreated base would leave them orphaned.
        added = [t for m in migrations for t in table_names(m)]
        for name in [*reversed(added), *reversed(names)]:
            await conn.execute(f'DROP TABLE IF EXISTS "{schema}".{name} CASCADE')
        present = set()
    if present == set(names):
        return "unchanged"
    if present:
        missing = sorted(set(names) - present)
        raise SchemaError(f"schema half-applied, missing {missing}; rerun with --reset (dev)")
    await conn.execute(sql)  # no parameters, so psycopg sends all statements in one go
    return "reset" if reset else "created"


async def run(url: str, reset: bool, force: bool) -> str:
    conn = await db.connect(url)
    try:
        sql = SCHEMA_FILE.read_text(encoding="utf-8")
        return await apply(conn, sql, load_migrations(), reset=reset, force=force)
    finally:
        await conn.close()


def main() -> None:
    load_dotenv()
    p = argparse.ArgumentParser(description="Apply contracts/schema.sql and migrations.")
    p.add_argument(
        "--target", default="DATABASE_URL", choices=["DATABASE_URL", "TEST_DATABASE_URL"]
    )
    p.add_argument("--reset", action="store_true", help="dev only: drop and recreate all tables")
    p.add_argument("--force", action="store_true", help="allow --reset when orders exist")
    args = p.parse_args()
    url = os.environ.get(args.target, "")
    if not url:
        sys.exit(f"{args.target} is not set")
    # psycopg async can't run on Windows' default Proactor loop; Linux (Vercel) is unaffected.
    loop_factory = asyncio.SelectorEventLoop if sys.platform == "win32" else None
    try:
        result = asyncio.run(run(url, args.reset, args.force), loop_factory=loop_factory)
    except SchemaError as e:
        sys.exit(str(e))
    print(f"schema {result} on {args.target}")


if __name__ == "__main__":
    main()
