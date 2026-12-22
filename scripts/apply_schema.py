"""Apply contracts/schema.sql to a database. Owner: core.

    uv run python -m scripts.apply_schema [--target DATABASE_URL|TEST_DATABASE_URL] [--reset]

Idempotent: if every table already exists it does nothing; if none exist it creates them all
in one transaction; a half-applied schema is refused, never patched. `--reset` (dev only)
drops every contract table first, and refuses when the database holds orders unless `--force`.
The connection string is never printed.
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


class SchemaError(Exception):
    """The target database is in a state we won't touch automatically."""


def table_names(sql: str) -> list[str]:
    """Tables in creation order, read from the frozen schema so this list can't drift from it."""
    return re.findall(r"^CREATE TABLE (\w+)", sql, flags=re.M)


async def existing_tables(conn: psycopg.AsyncConnection, names: list[str]) -> set[str]:
    rows = await conn.execute(
        "SELECT table_name FROM information_schema.tables "
        "WHERE table_schema = current_schema() AND table_name = ANY(%s)",
        (names,),
    )
    return {r["table_name"] for r in await rows.fetchall()}


async def apply(
    conn: psycopg.AsyncConnection, sql: str, *, reset: bool = False, force: bool = False
) -> str:
    """Bring the DB to the schema. Returns what happened: 'created', 'unchanged' or 'reset'."""
    names = table_names(sql)
    async with conn.transaction():  # Postgres DDL is transactional: all tables or none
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
            for name in reversed(names):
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
        return await apply(conn, SCHEMA_FILE.read_text(encoding="utf-8"), reset=reset, force=force)
    finally:
        await conn.close()


def main() -> None:
    load_dotenv()
    p = argparse.ArgumentParser(description="Apply contracts/schema.sql.")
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
