"""Genie routes (contracts/http_api.md "Genie", sse_events.md). Owner: genie.

Thin adapters: auth, ownership and rate checks happen BEFORE the stream starts, so they can
return real HTTP errors; everything after is the agent's SSE stream.
"""

import logging
import os
import uuid
from typing import Annotated, Literal
from uuid import UUID

import anyio
import psycopg
from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app import auth, db, preferences, services
from app import models as m
from app.errors import TwiggyError
from app.genie.rewrite import ESTIMATE_USD, names_near, rewrite
from app.genie.runtime import Runtime, get_runtime
from app.genie.settings import genie_settings, resolve_backend
from app.genie.sse import fmt, order_events
from app.genie.store import SqlSpend

router = APIRouter(prefix="/api")
log = logging.getLogger(__name__)
rewrite_limiter = auth.RateLimiter(20)  # spoken messages per user per minute

User = Annotated[m.UserCtx, Depends(auth.current_user)]
Conn = Annotated[psycopg.AsyncConnection, Depends(db.get_conn)]
Connector = Annotated[db.Connector, Depends(db.get_connector)]
Rt = Annotated[Runtime, Depends(get_runtime)]
SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}


class ChatIn(BaseModel):
    conversation_id: UUID | None = None
    message: str = Field(min_length=1, max_length=2000)
    voice: bool = False  # spoken, not typed (D75)


class RewriteIn(BaseModel):
    text: str = Field(min_length=1, max_length=500)


class FeedbackIn(BaseModel):
    message_id: int = Field(ge=1)
    rating: Literal[-1, 1]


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
    voice: bool = False,
) -> StreamingResponse:
    # Checks first, on a DB-only connection, so refusals are real HTTP errors (D35, D38).
    async with rt.store() as store:
        if conversation_id is None:
            await store.purge_old()
            cid = await store.create_conversation(user.id)
        else:
            cid = str(conversation_id)
            if not await store.owns(cid, user.id):  # also covers other users' ids (D35)
                raise TwiggyError("NOT_FOUND", "No such conversation.")
        # D88: no hourly limit for test tokens (graders); the eval daily spend cap still holds
        if (
            not user.is_test
            and await store.chats_last_hour(user.id) >= genie_settings.chats_per_hour
        ):
            raise TwiggyError(
                "RATE_LIMITED",
                "You've reached the hourly chat limit; try again a little later.",
                {"retry_after_s": 600},
            )
        lease = genie_settings.turn_deadline_s + 30  # outlives any turn that is still running
        if not await store.claim(cid, lease):
            raise TwiggyError("CONVERSATION_BUSY", "Genie is still answering your last message.")
        await store.log_chat(user.id)

    turn_id = uuid.uuid4().hex[:12]

    async def release() -> None:
        # Shielded: a client that disconnects cancels this task, and the lease must still go.
        with anyio.CancelScope(shield=True):
            try:
                async with rt.store() as store:
                    await store.release(cid)
            except Exception:  # the lease expires by itself
                log.exception("could not release the conversation")

    async def gen():
        last = None  # done/error is held back until the lease is free
        try:
            # The MCP session holds anyio cancel scopes, which must open and close in the SAME
            # task. Starlette runs this generator in the response task, so open it here, not
            # in the request handler (found by the first real run; fakes can't catch it).
            async with rt.session(user, token, base_url) as s:
                yield fmt("turn_start", {"conversation_id": cid, "turn_id": turn_id})
                async for event, data in s.agent.run_turn(
                    cid, s.user, message, confirm_button=confirm, turn_id=turn_id, voice=voice
                ):
                    if event in ("done", "error"):
                        last = fmt(event, data)
                    else:
                        yield fmt(event, data)
        except Exception:  # the stream must end with done or error (sse_events.md)
            log.exception("chat turn failed")
            last = fmt("error", {"code": "INTERNAL", "message": "Something went wrong."})
        finally:
            await release()
        if last:
            yield last

    return StreamingResponse(gen(), media_type="text/event-stream", headers=SSE_HEADERS)


@router.post("/chat")
async def chat(body: ChatIn, request: Request, user: User, rt: Rt) -> StreamingResponse:
    token = auth.bearer_token(request)
    base = str(request.base_url)
    return await _start_turn(
        rt, user, token, body.conversation_id, body.message, None, base, body.voice
    )


@router.post("/voice/rewrite")
async def voice_rewrite(body: RewriteIn, user: User, conn: Conn, rt: Rt) -> dict:
    """D81: fix mishearings before the words are shown. Falls back to the words as heard."""
    rewrite_limiter.check(user.id)
    spend = SqlSpend(conn, genie_settings)
    if not await spend.reserve(user.id, user.is_test, ESTIMATE_USD):
        return {"text": body.text}
    backend = resolve_backend(os.environ.get("GENIE_BACKEND"), os.environ.get("ANTHROPIC_API_KEY"))
    text = await rewrite(
        body.text,
        await names_near(conn, user),
        backend=backend,
        client=rt.client,
        cli_model=genie_settings.cli_model,
    )
    return {"text": text}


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


@router.delete("/conversations")
async def delete_conversations(user: User, rt: Rt) -> dict:
    """Delete every chat of this user (D64). Orders are untouched."""
    async with rt.store() as store:
        return {"deleted": await store.delete_conversations(user.id)}


@router.post("/feedback")
async def feedback(body: FeedbackIn, user: User, rt: Rt) -> dict:
    async with rt.store() as store:
        if not await store.add_feedback(user.id, body.message_id, body.rating):
            raise TwiggyError("NOT_FOUND", "No such reply.")
    return {"ok": True}


@router.get("/preferences")
async def get_preferences(user: User, conn: Conn) -> m.PreferenceOutput:
    return await preferences.get_preferences(conn, user.id)


@router.delete("/preferences/{item}")
async def forget_preference(item: str, user: User, conn: Conn) -> m.PreferenceOutput:
    q = m.SavePreferenceInput(item=item, sentiment="forget")
    return await preferences.save_preference(conn, user, q)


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
