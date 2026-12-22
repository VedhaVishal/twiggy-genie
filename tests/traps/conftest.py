"""Trap-test harness: real MCP client -> /mcp -> real services -> test database.

These tests mirror the hidden graders (north-star criteria 2-5). They run when core's
services and auth exist and TEST_DATABASE_URL is set (and isn't production). The test DB is
prepared by core's `reference_db` fixture (schema + dataset, idempotent).

AUTHOR-WRITTEN functions that are still stubs (redeem_confirmation, order_status) are replaced
by core's reference stand-ins, only while they're stubs; see STAND_INS below. Once the author
writes them, these traps run against the real code.
"""

import asyncio
import json
import os
from contextlib import asynccontextmanager
from pathlib import Path

import httpx2
import psycopg
import psycopg.conninfo
import pytest
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from app import auth, db, guardrails, services
from app import models as m
from tests.core.conftest import reference_db, test_conn  # noqa: F401  (core's fixtures)
from tests.core.test_services_db import _ref_order_status, _ref_redeem, _still_stub

ROOT = Path(__file__).resolve().parents[2]


def _env(name: str) -> str:
    url = os.environ.get(name, "")
    if not url and (ROOT / ".env").exists():
        from dotenv import dotenv_values

        url = dotenv_values(ROOT / ".env").get(name) or ""
    return url


TEST_DB = _env("TEST_DATABASE_URL")
PROD_DB = _env("DATABASE_URL")

# Core's stand-ins for AUTHOR-WRITTEN functions, used only while the real one is a stub.
STAND_INS = [
    (services, "redeem_confirmation", _ref_redeem),
    (services, "order_status", _ref_order_status),
]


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
        "services.view_cart": (services.view_cart, None, None),
    }
    for name in ("search_restaurants", "get_menu", "add_to_cart", "update_cart_item",
                 "preview_order", "place_order", "track_order"):  # fmt: skip
        checks[f"services.{name}"] = (getattr(services, name), None, None, None)
    missing = [name for name, (fn, *args) in checks.items() if _raises_not_implemented(fn, *args)]
    from app.main import app

    # Included routers are nested in this FastAPI version, so ask the OpenAPI schema.
    if "post" not in app.openapi()["paths"].get("/api/eval/token", {}):
        missing.append("route POST /api/eval/token")
    return missing


def _skip_reason() -> str | None:
    if not TEST_DB:
        return "TEST_DATABASE_URL is not set"
    if PROD_DB and (TEST_DB == PROD_DB or _target(TEST_DB) == _target(PROD_DB)):
        return "TEST_DATABASE_URL points at the same database as DATABASE_URL; refusing"
    missing = _missing()
    if missing:
        return "not implemented yet: " + ", ".join(missing)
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
async def _use_test_db(monkeypatch, reference_db):  # noqa: F811
    """Every connection the app opens (REST get_conn and /mcp) goes to the seeded test DB."""
    real_connect = db.connect

    async def test_connect(url: str | None = None):
        return await real_connect(url or reference_db)

    # db.connect(url) is core's override point; get_conn and the /mcp gate call it bare.
    monkeypatch.setattr(db, "connect", test_connect)
    # Guard: if the app ever opens connections another way, the patch would be a silent
    # no-op and the traps would write eval users and orders to production. Check for real.
    conn = await db.connect()
    try:
        actual = (conn.info.host, conn.info.dbname)
    finally:
        await conn.close()
    assert actual == _target(reference_db), f"db.connect() reached {actual}, not the test DB"


@pytest.fixture(autouse=True)
def _no_eval_token_limit():
    """Core's limiter switch: the traps mint ~26 tokens from one client address."""
    limit = auth.eval_token_limiter.limit
    auth.eval_token_limiter.limit = 0
    auth.eval_token_limiter.reset()
    yield
    auth.eval_token_limiter.limit = limit
    auth.eval_token_limiter.reset()


@pytest.fixture(autouse=True)
def _author_stand_ins(monkeypatch):
    """Core's pattern: patch an AUTHOR-WRITTEN function only while it is still the stub."""
    for module, name, stand_in in STAND_INS:
        if _still_stub(getattr(module, name)):
            monkeypatch.setattr(module, name, stand_in)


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
def expire_confirmation(test_conn):  # noqa: F811
    """Backdate a confirmation in the test DB, as if 10+ minutes had passed."""

    async def run(confirmation_id: str) -> None:
        await test_conn.execute(
            "UPDATE confirmations SET expires_at = now() - interval '1 second' WHERE id = %s",
            (confirmation_id,),
        )

    return run


def stand_ins_in_use() -> list[str]:
    return [name for module, name, _ in STAND_INS if _still_stub(getattr(module, name))]
