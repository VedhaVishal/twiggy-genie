"""REST for the bonus features (contracts/http_api.md, D42-D48). Owner: core.

Thin adapters over app/usual.py, app/suggest.py and app/groups.py, the same functions the
MCP tools call, so every guardrail behaves identically on both front doors. The group cart
operations themselves go through the existing cart routes with `group_code`.
"""

import asyncio
import time
from typing import Annotated

import psycopg
from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse

from app import auth, db, groups, suggest, usual
from app import models as m
from app.genie.sse import fmt

router = APIRouter(prefix="/api")

Conn = Annotated[psycopg.AsyncConnection, Depends(db.get_conn)]
Connector = Annotated[db.Connector, Depends(db.get_connector)]
User = Annotated[m.UserCtx, Depends(auth.current_user)]

SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
STREAM_SECONDS = 25.0  # D2: short streams; the browser reopens them
POLL_SECONDS = 1.5


@router.get("/me/usual")
async def my_usual(user: User, conn: Conn) -> m.UsualOutput:
    return await usual.get_my_usual(conn, user)


@router.get("/suggestions/now")
async def suggestions_now(
    user: User, conn: Conn, q: Annotated[m.SuggestInput, Query()]
) -> m.SuggestOutput:
    return await suggest.suggest_for_now(conn, user, q)


@router.post("/groups")
async def create_group(user: User, conn: Conn) -> m.CreateGroupOutput:
    return await groups.create_group_order(conn, user)


@router.post("/groups/join")
async def join_group(
    body: m.JoinGroupInput, request: Request, user: User, conn: Conn
) -> m.JoinGroupOutput:
    auth.eval_token_limiter.check(auth.client_ip(request))  # shares the eval limit (D44)
    return await groups.join_group_order(conn, user, body)


@router.get("/groups/{code}")
async def view_group(code: str, user: User, conn: Conn) -> m.CartOutput:
    return await groups.view_group(conn, user, code)


@router.get("/groups/{code}/restaurants")
async def group_restaurants(code: str, user: User, conn: Conn) -> m.SearchOutput:
    return await groups.group_restaurants(conn, user, code)


@router.delete("/groups/{code}")
async def close_group(code: str, user: User, conn: Conn) -> m.JoinGroupOutput:
    return await groups.close_group(conn, user, code)


@router.get("/groups/{code}/events")
async def group_events(code: str, user: User, conn: Conn, connect: Connector) -> StreamingResponse:
    """sse_events.md: group_updated on every change, group_closed at PLACED/CLOSED/EXPIRED."""
    await groups.view_group(conn, user, code)  # GROUP_NOT_FOUND before the stream starts

    async def gen():
        c = await connect()  # the request's connection closes when the handler returns
        try:
            seen = None
            deadline = time.monotonic() + STREAM_SECONDS
            while True:
                marker = await groups.change_marker(c, code)
                if marker is None:
                    return
                if marker != seen:
                    seen = marker
                    snap = await groups.view_group(c, user, code)
                    yield fmt("group_updated", snap.model_dump(mode="json"))
                    if marker[1] != "OPEN":
                        yield fmt(
                            "group_closed", {"status": marker[1], "order_id": snap.group.order_id}
                        )
                        return
                if time.monotonic() >= deadline:
                    return
                await asyncio.sleep(POLL_SECONDS)
        finally:
            await c.close()

    return StreamingResponse(gen(), media_type="text/event-stream", headers=SSE_HEADERS)
