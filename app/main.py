"""FastAPI entrypoint. Owner: core (routes); mcp mounts /mcp; genie adds /api/chat."""

import time
from pathlib import Path

import psycopg
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from starlette.datastructures import MutableHeaders
from starlette.routing import Route

from app import db, oauth
from app.config import settings
from app.errors import TwiggyError, bad_text
from app.mcp_server import mcp_app
from app.routes import auth as auth_routes
from app.routes import bonus as bonus_routes
from app.routes import chat as chat_routes
from app.routes import commerce as commerce_routes

app = FastAPI(title="Twiggy Genie", version="0.1.0")
# mcp: an exact /mcp route (a Mount would 307 to /mcp/); the ASGI app gates auth itself.
app.router.routes.append(Route("/mcp", endpoint=mcp_app, methods=["GET", "POST", "DELETE"]))


class NoFraming:
    """No other site may show a page of ours inside its own (clickjacking). Plain ASGI, so
    the chat stream is passed through untouched."""

    def __init__(self, inner):
        self.inner = inner

    async def __call__(self, scope, receive, send):
        async def add_headers(message):
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                headers["x-frame-options"] = "DENY"
                headers["content-security-policy"] = "frame-ancestors 'none'"
            await send(message)

        await self.inner(scope, receive, add_headers if scope["type"] == "http" else send)


app.add_middleware(NoFraming)


@app.exception_handler(TwiggyError)
async def twiggy_error(_: Request, exc: TwiggyError) -> JSONResponse:
    return JSONResponse(exc.to_dict(), status_code=exc.http_status)


@app.exception_handler(RequestValidationError)
async def validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
    """FastAPI's own 422 body is {"detail": [...]}; the contract wants the error envelope.

    Only location and message are returned: pydantic's error items also carry the rejected
    `input`, which for signup or login would echo the password back.
    """
    fields = [
        {"loc": [str(p) for p in e.get("loc", ())], "msg": e.get("msg", "")} for e in exc.errors()
    ]
    err = TwiggyError("VALIDATION", "Request failed validation.", {"errors": fields})
    return JSONResponse(err.to_dict(), status_code=err.http_status)


@app.exception_handler(ValidationError)
async def input_error(request: Request, exc: ValidationError) -> JSONResponse:
    """Routes that build a tool input from the path or query (e.g. an over-long id). A
    ValidationError from anything else is our fault, so it stays a 500."""
    if not exc.title.endswith(("Input", "In")):
        return await unexpected_error(request, exc)
    fields = [{"loc": [str(p) for p in e["loc"]], "msg": e["msg"]} for e in exc.errors()]
    err = TwiggyError("VALIDATION", "Request failed validation.", {"errors": fields})
    return JSONResponse(err.to_dict(), status_code=err.http_status)


@app.exception_handler(psycopg.DataError)
async def data_error(request: Request, exc: psycopg.DataError) -> JSONResponse:
    if err := bad_text(exc):
        return JSONResponse(err.to_dict(), status_code=err.http_status)
    return await unexpected_error(request, exc)


@app.exception_handler(Exception)
async def unexpected_error(_: Request, exc: Exception) -> JSONResponse:
    """Any unhandled fault: the contract's INTERNAL envelope, with no details leaked
    (mcp_tools.md). The traceback still goes to the server log."""
    err = TwiggyError("INTERNAL", "Something went wrong on our side.")
    return JSONResponse(err.to_dict(), status_code=err.http_status)


app.include_router(auth_routes.router)
app.include_router(commerce_routes.router)
app.include_router(bonus_routes.router)  # D42-D48: usual, suggestions, groups
app.include_router(chat_routes.router)  # T3: Genie (/api/chat, /api/conversations, order events)


@app.get("/api/health")
async def health() -> JSONResponse:
    """Liveness plus a real DB round trip (contracts/http_api.md): { ok, db_ms, version }."""
    start = time.perf_counter()
    try:
        conn = await db.connect()
        try:
            await conn.execute("SELECT 1")
        finally:
            await conn.close()
    except Exception:  # any DB failure means "not healthy"; never leak the DSN or driver text
        return JSONResponse({"ok": False, "db_ms": None, "version": app.version}, status_code=503)
    db_ms = round((time.perf_counter() - start) * 1000, 1)
    return JSONResponse({"ok": True, "db_ms": db_ms, "version": app.version})


if settings.oauth_enabled:  # D85: Claude / ChatGPT sign-in; off unless switched on
    oauth.install(app)


# Frontend (step 9) --------------------------------------------------------------------------
# MUST STAY THE LAST LINES OF THIS FILE. Starlette matches routes in registration order, so
# every real route (REST here, T2's /mcp mount, T3's /api/chat) has to be registered above.
# tests/core/test_frontend.py fails if anything is added after it.

WEB_DIST = Path(__file__).resolve().parents[1] / "web" / "dist"
API_PREFIX_GUARDS = (
    "/api/{rest:path}",
    "/mcp",
    "/mcp/{rest:path}",
    "/.well-known/{rest:path}",  # OAuth paths must never answer with index.html
    "/authorize",
    "/token",
    "/register",
)
_ALL_METHODS = ["GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]


async def _no_such_api_route(request: Request) -> JSONResponse:
    err = TwiggyError("NOT_FOUND", f"No such endpoint: {request.method} {request.url.path}")
    return JSONResponse(err.to_dict(), status_code=err.http_status)


def mount_frontend(app: FastAPI, directory: Path) -> bool:
    """Serve the web app's static build, with index.html for browser navigations (SPA).

    First, normal routes for every /api/* and /mcp path that nothing above matched: they
    answer with the contract's NOT_FOUND envelope, so an API or MCP client can never receive
    index.html, even with `Accept: text/html`. Returns False (guards only) while the build
    doesn't exist, e.g. before T3's web app is built, instead of crashing at import.
    """
    for path in API_PREFIX_GUARDS:
        app.add_api_route(path, _no_such_api_route, methods=_ALL_METHODS, include_in_schema=False)
    if not (directory / "index.html").is_file():
        return False
    app.frontend("/", directory=directory, fallback="index.html", check_dir=False)
    return True


mount_frontend(app, WEB_DIST)
