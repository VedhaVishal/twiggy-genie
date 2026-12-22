"""Step 9: the web build is served, and /api/* and /mcp never get index.html (hard rule)."""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.responses import PlainTextResponse
from starlette.routing import Route

from app import main
from app.main import API_PREFIX_GUARDS, mount_frontend

HTML = {"Accept": "text/html,application/xhtml+xml"}


@pytest.fixture
def site(tmp_path):
    """A stand-in for T3's build: index.html and one asset."""
    (tmp_path / "assets").mkdir()
    (tmp_path / "index.html").write_text("<!doctype html><title>Genie</title>SPA-INDEX")
    (tmp_path / "assets" / "app.js").write_text("console.log('app')")
    return tmp_path


@pytest.fixture
def client(site):
    """A small app wired like app.main: API routes and an /mcp mount first, frontend last."""
    app = FastAPI()

    @app.get("/api/health")
    async def health():
        return {"ok": True}

    async def mcp_app(request):  # stands in for T2's Streamable HTTP endpoint
        return PlainTextResponse("mcp-endpoint")

    # Mirrors feat/mcp's app/main.py: an exact /mcp route (a Mount would 307 to /mcp/).
    app.router.routes.append(Route("/mcp", endpoint=mcp_app, methods=["GET", "POST", "DELETE"]))
    assert mount_frontend(app, site) is True
    return TestClient(app)


def test_spa_routes_and_assets_are_served(client):
    assert "SPA-INDEX" in client.get("/", headers=HTML).text
    assert "SPA-INDEX" in client.get("/orders/ord_123", headers=HTML).text  # deep link
    assert client.get("/assets/app.js").text == "console.log('app')"


@pytest.mark.parametrize("path", ["/api/health", "/mcp/", "/api/nope", "/api/x/y", "/mcp/x"])
def test_api_and_mcp_never_get_index_html(client, path):
    r = client.get(path, headers=HTML)
    assert "SPA-INDEX" not in r.text
    assert "text/html" not in r.headers.get("content-type", "")


def test_real_routes_still_win_over_the_guards(client):
    assert client.get("/api/health", headers=HTML).json() == {"ok": True}
    assert client.post("/mcp").text == "mcp-endpoint"  # MCP clients POST to exactly /mcp
    assert client.get("/mcp", headers=HTML).text == "mcp-endpoint"


def test_unknown_api_path_is_the_contract_404(client):
    r = client.post("/api/nope", json={})
    assert r.status_code == 404 and r.json()["error"]["code"] == "NOT_FOUND"


def test_missing_build_mounts_guards_only(tmp_path):
    app = FastAPI()
    assert mount_frontend(app, tmp_path / "missing") is False
    r = TestClient(app).get("/mcp", headers=HTML)
    assert r.status_code == 404 and r.json()["error"]["code"] == "NOT_FOUND"


def test_the_real_app_registers_the_frontend_last():
    """Anything registered after mount_frontend in app/main.py would be shadowed by the
    guards (Starlette matches in order). This fails if a later merge adds a route below it."""
    paths = [getattr(r, "path", None) for r in main.app.router.routes]
    guard_at = [i for i, p in enumerate(paths) if p == API_PREFIX_GUARDS[0]]
    assert len(guard_at) == 1, "mount_frontend must run exactly once"
    after = [p for p in paths[guard_at[0] + 1 :] if p not in API_PREFIX_GUARDS]
    frontend_only = all(p in (None, "", "/") for p in after)
    assert frontend_only, f"routes registered after the frontend guards: {after}"


def test_real_app_never_serves_html_on_api_or_mcp():
    c = TestClient(main.app)
    # Intent: never index.html. /mcp answers 404 until feat/mcp mounts it, then the bearer
    # gate's 401; either way a JSON error envelope, never the SPA.
    for path in ("/mcp", "/api/does-not-exist"):
        for method in ("GET", "OPTIONS"):
            r = c.request(method, path, headers=HTML)
            assert "text/html" not in r.headers.get("content-type", "")
            assert r.status_code in (401, 404)
            assert r.json()["error"]["code"] in {"UNAUTHORIZED", "NOT_FOUND"}
