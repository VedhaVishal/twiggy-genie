"""D85: the OAuth flow an outside AI app goes through, and everything it must be refused."""

import base64
import dataclasses
import hashlib
import os
import secrets
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from fastapi import FastAPI
from starlette.routing import Route

from app import auth, config, db, mcp_server, oauth
from app.errors import TwiggyError
from app.main import app as main_app
from app.mcp_server import mcp_app

TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL", "")  # reference_db guards it

pytestmark = pytest.mark.usefixtures("reference_db")

BASE = "http://localhost:8000"
CALLBACK = "https://claude.ai/api/mcp/auth_callback"
MCP_HEADERS = {"Accept": "application/json, text/event-stream"}


@pytest.fixture
async def web(monkeypatch):
    """An app with OAuth switched on, on the test database."""
    on = dataclasses.replace(
        config.settings, oauth_enabled=True, public_url=BASE, database_url=TEST_DATABASE_URL
    )
    for module in (config, oauth, mcp_server, auth, db):
        monkeypatch.setattr(module, "settings", on)
    monkeypatch.setattr(oauth.limiter, "limit", 0)
    app = FastAPI()
    for handler_type, handler in main_app.exception_handlers.items():
        app.add_exception_handler(handler_type, handler)
    from app.routes import auth as auth_routes
    from app.routes import commerce

    app.include_router(auth_routes.router)
    app.include_router(commerce.router)
    app.router.routes.append(Route("/mcp", endpoint=mcp_app, methods=["POST"]))
    oauth.install(app)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url=BASE) as client:
        yield client


async def user_token(web) -> str:
    body = {"diet": "veg", "allergens": [], "city": "Pune"}
    return (await web.post("/api/eval/token", json=body)).json()["token"]


async def register(web, redirect=CALLBACK, **extra):
    body = {"redirect_uris": [redirect], "client_name": "Claude", **extra}
    return await web.post("/register", json=body)


def pkce() -> tuple[str, str]:
    verifier = secrets.token_urlsafe(48)
    digest = hashlib.sha256(verifier.encode()).digest()
    return verifier, base64.urlsafe_b64encode(digest).decode().rstrip("=")


async def approve(web, token, client_id, challenge, approve=True, **extra) -> dict[str, str]:
    """/authorize, then the Allow button. Returns the query string sent back to the client."""
    params = {
        "response_type": "code", "client_id": client_id, "redirect_uri": CALLBACK,
        "code_challenge": challenge, "code_challenge_method": "S256", "state": "xyz",
        "resource": f"{BASE}/mcp", **extra,
    }  # fmt: skip
    r = await web.get("/authorize", params=params)
    assert r.status_code == 302, r.text
    there = urlparse(r.headers["location"])
    assert there.path == "/connect"
    request = parse_qs(there.query)["request"][0]
    who = {"Authorization": f"Bearer {token}"}
    seen = await web.get("/api/oauth/request", params={"request": request}, headers=who)
    shown = seen.json()
    assert shown["app_name"] == "Claude" and shown["redirect_host"] == "claude.ai"
    me = (await web.get("/api/me", headers=who)).json()
    assert shown["account_name"] == (me["display_name"] or "Test user")
    assert shown["account_email"] == "test account"
    r = await web.post(
        "/api/oauth/decision", json={"request": request, "approve": approve}, headers=who
    )
    again = await web.post(
        "/api/oauth/decision", json={"request": request, "approve": True}, headers=who
    )
    assert again.status_code == 404  # a request is answered once
    back = r.json()["redirect_to"]
    assert back.startswith(CALLBACK + "?")
    return {k: v[0] for k, v in parse_qs(urlparse(back).query).items()}


async def exchange(web, client_id, code, verifier, redirect=CALLBACK):
    form = {
        "grant_type": "authorization_code", "client_id": client_id, "code": code,
        "code_verifier": verifier, "redirect_uri": redirect,
    }  # fmt: skip
    return await web.post("/token", data=form)


async def list_tools(web, token):
    return await web.post(
        "/mcp",
        headers={**MCP_HEADERS, "Authorization": f"Bearer {token}"},
        json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
    )


async def signed_in(web):
    client_id = (await register(web)).json()["client_id"]
    verifier, challenge = pkce()
    back = await approve(web, await user_token(web), client_id, challenge)
    assert back["state"] == "xyz"
    tokens = (await exchange(web, client_id, back["code"], verifier)).json()
    return client_id, verifier, back["code"], tokens


async def test_discovery_tells_a_client_where_to_sign_in(web):
    r = await web.post("/mcp", json={})
    assert r.status_code == 401
    assert (
        f'resource_metadata="{BASE}/.well-known/oauth-protected-resource/mcp"'
        in (r.headers["www-authenticate"])
    )
    root = "/.well-known/oauth-protected-resource"
    for path in (root, f"{root}/mcp"):
        assert (await web.get(path)).json()["resource"] == f"{BASE}/mcp"
    meta = (await web.get("/.well-known/oauth-authorization-server")).json()
    assert meta["code_challenge_methods_supported"] == ["S256"]
    assert meta["registration_endpoint"] == f"{BASE}/register"


