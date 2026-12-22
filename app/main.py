"""FastAPI entrypoint. Owner: core (routes); mcp mounts /mcp; genie adds /api/chat."""

import time

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app import db
from app.errors import TwiggyError

app = FastAPI(title="Twiggy Genie", version="0.1.0")


@app.exception_handler(TwiggyError)
async def twiggy_error(_: Request, exc: TwiggyError) -> JSONResponse:
    return JSONResponse(exc.to_dict(), status_code=exc.http_status)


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
