"""FastAPI entrypoint. Owner: core (routes); mcp mounts /mcp; genie adds /api/chat."""

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.routing import Route

from app.errors import TwiggyError
from app.mcp_server import mcp_app

app = FastAPI(title="Twiggy Genie", version="0.1.0")
# mcp: an exact /mcp route (a Mount would 307 to /mcp/); the ASGI app gates auth itself.
app.router.routes.append(Route("/mcp", endpoint=mcp_app, methods=["GET", "POST", "DELETE"]))


@app.exception_handler(TwiggyError)
async def twiggy_error(_: Request, exc: TwiggyError) -> JSONResponse:
    return JSONResponse(exc.to_dict(), status_code=exc.http_status)


@app.get("/api/health")
async def health() -> dict:
    # core: add the SELECT 1 DB check and db_ms (contracts/http_api.md)
    return {"ok": True, "version": app.version}