async def test_an_approved_app_can_call_mcp_but_not_the_rest_api(web):
    client_id, _, _, tokens = await signed_in(web)
    assert (await list_tools(web, tokens["access_token"])).status_code == 200
    who = {"Authorization": f"Bearer {tokens['access_token']}"}
    assert (await web.get("/api/me", headers=who)).status_code == 401
    assert (await web.get("/api/oauth/request?request=x" * 1, headers=who)).status_code == 401


async def test_a_token_for_another_server_is_refused(web):
    client_id, _, _, tokens = await signed_in(web)
    conn = await db.connect(TEST_DATABASE_URL)
    try:
        with pytest.raises(TwiggyError):
            await auth.verify_token(conn, tokens["access_token"], "https://other.example/mcp")
        with pytest.raises(TwiggyError):
            await auth.verify_token(conn, tokens["access_token"])
    finally:
        await conn.close()


async def test_a_code_works_once_and_only_with_its_verifier(web):
    client_id = (await register(web)).json()["client_id"]
    token = await user_token(web)
    verifier, challenge = pkce()
    code = (await approve(web, token, client_id, challenge))["code"]
    assert (await exchange(web, client_id, code, pkce()[0])).json()["error"] == "invalid_grant"
    wrong = await exchange(web, client_id, code, verifier, "http://localhost:1/callback")
    assert wrong.status_code == 400
    assert (await exchange(web, client_id, code, verifier)).status_code == 200
    assert (await exchange(web, client_id, code, verifier)).json()["error"] == "invalid_grant"


async def test_a_refresh_token_is_replaced_every_time(web):
    client_id, _, _, tokens = await signed_in(web)

    async def refresh(value):
        form = {"grant_type": "refresh_token", "client_id": client_id, "refresh_token": value}
        return await web.post("/token", data=form)

    first = await refresh(tokens["refresh_token"])
    assert first.status_code == 200
    assert first.json()["refresh_token"] != tokens["refresh_token"]
    assert (await refresh(tokens["refresh_token"])).json()["error"] == "invalid_grant"
    assert (await list_tools(web, first.json()["access_token"])).status_code == 200
    # the old one came back, so the newer one is ended too
    assert (await refresh(first.json()["refresh_token"])).json()["error"] == "invalid_grant"


async def test_deny_sends_no_code(web):
    client_id = (await register(web)).json()["client_id"]
    back = await approve(web, await user_token(web), client_id, pkce()[1], approve=False)
    assert back == {"error": "access_denied", "state": "xyz"}


@pytest.mark.parametrize(
    "redirect",
    [
        "https://evil.example/cb",
        "https://claude.ai.evil.example/api/mcp/auth_callback",
        "https://claude.ai/api/mcp/auth_callback?next=https://evil.example",
        "http://localhost.evil.example/callback",
        "http://localhost@evil.example/callback",
    ],
)
async def test_registration_refuses_other_redirects(web, redirect):
    r = await register(web, redirect)
    assert r.status_code == 400 and r.json()["error"] == "invalid_redirect_uri"


async def test_a_client_is_never_given_a_secret(web):
    r = await register(web, token_endpoint_auth_method="client_secret_post")
    assert r.json()["token_endpoint_auth_method"] == "none" and "client_secret" not in r.json()


async def test_with_oauth_off_there_is_nothing_to_sign_in_to():
    async with httpx.AsyncClient(transport=httpx.ASGITransport(main_app), base_url=BASE) as c:
        for path in ("/authorize", "/.well-known/oauth-authorization-server"):
            assert (await c.get(path)).status_code == 404
        r = await c.post("/mcp", json={})
        assert r.headers["www-authenticate"] == "Bearer"


async def test_test_tokens_still_work_with_oauth_on(web):
    token = await user_token(web)
    assert (await list_tools(web, token)).status_code == 200
    who = {"Authorization": f"Bearer {token}"}
    assert (await web.get("/api/me", headers=who)).status_code == 200


async def test_a_client_may_ask_for_any_scope(web):
    client_id = (await register(web)).json()["client_id"]
    verifier, challenge = pkce()
    token = await user_token(web)
    back = await approve(web, token, client_id, challenge, scope="mcp offline_access")
    tokens = (await exchange(web, client_id, back["code"], verifier)).json()
    form = {"grant_type": "refresh_token", "client_id": client_id}
    again = await web.post("/token", data={**form, "refresh_token": tokens["refresh_token"]})
    assert again.status_code == 200


async def test_the_consent_page_cannot_be_framed(web):
    assert (await web.get("/connect")).headers["x-frame-options"] == "DENY"


@pytest.mark.parametrize(
    ("env", "on"),
    [
        ({}, False),
        ({"OAUTH_ENABLED": "1"}, False),
        ({"OAUTH_ENABLED": "1", "PUBLIC_URL": "example.com"}, False),
        ({"OAUTH_ENABLED": "1", "PUBLIC_URL": "http://example.com"}, False),
        ({"OAUTH_ENABLED": "1", "PUBLIC_URL": "https://example.com"}, True),
    ],
)
def test_oauth_needs_the_switch_and_an_https_address(env, on):
    assert config._oauth_on(env) is on
