"""FastAPI entrypoint. Owner: core (routes); mcp mounts /mcp; genie adds /api/chat."""

import time

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.routing import Route

from app import db
from app.errors import TwiggyError
from app.mcp_server import mcp_app
from app.routes import auth as auth_routes
from app.routes import commerce as commerce_routes

app = FastAPI(title="Twiggy Genie", version="0.1.0")
# mcp: an exact /mcp route (a Mount would 307 to /mcp/); the ASGI app gates auth itself.
app.router.routes.append(Route("/mcp", endpoint=mcp_app, methods=["GET", "POST", "DELETE"]))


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


@app.exception_handler(Exception)
async def unexpected_error(_: Request, exc: Exception) -> JSONResponse:
    """Any unhandled fault: the contract's INTERNAL envelope, with no details leaked
    (mcp_tools.md). The traceback still goes to the server log."""
    err = TwiggyError("INTERNAL", "Something went wrong on our side.")
    return JSONResponse(err.to_dict(), status_code=err.http_status)


app.include_router(auth_routes.router)
app.include_router(commerce_routes.router)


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
