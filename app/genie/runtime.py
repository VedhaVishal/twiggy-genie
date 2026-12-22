"""Wiring for one chat request: DB connection, MCP session, Claude client, Agent. Owner: genie.

Routes ask a `Runtime` for a session, so tests can replace the whole thing with fakes.
"""

import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

import anthropic

from app import db
from app import models as m
from app.config import settings
from app.genie.agent import Agent, UserCtx
from app.genie.mcp_client import open_mcp
from app.genie.settings import GenieSettings, genie_settings
from app.genie.store import SqlSpend, SqlStore


@dataclass
class Session:
    agent: Agent
    store: Any  # SqlStore (or a test fake with the same methods)
    user: UserCtx


def profile_of(user: m.UserCtx) -> dict[str, Any]:
    """What the model may know about the user. No email, no address, no coordinates."""
    return {
        "diet": user.diet,
        "allergens": user.allergens,
        "unverifiable_allergens": user.unverifiable_allergens,
        "budget": user.default_budget,
        "city": user.city,
    }


def resolve_mcp_url(env_url: str | None, base_url: str | None, default: str) -> str:
    """Which /mcp Genie calls. MCP_URL wins (local runs, evals). Otherwise the app calls itself
    at the host the request came in on, so Vercel preview URLs need no setting."""
    if env_url:
        return env_url
    if base_url:
        return base_url.rstrip("/") + "/mcp"
    return default


class Runtime:
    def __init__(self, cfg: GenieSettings = genie_settings):
        self.cfg = cfg
        self._client: anthropic.AsyncAnthropic | None = None

    def client(self) -> anthropic.AsyncAnthropic:
        if self._client is None:  # D37: 60 s timeout, 2 SDK retries
            self._client = anthropic.AsyncAnthropic(
                timeout=self.cfg.model_timeout_s, max_retries=self.cfg.model_max_retries
            )
        return self._client

    @asynccontextmanager
    async def store(self) -> AsyncIterator[SqlStore]:
        conn = await db.connect()
        try:
            yield SqlStore(conn)
        finally:
            await conn.close()

    @asynccontextmanager
    async def session(
        self, user: m.UserCtx, token: str, base_url: str | None = None
    ) -> AsyncIterator[Session]:
        conn = await db.connect()
        try:
            store = SqlStore(conn)
            ctx = UserCtx(user.id, profile_of(user), is_eval=await store.is_eval(user.id))
            url = resolve_mcp_url(os.environ.get("MCP_URL"), base_url, settings.mcp_url)
            async with open_mcp(url, token) as mcp:
                agent = Agent(
                    self.client(),
                    mcp,
                    store,
                    SqlSpend(conn, self.cfg),
                    self.cfg,
                    settings.genie_model,
                )
                yield Session(agent, store, ctx)
        finally:
            await conn.close()


runtime = Runtime()


def get_runtime() -> Runtime:
    """FastAPI dependency; tests override it."""
    return runtime
