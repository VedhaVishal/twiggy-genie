"""Genie routes (contracts/http_api.md "Genie", sse_events.md). Owner: genie.

Thin adapters: auth, ownership and rate checks happen BEFORE the stream starts, so they can
return real HTTP errors; everything after is the agent's SSE stream.
"""

import uuid
from typing import Annotated
from uuid import UUID

import psycopg
from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app import auth, db, services
from app import models as m
from app.errors import TwiggyError
from app.genie.runtime import Runtime, get_runtime
from app.genie.settings import genie_settings
from app.genie.sse import fmt, order_events

router = APIRouter(prefix="/api")

User = Annotated[m.UserCtx, Depends(auth.current_user)]
Conn = Annotated[psycopg.AsyncConnection, Depends(db.get_conn)]
Connector = Annotated[db.Connector, Depends(db.get_connector)]
Rt = Annotated[Runtime, Depends(get_runtime)]
SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}


class ChatIn(BaseModel):
    conversation_id: UUID | None = None
    message: str = Field(min_length=1, max_length=2000)


class ConfirmIn(BaseModel):
    conversation_id: UUID
    confirmation_id: str = Field(min_length=1, max_length=64)
    high_value_ack: bool = False


async def _start_turn(
    rt: Runtime,
    user: m.UserCtx,
    token: str,
    conversation_id: UUID | None,
    message: str | None,
    confirm: tuple[str, bool] | None,
    base_url: str,
) -> StreamingResponse:
    # Checks first, on a DB-only connection, so refusals are real HTTP errors (D35, D38).
    async with rt.store() as store:
        if conversation_id is None:
            cid = await store.create_conversation(user.id)
        else:
            cid = str(conversation_id)
            if not await store.owns(cid, user.id):  # also covers other users' ids (D35)
                raise TwiggyError("NOT_FOUND", "No such conversation.")
        if await store.chats_last_hour(user.id) >= genie_settings.chats_per_hour:
            raise TwiggyError(
                "RATE_LIMITED",
                "You've reached the hourly chat limit; try again a little later.",
                {"retry_after_s": 600},
            )

    turn_id = uuid.uuid4().hex[:12]

    async def gen():
        try:
            # The MCP session holds anyio cancel scopes, which must open and close in the SAME
            # task. Starlette runs this generator in the response task, so open it here, not
            # in the request handler (found by the first real run; fakes can't catch it).
            async with rt.session(user, token, base_url) as s:
                yield fmt("turn_start", {"conversation_id": cid, "turn_id": turn_id})
                async for event, data in s.agent.run_turn(
                    cid, s.user, message, confirm_button=confirm, turn_id=turn_id
                ):
                    yield fmt(event, data)
        except Exception:  # the stream must end with done or error (sse_events.md)
            yield fmt("error", {"code": "INTERNAL", "message": "Something went wrong."})

    return StreamingResponse(gen(), media_type="text/event-stream", headers=SSE_HEADERS)


@router.post("/chat")
async def chat(body: ChatIn, request: Request, user: User, rt: Rt) -> StreamingResponse:
    token = auth.bearer_token(request)
    base = str(request.base_url)
    return await _start_turn(rt, user, token, body.conversation_id, body.message, None, base)


@router.post("/chat/confirm")
async def chat_confirm(body: ConfirmIn, request: Request, user: User, rt: Rt) -> StreamingResponse:
    """The UI's Confirm button: equivalent to the user typing "yes" (P4, D34)."""
    token = auth.bearer_token(request)
    confirm = (body.confirmation_id, body.high_value_ack)
    base = str(request.base_url)
    return await _start_turn(rt, user, token, body.conversation_id, None, confirm, base)


@router.get("/conversations/{conversation_id}")
async def conversation(conversation_id: UUID, user: User, rt: Rt) -> dict:
    cid = str(conversation_id)
    async with rt.store() as store:
        if not await store.owns(cid, user.id):
            raise TwiggyError("NOT_FOUND", "No such conversation.")
        return {"conversation_id": cid, "messages": await store.history(cid)}


@router.get("/orders/{order_id}/events")
async def order_status_events(
    order_id: str, user: User, conn: Conn, connect: Connector
) -> StreamingResponse:
    q = m.TrackInput(order_id=order_id)
    await services.track_order(conn, user, q)  # 404 before the stream starts

    async def gen():
        # The stream outlives the request, so it opens its own connection, through the same
        # dependency core's group stream uses (the test fixtures point it at the test DB).
        c = await connect()
        try:

            async def track() -> dict:
                t = await services.track_order(c, user, q)
                return {
                    "order_id": t.order_id,
                    "status": t.status,
                    "eta_remaining_minutes": t.eta_remaining_minutes,
                }

            async for event, data in order_events(track):
                yield fmt(event, data)
        finally:
            await c.close()

    return StreamingResponse(gen(), media_type="text/event-stream", headers=SSE_HEADERS)
