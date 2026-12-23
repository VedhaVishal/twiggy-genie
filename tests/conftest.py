"""Repo-wide test setup.

psycopg's async mode can't run on Windows' default ProactorEventLoop, so local runs on
Windows use the selector loop. Vercel (Linux) is unaffected.
"""

import asyncio
import sys

import pytest

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())


@pytest.fixture(autouse=True)
def _any_hour(monkeypatch):
    """Opening hours (D79) are off in tests, so results don't depend on when they run."""
    monkeypatch.setenv("ENFORCE_HOURS", "0")


@pytest.fixture(autouse=True)
def _no_request_limits():
    """The login, signup and /mcp limits are off in tests; the tests for them turn one on."""
    from app import auth

    limiters = (auth.login_limiter, auth.signup_limiter, auth.mcp_limiter)
    saved = [limiter.limit for limiter in limiters]
    for limiter in limiters:
        limiter.limit = 0
        limiter.reset()
    yield
    for limiter, limit in zip(limiters, saved, strict=True):
        limiter.limit = limit
        limiter.reset()
