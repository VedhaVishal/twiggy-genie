"""Step 2: the MCP adapter, over real HTTP with a real MCP client.

Core services, auth and the DB are still stubs, so they're replaced with fakes here. The
client talks to app.main.app through httpx2's ASGI transport, so the bearer gate is exercised
(an in-process Client(server) would skip it).
"""

import json
from contextlib import asynccontextmanager
from datetime import UTC, datetime

import anyio
import httpx2
import pytest
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.shared.exceptions import MCPError
from mcp_types.jsonrpc import INVALID_PARAMS
from mcp_types.version import HANDSHAKE_PROTOCOL_VERSIONS, LATEST_MODERN_VERSION

from app import auth, db, mcp_server, services
from app import models as m
from app.errors import TwiggyError
from app.main import app
from app.mcp_server import TOOLS

BONUS = {"suggest_for_now", "create_group_order", "join_group_order"}

USERS = {
    "tok-alice": m.UserCtx(
        id="u-alice",
        diet="veg",
        allergens=["peanut"],
        unverifiable_allergens=[],
        default_budget=None,
        city="Bengaluru",
        lat=12.97,
        lng=77.59,
        delivery_label="Home",
    ),
    "tok-bob": m.UserCtx(
        id="u-bob",
        diet="nonveg",
        allergens=[],
        unverifiable_allergens=[],
        default_budget=None,
        city="Pune",
        lat=18.52,
        lng=73.85,
        delivery_label="Office",
    ),
}


class FakeConn:
    opened = 0
    closed = 0

    def __init__(self):
        FakeConn.opened += 1

    async def close(self):
        FakeConn.closed += 1


@pytest.fixture(autouse=True)
def fakes(monkeypatch):
    FakeConn.opened = FakeConn.closed = 0
    calls: list[tuple[str, str, object]] = []

    async def connect():
        return FakeConn()

    async def verify_token(conn, token, audience=None):
        assert isinstance(conn, FakeConn)
        if token not in USERS:
            raise TwiggyError("UNAUTHORIZED", "Invalid or expired token.")
        return USERS[token]

    async def view_cart(conn, user):
        calls.append(("view_cart", user.id, None))
        return m.CartOutput(cart=m.Cart(budget=None))

    async def add_to_cart(conn, user, q):
        calls.append(("add_to_cart", user.id, q))
        if q.dish_id == "D0412":
            raise TwiggyError(
                "ALLERGEN_VIOLATION",
                "D0412 contains peanut, which is in your allergens.",
                {"dish_id": "D0412", "allergens": ["peanut"]},
            )
        line = m.CartLine(
            dish_id=q.dish_id,
            name="Dosa",
            qty=q.quantity,
            unit_price=343,
            line_total=343 * q.quantity,
        )
        cart = m.Cart(
            restaurant_id="R001",
            restaurant_name="Chaat Hub 1",
            lines=[line],
            total=line.line_total,
            eta_minutes=25,
        )
        return m.AddToCartOutput(cart=cart, added=line)

    async def cancel_order(conn, user, q):
        calls.append(("cancel_order", user.id, q))
        return m.CancelOutput(
            order_id=q.order_id,
            status="CANCELLED",
            cancelled_at=datetime(2026, 12, 22, 10, 0, tzinfo=UTC),
        )

    async def boom(conn, user, q):
        raise RuntimeError("secret internals")

    monkeypatch.setattr(db, "connect", connect)
    monkeypatch.setattr(auth, "verify_token", verify_token)
    monkeypatch.setattr(services, "view_cart", view_cart)
    monkeypatch.setattr(services, "add_to_cart", add_to_cart)
    monkeypatch.setattr(services, "cancel_order", cancel_order)
    monkeypatch.setattr(services, "track_order", boom)
    return calls


@pytest.fixture
def without_bonus_services(monkeypatch):
    """Simulate a deploy without core's group and suggest modules, whether or not they exist.

    A None entry in sys.modules makes `import app.groups` raise ImportError.
    """
    import sys

    monkeypatch.setitem(sys.modules, "app.groups", None)
    monkeypatch.setitem(sys.modules, "app.suggest", None)


def _http(token: str | None) -> httpx2.AsyncClient:
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    return httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app), base_url="http://testserver", headers=headers
    )


@asynccontextmanager
async def mcp_client(token: str, mode: str = "auto"):
    async with _http(token) as http:
        transport = streamable_http_client("http://testserver/mcp", http_client=http)
        async with Client(transport, mode=mode) as client:
            yield client


