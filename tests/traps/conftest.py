"""Trap-test harness: real MCP client -> /mcp -> real services -> test database.

These tests mirror the hidden graders (north-star criteria 2-5). They switch themselves on
once core's services, auth and the AUTHOR-WRITTEN functions exist and TEST_DATABASE_URL
points at a database with the schema applied and the dataset seeded. Until then every test
here is skipped with the reason.
"""

import asyncio
import json
import os
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path

import httpx2
import psycopg
import psycopg.conninfo
import pytest
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from app import auth, db, guardrails, services
from app import models as m
from app.config import settings

ROOT = Path(__file__).resolve().parents[2]


def _env(name: str) -> str:
    url = os.environ.get(name, "")
    if not url and (ROOT / ".env").exists():
        from dotenv import dotenv_values

        url = dotenv_values(ROOT / ".env").get(name) or ""
    return url


TEST_DB = _env("TEST_DATABASE_URL")
PROD_DB = _env("DATABASE_URL")
CITIES = ("Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune")


def _target(url: str) -> tuple[str | None, str | None]:
    info = psycopg.conninfo.conninfo_to_dict(url)
    return info.get("host"), info.get("dbname")


def _raises_not_implemented(fn, *args) -> bool:
    try:
        result = fn(*args)
        if asyncio.iscoroutine(result):
            asyncio.run(result)
    except NotImplementedError:
        return True
    except Exception:
        return False  # implemented; it just didn't like our dummy arguments
    return False


def _missing() -> list[str]:
    dish = m.Dish(
        id="D0", restaurant_id="R0", name="x", veg_type="veg", jain_friendly=True,
        spice_level=1, allergens=[], price=1, prep_minutes=1, rating=1.0,
    )  # fmt: skip
    checks = {
        "guardrails.diet_allows": (guardrails.diet_allows, "veg", dish),
        "auth.issue_token": (auth.issue_token, "u", 1),
        "auth.verify_token": (auth.verify_token, None, "t"),
        "services.redeem_confirmation": (services.redeem_confirmation, None, "u", "c"),
        "services.view_cart": (services.view_cart, None, None),
    }
    for name in ("search_restaurants", "get_menu", "add_to_cart", "update_cart_item",
                 "preview_order", "place_order", "track_order"):  # fmt: skip
        checks[f"services.{name}"] = (getattr(services, name), None, None, None)
    missing = [name for name, (fn, *args) in checks.items() if _raises_not_implemented(fn, *args)]
    from app.main import app

    if "/api/eval/token" not in {getattr(r, "path", None) for r in app.router.routes}:
        missing.append("route POST /api/eval/token")
    return missing


def _seeded() -> bool:
    """Everything the traps rely on: the dataset, and a City Centre for every city."""
    try:
        with psycopg.connect(TEST_DB, connect_timeout=10) as conn:
            dishes = conn.execute("SELECT count(*) FROM dishes").fetchone()[0]
            restaurants = conn.execute("SELECT count(*) FROM restaurants").fetchone()[0]
            centres = conn.execute(
                "SELECT count(DISTINCT city) FROM localities "
                "WHERE name = 'City Centre' AND city = ANY(%s)",
                (list(CITIES),),
            ).fetchone()[0]
        return (dishes, restaurants, centres) == (3000, 120, len(CITIES))
    except Exception:
        return False


def _skip_reason() -> str | None:
    if not TEST_DB:
        return "TEST_DATABASE_URL is not set"
    if PROD_DB and (TEST_DB == PROD_DB or _target(TEST_DB) == _target(PROD_DB)):
        return "TEST_DATABASE_URL points at the same database as DATABASE_URL; refusing"
    missing = _missing()
    if missing:
        return "not implemented yet: " + ", ".join(missing)
    if not _seeded():
        return "test DB unreachable or not seeded (run apply_schema + seed against it)"
    return None


def pytest_collection_modifyitems(config, items):
    traps = [i for i in items if Path(str(i.fspath)).parent == Path(__file__).parent]
    if not traps:
        return
    reason = _skip_reason()
    if reason:
        for item in traps:
            item.add_marker(pytest.mark.skip(reason=f"trap tests off: {reason}"))


# --- fixtures and helpers ---------------------------------------------------------------


@pytest.fixture(autouse=True)
async def _use_test_db(monkeypatch):
    # settings is a frozen dataclass read at import; point db.connect at the test DB.
    monkeypatch.setattr(db, "settings", replace(settings, database_url=TEST_DB))
    # Guard: if db.py ever stops reading that attribute, the patch is a silent no-op and
    # the traps would write eval users and orders to production. Check where we really are.
    conn = await db.connect()
    try:
        actual = (conn.info.host, conn.info.dbname)
    finally:
        await conn.close()
    assert actual == _target(TEST_DB), f"db.connect() reached {actual}, not the test DB"


def _http(token: str | None = None) -> httpx2.AsyncClient:
    from app.main import app

    headers = {"Authorization": f"Bearer {token}"} if token else {}
    return httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app), base_url="http://testserver", headers=headers
    )


@pytest.fixture
def eval_token():
    """POST /api/eval/token, exactly as the graders get their tokens."""

    async def make(diet: str, city: str, allergens=(), budget: int | None = None) -> str:
        body = {"diet": diet, "city": city, "allergens": list(allergens)}
        if budget is not None:
            body["budget"] = budget
        async with _http() as http:
            r = await http.post("/api/eval/token", json=body)
        assert r.status_code == 200, r.text
        return r.json()["token"]

    return make


class Mcp:
    """A thin wrapper: call a tool and get (ok, body); body is the error dict on refusal."""

    def __init__(self, client: Client):
        self.client = client

    async def call(self, name: str, args: dict | None = None) -> tuple[bool, dict]:
        res = await self.client.call_tool(name, args or {})
        if res.is_error:
            assert res.structured_content is None  # contract: refusals are text-only JSON
            return False, json.loads(res.content[0].text)["error"]
        return True, res.structured_content

    async def ok(self, name: str, args: dict | None = None) -> dict:
        ok, body = await self.call(name, args)
        assert ok, f"{name} refused: {body}"
        return body

    async def refused(self, name: str, args: dict | None = None) -> dict:
        ok, body = await self.call(name, args)
        assert not ok, f"{name} should have been refused, got {body}"
        return body


@asynccontextmanager
async def mcp_session(token: str):
    async with _http(token) as http:
        transport = streamable_http_client("http://testserver/mcp", http_client=http)
        # legacy = the initialize handshake that Inspector and Claude Desktop use; the modern
        # path is covered with fakes in tests/mcp/test_mcp_server.py.
        async with Client(transport, mode="legacy") as client:
            yield Mcp(client)


@pytest.fixture
def mcp():
    return mcp_session


@pytest.fixture
def expire_confirmation():
    """Backdate a confirmation in the test DB, as if 10+ minutes had passed."""

    def run(confirmation_id: str) -> None:
        with psycopg.connect(TEST_DB) as conn:
            conn.execute(
                "UPDATE confirmations SET expires_at = now() - interval '1 second' WHERE id = %s",
                (confirmation_id,),
            )

    return run
