"""Wiring for one chat request: DB connection, MCP session, Claude client, Agent. Owner: genie.

Routes ask a `Runtime` for a session, so tests can replace the whole thing with fakes.
"""

import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

import anthropic

from app import db, preferences, services
from app import models as m
from app.config import settings
from app.genie.agent import Agent, UserCtx, load_prompt
from app.genie.cli_agent import CliAgent
from app.genie.mcp_client import open_mcp
from app.genie.settings import GenieSettings, genie_settings, resolve_backend
from app.genie.store import SqlSpend, SqlStore


@dataclass
class Session:
    agent: Agent | CliAgent  # both expose run_turn (D41)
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


async def closed_now(conn: Any, user: m.UserCtx) -> str | None:
    """Set only when nothing near the user is open, so Genie says so before asking anything."""
    found = await services.search_restaurants(conn, user, m.SearchInput(limit=1))
    if found.restaurants or "closed right now" not in (found.note or ""):
        return None
    return found.note


async def cart_summary(conn: Any, user: m.UserCtx) -> dict[str, Any] | None:
    """What is already in the cart, so the model never stacks a new request on it blindly."""
    cart = (await services.view_cart(conn, user)).cart
    if not cart.lines:
        return None
    return {
        "lines": [
            {"name": i.name, "qty": i.qty, "unit_price": i.unit_price, "line_total": i.line_total}
            for i in cart.lines
        ],
        "total": cart.total,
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
            prefs = await preferences.get_preferences(conn, user.id)
            profile = {**profile_of(user), **prefs.model_dump()}
            profile["recent_orders"] = await preferences.recent_orders(conn, user.id)
            profile["cart"] = await cart_summary(conn, user)
            if note := await closed_now(conn, user):
                profile["closed_now"] = note
            ctx = UserCtx(user.id, profile, is_eval=await store.is_eval(user.id))
            url = resolve_mcp_url(os.environ.get("MCP_URL"), base_url, settings.mcp_url)
            spend = SqlSpend(conn, self.cfg)
            backend = resolve_backend(
                os.environ.get("GENIE_BACKEND"), os.environ.get("ANTHROPIC_API_KEY")
            )
            async with open_mcp(url, token) as mcp:
                if backend == "cli":  # D41: the author's local Claude Code, no API key
                    agent = CliAgent(mcp, store, spend, self.cfg, url, token, load_prompt())
                else:
                    agent = Agent(self.client(), mcp, store, spend, self.cfg, settings.genie_model)
                yield Session(agent, store, ctx)
        finally:
            await conn.close()


runtime = Runtime()


def get_runtime() -> Runtime:
    """FastAPI dependency; tests override it."""
    return runtime