# --- the 401 gate ----------------------------------------------------------------------

INIT = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "t", "version": "0"},
    },
}
HEADERS = {"Accept": "application/json, text/event-stream", "Content-Type": "application/json"}


@pytest.mark.parametrize("token", [None, "tok-wrong"])
async def test_missing_or_bad_token_gets_401_before_any_tool(fakes, token):
    async with _http(token) as http:
        r = await http.post("/mcp", json=INIT, headers=HEADERS)
        r2 = await http.post(
            "/mcp",
            json={
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {"name": "view_cart", "arguments": {}},
            },
            headers={**HEADERS, "MCP-Protocol-Version": "2025-06-18"},
        )
    for resp in (r, r2):
        assert resp.status_code == 401
        assert resp.headers["www-authenticate"] == "Bearer"
        assert resp.json()["error"]["code"] == "UNAUTHORIZED"
    assert fakes == []


async def test_non_bearer_scheme_is_401():
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app), base_url="http://testserver"
    ) as http:
        r = await http.post("/mcp", json=INIT, headers={**HEADERS, "Authorization": "Basic x"})
    assert r.status_code == 401


# --- tools/list ------------------------------------------------------------------------


async def test_lists_core_tools_with_model_schemas(without_bonus_services):
    async with mcp_client("tok-alice") as client:
        tools = (await client.list_tools()).tools
    # Without core's group and suggest services, those 3 tools stay unlisted.
    assert sorted(x.name for x in tools) == sorted(set(TOOLS) - BONUS)
    assert len(tools) == 11
    for tool in tools:
        spec = TOOLS[tool.name]
        assert tool.output_schema == spec.output.model_json_schema()
        if spec.input is not None:
            assert tool.input_schema == spec.input.model_json_schema()
    by_name = {x.name: x for x in tools}
    assert by_name["add_to_cart"].input_schema["properties"]["quantity"]["maximum"] == 50
    assert by_name["place_order"].annotations.destructive_hint is True


# --- tools/call ------------------------------------------------------------------------


@pytest.mark.parametrize("mode", ["auto", "legacy"])
async def test_success_returns_structured_content_for_the_token_owner(fakes, mode):
    async with mcp_client("tok-alice", mode) as client:
        res = await client.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 2})
    assert not res.is_error
    assert res.structured_content["added"] == {
        "dish_id": "D0001",
        "name": "Dosa",
        "qty": 2,
        "unit_price": 343,
        "line_total": 686,
    }
    name, user_id, q = fakes[-1]
    assert (name, user_id) == ("add_to_cart", "u-alice")
    assert isinstance(q, m.AddToCartInput) and q.replace_cart is False


MODES = ["auto", "legacy", LATEST_MODERN_VERSION]


@pytest.mark.parametrize("mode", MODES)
async def test_parallel_requests_each_see_their_own_user(fakes, monkeypatch, mode):
    """Alice's and Bob's calls overlap in time; each must get its own user back."""
    in_flight = {"now": 0, "max": 0}

    async def slow_view_cart(conn, user):
        in_flight["now"] += 1
        in_flight["max"] = max(in_flight["max"], in_flight["now"])
        await anyio.sleep(0.05)  # let the other user's request run in between
        in_flight["now"] -= 1
        return m.CartOutput(cart=m.Cart(restaurant_name=user.id))

    monkeypatch.setattr(services, "view_cart", slow_view_cart)
    seen: dict[str, list[str]] = {"tok-alice": [], "tok-bob": []}

    async def run(token):
        async with mcp_client(token, mode) as client:
            for _ in range(3):
                res = await client.call_tool("view_cart", {})
                seen[token].append(res.structured_content["cart"]["restaurant_name"])

    async with anyio.create_task_group() as tg:
        tg.start_soon(run, "tok-alice")
        tg.start_soon(run, "tok-bob")
    assert in_flight["max"] == 2, "requests never overlapped; the test proves nothing"
    assert seen == {"tok-alice": ["u-alice"] * 3, "tok-bob": ["u-bob"] * 3}


