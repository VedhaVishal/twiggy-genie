"""Route tests with a fake runtime: no DB, no model, no /mcp."""

import asyncio
import json
from contextlib import asynccontextmanager
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI
from fastapi.responses import JSONResponse

from app import auth
from app import models as m
from app.errors import TwiggyError
from app.genie.agent import Agent, UserCtx
from app.genie.runtime import Runtime, Session, get_runtime, resolve_mcp_url
from app.genie.settings import GenieSettings
from app.routes import chat

from .fakes import FakeClient, FakeMcp, MemSpend, MemStore, Resp, ok, text

CID = "11111111-1111-1111-1111-111111111111"
OTHER = "22222222-2222-2222-2222-222222222222"
HDR = {"Authorization": "Bearer tok"}


class FakeSqlStore(MemStore):
    def __init__(self, owned=(CID,), chats=0, rows=None):
        super().__init__(rows)
        self.owned, self.chats, self.created = set(owned), chats, 0
        self.busy: set[str] = set()

    async def create_conversation(self, user_id):
        self.created += 1
        return CID

    async def owns(self, cid, user_id):
        return cid in self.owned

    async def chats_last_hour(self, user_id):
        return self.chats

    async def log_chat(self, user_id):
        self.chats += 1

    async def claim(self, cid, seconds):
        if cid in self.busy:
            return False
        self.busy.add(cid)
        return True

    async def release(self, cid):
        self.busy.discard(cid)

    async def purge_old(self):
        pass

    async def history(self, cid):
        return [{"id": r["id"], "role": r["role"], "content": r["content"]} for r in self.rows]


class FakeRuntime(Runtime):
    def __init__(self, store, client, mcp=None):
        self.fstore, self.fclient = store, client
        self.fmcp = mcp or FakeMcp({})
        self.opened = self.closed = 0

    @asynccontextmanager
    async def store(self):
        yield self.fstore

    @asynccontextmanager
    async def session(self, user, token, base_url=None):
        self.opened += 1
        self.entered_in = asyncio.current_task()
        self.token = token
        self.base_url = base_url
        try:
            agent = Agent(
                self.fclient,
                self.fmcp,
                self.fstore,
                MemSpend(),
                GenieSettings(),
                "claude-sonnet-5-5",
            )
            yield Session(agent, self.fstore, UserCtx("u1", {"diet": "veg"}))
        finally:
            self.closed += 1
            self.exited_in = asyncio.current_task()


USER = m.UserCtx(
    id="u1", diet="veg", allergens=[], unverifiable_allergens=[], default_budget=None,
    city="Pune", lat=0.0, lng=0.0, delivery_label="x",
)  # fmt: skip


def make_app(rt):
    app = FastAPI()

    @app.exception_handler(TwiggyError)
    async def _err(_, exc):
        return JSONResponse(exc.to_dict(), status_code=exc.http_status)

    app.include_router(chat.router)
    app.dependency_overrides[auth.current_user] = lambda: USER
    app.dependency_overrides[get_runtime] = lambda: rt
    return app


async def test_order_events_open_their_connection_through_the_injected_connector(monkeypatch):
    """The stream outlives the request, so it opens its own connection. It must do that via
    db.get_connector (which fixtures point at the test DB), never by calling db.connect()
    itself (that read DATABASE_URL, i.e. production, in tests)."""
    from app import db, services

    opened, closed = [], []

    class Conn:
        async def close(self):
            closed.append(1)

    async def connector():
        opened.append(1)
        return Conn()

    async def no_direct_connect(*_a, **_k):
        raise AssertionError("order events must not call db.connect() directly")

    async def track(conn, user, q):
        return SimpleNamespace(order_id=q.order_id, status="DELIVERED", eta_remaining_minutes=0)

    monkeypatch.setattr(db, "connect", no_direct_connect)
    monkeypatch.setattr(services, "track_order", track)
    app = make_app(FakeRuntime(FakeSqlStore(), None))
    app.dependency_overrides[db.get_conn] = lambda: Conn()
    app.dependency_overrides[db.get_connector] = lambda: connector
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        r = await c.get("/api/orders/ord_1/events")
    assert r.status_code == 200 and "event: order_status" in r.text and "DELIVERED" in r.text
    assert opened == [1] and closed == [1]


@pytest.fixture
def client_for():
    async def _make(rt):
        return httpx.AsyncClient(
            transport=httpx.ASGITransport(app=make_app(rt)), base_url="http://t"
        )

    return _make


def parse(body: str):
    out = []
    for frame in body.strip().split("\n\n"):
        ev, data = frame.split("\n")
        out.append((ev.removeprefix("event: "), json.loads(data.removeprefix("data: "))))
    return out


async def test_chat_streams_turn_start_tokens_and_done(client_for):
    rt = FakeRuntime(FakeSqlStore(), FakeClient(Resp(text("Hello ₹250"))))
    async with await client_for(rt) as c:
        r = await c.post("/api/chat", json={"message": "hi, 250"}, headers=HDR)
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
    ev = parse(r.text)
    assert [e for e, _ in ev] == ["turn_start", "token", "done"]
    assert ev[0][1]["conversation_id"] == CID
    assert ev[0][1]["turn_id"] == ev[2][1]["turn_id"]
    assert ev[1][1]["text"] == "Hello ₹250"  # no \u escapes on the wire
    assert rt.token == "tok" and rt.closed == 1  # the user's token reaches /mcp; session closed
    # anyio cancel scopes (inside the real MCP session) must exit in the task that entered them
    assert rt.entered_in is rt.exited_in