@pytest.mark.parametrize(
    ("mode", "modern"), [("auto", True), (LATEST_MODERN_VERSION, True), ("legacy", False)]
)
async def test_modes_reach_the_modern_protocol_path(mode, modern):
    versions: list[str | None] = []

    async def record(request):
        versions.append(request.headers.get("mcp-protocol-version"))

    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app),
        base_url="http://testserver",
        headers={"Authorization": "Bearer tok-alice"},
        event_hooks={"request": [record]},
    ) as http:
        transport = streamable_http_client("http://testserver/mcp", http_client=http)
        async with Client(transport, mode=mode) as client:
            await client.call_tool("view_cart", {})
    used_modern = any(v is not None and v not in HANDSHAKE_PROTOCOL_VERSIONS for v in versions)
    assert used_modern is modern, versions


async def test_datetime_output_is_json_serialised():
    async with mcp_client("tok-alice") as client:
        res = await client.call_tool("cancel_order", {"order_id": "O1"})
    assert res.structured_content["cancelled_at"].startswith("2026-12-22T10:00:00")


def _error_body(res) -> dict:
    """A refusal carries no structuredContent; the contract body is the JSON text."""
    assert res.is_error
    assert res.structured_content is None
    assert len(res.content) == 1 and res.content[0].type == "text"
    return json.loads(res.content[0].text)


@pytest.mark.parametrize("mode", ["auto", "legacy"])
async def test_twiggy_error_becomes_is_error_with_contract_body(mode):
    async with mcp_client("tok-alice", mode) as client:
        res = await client.call_tool("add_to_cart", {"dish_id": "D0412"})
    assert _error_body(res) == {
        "error": {
            "code": "ALLERGEN_VIOLATION",
            "message": "D0412 contains peanut, which is in your allergens.",
            "details": {"dish_id": "D0412", "allergens": ["peanut"]},
        }
    }


async def test_invalid_arguments_are_refused_before_the_service(fakes):
    async with mcp_client("tok-alice") as client:
        res = await client.call_tool("add_to_cart", {"dish_id": "D0001", "quantity": 0})
    assert _error_body(res)["error"]["code"] == "VALIDATION"
    assert fakes == []


async def test_unexpected_crash_does_not_leak_internals():
    async with mcp_client("tok-alice") as client:
        res = await client.call_tool("track_order", {})
    assert _error_body(res)["error"]["code"] == "INTERNAL"
    assert "secret" not in str(res.content)


@pytest.mark.parametrize("mode", ["auto", "legacy"])
async def test_unknown_tool_is_a_protocol_error(fakes, mode):
    async with mcp_client("tok-alice", mode) as client:
        with pytest.raises(MCPError) as exc:
            await client.call_tool("drop_tables", {})
    assert exc.value.code == INVALID_PARAMS
    assert fakes == []


async def test_connection_is_closed_after_every_request():
    async with mcp_client("tok-alice") as client:
        await client.call_tool("view_cart", {})
    assert FakeConn.opened > 0 and FakeConn.opened == FakeConn.closed


async def test_missing_required_argument_is_validation(fakes):
    async with mcp_client("tok-alice") as client:
        res = await client.call_tool("place_order", {})
    assert _error_body(res)["error"]["code"] == "VALIDATION"
    assert fakes == []


# --- group carts without core's group services (D43) --------------------------------


@pytest.mark.parametrize(
    ("tool", "args"),
    [
        ("add_to_cart", {"dish_id": "D0001", "group_code": "abc"}),
        ("update_cart_item", {"dish_id": "D0001", "quantity": 0, "group_code": "abc"}),
        ("update_cart_item", {"dish_id": "D0001", "quantity": 0, "member_no": 2}),
        ("preview_order", {"group_code": "abc"}),
    ],
)
async def test_group_args_are_refused_without_group_services(
    fakes, without_bonus_services, tool, args
):
    # The solo services ignore group_code: without this, the call would act on the caller's
    # own cart while the user thinks it changed (or previewed) the group's.
    assert not mcp_server.groups_ready()
    async with mcp_client("tok-alice") as client:
        res = await client.call_tool(tool, args)
    err = _error_body(res)["error"]
    assert err["code"] == "VALIDATION" and err["details"] == {"field": "group_code"}
    assert fakes == []


async def test_solo_calls_still_work_without_group_services(fakes, without_bonus_services):
    async with mcp_client("tok-alice") as client:
        res = await client.call_tool("add_to_cart", {"dish_id": "D0001"})
    assert not res.is_error
    assert [c[0] for c in fakes] == ["add_to_cart"]


# --- bonus tools once core's services exist (fake modules stand in) ------------------------


def _group_info() -> m.GroupInfo:
    return m.GroupInfo.model_validate(
        {"group_id": "grp_1", "owner_name": "Alice", "you_are_owner": True,
         "restaurant_id": None, "restaurant_name": None, "status": "OPEN",
         "expires_at": "2026-12-22T12:00:00Z", "order_id": None, "order_status": None,
         "members": [{"member_no": 1, "name": "Alice", "is_owner": True, "subtotal": 0}]}
    )  # fmt: skip


@pytest.fixture
def bonus_services(monkeypatch, fakes):
    import sys
    import types

    groups, suggest = types.ModuleType("app.groups"), types.ModuleType("app.suggest")

    async def create_group_order(conn, user):
        fakes.append(("create_group_order", user.id, None))
        return m.CreateGroupOutput(
            group=_group_info(),
            join_code="c" * 22,
            join_url="https://x/g/c",
            expires_at=datetime(2026, 12, 22, 12, 0, tzinfo=UTC),
        )

    async def join_group_order(conn, user, q):
        fakes.append(("join_group_order", user.id, q))
        return m.JoinGroupOutput(group=_group_info())

    async def suggest_for_now(conn, user, q):
        fakes.append(("suggest_for_now", user.id, q))
        return m.SuggestOutput(
            slot="lunch", ist_time="12:30", restaurants=[], weather=None, notes=[]
        )

    async def view_cart(conn, user, q):  # core's future signature, with the input
        fakes.append(("view_cart", user.id, q))
        return m.CartOutput(cart=m.Cart(budget=None), group=_group_info() if q.group_code else None)

    groups.create_group_order, groups.join_group_order = create_group_order, join_group_order
    suggest.suggest_for_now = suggest_for_now
    monkeypatch.setitem(sys.modules, "app.groups", groups)
    monkeypatch.setitem(sys.modules, "app.suggest", suggest)
    monkeypatch.setattr(services, "view_cart", view_cart)
    return fakes


async def test_bonus_tools_are_listed_with_model_schemas_once_services_exist(bonus_services):
    assert mcp_server.groups_ready()
    async with mcp_client("tok-alice") as client:
        tools = {x.name: x for x in (await client.list_tools()).tools}
    assert set(tools) == set(TOOLS) and len(tools) == 14
    for name in BONUS:
        assert tools[name].output_schema == TOOLS[name].output.model_json_schema()
    assert tools["suggest_for_now"].annotations.read_only_hint is True
    assert tools["create_group_order"].annotations.read_only_hint is False


async def test_all_14_tools_are_listed_with_the_real_modules():
    # No fakes: this is what a deploy lists. Listing never calls a service.
    async with mcp_client("tok-alice") as client:
        tools = {x.name for x in (await client.list_tools()).tools}
    assert tools == set(TOOLS) and len(tools) == 14


async def test_unlisted_bonus_tool_is_unknown(fakes, without_bonus_services):
    async with mcp_client("tok-alice") as client:
        with pytest.raises(MCPError) as exc:
            await client.call_tool("create_group_order", {})
    assert exc.value.code == INVALID_PARAMS


async def test_bonus_tools_route_to_their_services(bonus_services):
    async with mcp_client("tok-alice") as client:
        created = await client.call_tool("create_group_order", {})
        joined = await client.call_tool("join_group_order", {"code": "c" * 22})
        sugg = await client.call_tool("suggest_for_now", {"limit": 3})
        cart = await client.call_tool("view_cart", {"group_code": "c" * 22})
    assert created.structured_content["join_code"] == "c" * 22
    assert joined.structured_content["group"]["group_id"] == "grp_1"
    assert sugg.structured_content["slot"] == "lunch"
    assert cart.structured_content["group"]["group_id"] == "grp_1"
    names = [c[0] for c in bonus_services]
    assert names == ["create_group_order", "join_group_order", "suggest_for_now", "view_cart"]
    assert bonus_services[2][2].limit == 3 and bonus_services[3][2].group_code == "c" * 22


async def test_group_code_reaches_the_service_once_groups_exist(bonus_services):
    async with mcp_client("tok-alice") as client:
        res = await client.call_tool("add_to_cart", {"dish_id": "D0001", "group_code": "abc"})
    assert not res.is_error
    assert bonus_services[-1][0] == "add_to_cart" and bonus_services[-1][2].group_code == "abc"