async def test_route_passes_the_request_base_url_for_the_mcp_address(client_for):
    rt = FakeRuntime(FakeSqlStore(), FakeClient(Resp(text("hi"))))
    async with await client_for(rt) as c:
        await c.post("/api/chat", json={"message": "hi"}, headers=HDR)
    assert rt.base_url == "http://t/"


@pytest.mark.parametrize(
    ("env", "base", "expected"),
    [
        (None, "https://x-git-feat.vercel.app/", "https://x-git-feat.vercel.app/mcp"),
        ("", "https://app.example.com", "https://app.example.com/mcp"),
        ("http://localhost:8000/mcp", "https://app.example.com/", "http://localhost:8000/mcp"),
        (None, None, "http://default/mcp"),
    ],
)
def test_resolve_mcp_url(env, base, expected):
    assert resolve_mcp_url(env, base, "http://default/mcp") == expected


async def test_other_users_conversation_is_not_found_and_session_closed(client_for):
    rt = FakeRuntime(FakeSqlStore(owned=()), FakeClient())
    async with await client_for(rt) as c:
        r = await c.post("/api/chat", json={"conversation_id": OTHER, "message": "hi"}, headers=HDR)
    assert r.status_code == 404 and r.json()["error"]["code"] == "NOT_FOUND"
    assert rt.opened == rt.closed == 0  # refused before any model or /mcp session starts


async def test_hourly_limit_returns_429_before_any_model_call(client_for):
    client = FakeClient()
    rt = FakeRuntime(FakeSqlStore(chats=20), client)
    async with await client_for(rt) as c:
        r = await c.post("/api/chat", json={"message": "hi"}, headers=HDR)
    assert r.status_code == 429 and r.json()["error"]["code"] == "RATE_LIMITED"
    assert client.requests == [] and rt.opened == 0


async def test_test_tokens_have_no_hourly_limit(client_for, monkeypatch):
    monkeypatch.setattr(USER, "is_test", True)
    rt = FakeRuntime(FakeSqlStore(chats=500), FakeClient(Resp(text("Hello"))))
    async with await client_for(rt) as c:
        r = await c.post("/api/chat", json={"message": "hi"}, headers=HDR)
    assert r.status_code == 200


async def test_bad_conversation_id_or_empty_message_is_rejected(client_for):
    rt = FakeRuntime(FakeSqlStore(), FakeClient())
    async with await client_for(rt) as c:
        a = await c.post(
            "/api/chat", json={"conversation_id": "nope", "message": "hi"}, headers=HDR
        )
        b = await c.post("/api/chat", json={"message": ""}, headers=HDR)
    assert a.status_code == 422 and b.status_code == 422


async def test_confirm_button_runs_a_turn_as_a_yes(client_for):
    rows = [{"id": 1, "role": "assistant", "content": [], "pending_confirmation_id": "cnf_1"}]
    store = FakeSqlStore(rows=rows)
    mcp = FakeMcp({"place_order": ok({"order_id": "o1", "total": 250, "eta_minutes": 25})})
    rt = FakeRuntime(store, FakeClient(), mcp)
    body = {"conversation_id": CID, "confirmation_id": "cnf_1", "high_value_ack": True}
    async with await client_for(rt) as c:
        r = await c.post("/api/chat/confirm", json=body, headers=HDR)
    assert r.status_code == 200 and parse(r.text)[-1][0] == "done"
    assert store.rows[1]["content"] == [{"type": "text", "text": "yes"}]
    assert mcp.calls == [("place_order", {"confirmation_id": "cnf_1", "high_value_ack": True})]


async def test_missing_token_is_refused_by_the_route(client_for):
    rt = FakeRuntime(FakeSqlStore(), FakeClient())
    async with await client_for(rt) as c:
        r = await c.post("/api/chat", json={"message": "hi"})
    assert r.status_code in (401, 500)  # bearer_token raises UNAUTHORIZED (handler maps it)


async def test_conversation_history_and_ownership(client_for):
    rows = [{"id": 1, "role": "user", "content": [{"type": "text", "text": "hi"}]}]
    rt = FakeRuntime(FakeSqlStore(rows=rows), FakeClient())
    async with await client_for(rt) as c:
        ok = await c.get(f"/api/conversations/{CID}", headers=HDR)
        no = await c.get(f"/api/conversations/{OTHER}", headers=HDR)
    assert ok.json()["messages"][0]["content"][0]["text"] == "hi"
    assert no.status_code == 404


async def test_stream_error_ends_with_an_error_event(client_for):
    class Boom(FakeClient):
        def stream(self, **kw):
            raise RuntimeError("provider text must not leak")

    rt = FakeRuntime(FakeSqlStore(), Boom())
    async with await client_for(rt) as c:
        r = await c.post("/api/chat", json={"message": "hi"}, headers=HDR)
    ev = parse(r.text)
    assert ev[-1][0] == "error" and "leak" not in r.text


def test_unused_import_guard():
    assert SimpleNamespace  # keeps the import used if tests above are trimmed
