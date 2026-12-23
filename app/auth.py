"""Passwords, JWTs and the request's user (D4). Owner: core.

verify_token is the one gate for both REST (FastAPI dependency) and /mcp (bearer check).
"""

import asyncio
import time
import uuid
from collections import deque
from datetime import UTC, datetime, timedelta
from typing import Annotated

import jwt
import psycopg
from argon2 import PasswordHasher
from argon2.exceptions import Argon2Error, InvalidHashError
from fastapi import Depends, Request

from app import db
from app.config import settings
from app.errors import TwiggyError
from app.models import UserCtx

ALGORITHM = "HS256"
DEV_SECRET = "dev-only-secret-change-me"
_hasher = PasswordHasher()  # argon2id with the library's default cost parameters


# --- passwords -------------------------------------------------------------------------------


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def check_password(password_hash: str, password: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except (Argon2Error, InvalidHashError):  # mismatch or a corrupt hash: both mean "no"
        return False


# Login with an unknown email still pays for one argon2 verify, against this hash, so the
# response time doesn't reveal which emails have accounts.
_DUMMY_HASH = _hasher.hash(uuid.uuid4().hex)


async def check_password_async(password_hash: str | None, password: str) -> bool:
    """argon2 is CPU-bound and blocking; run it off the event loop."""
    ok = await asyncio.to_thread(check_password, password_hash or _DUMMY_HASH, password)
    return ok and password_hash is not None


async def hash_password_async(password: str) -> str:
    return await asyncio.to_thread(hash_password, password)


# --- tokens ----------------------------------------------------------------------------------


def _secret() -> str:
    # On Vercel, a missing JWT_SECRET would mean anyone can mint tokens with the public default.
    if settings.on_vercel and settings.jwt_secret == DEV_SECRET:
        raise TwiggyError("INTERNAL", "Server misconfigured.")
    return settings.jwt_secret


def issue_token(user_id: str, hours: int) -> tuple[str, str]:
    """Returns (jwt, expires_at_iso)."""
    now = datetime.now(UTC)
    exp = now + timedelta(hours=hours)
    claims = {"sub": user_id, "iat": int(now.timestamp()), "exp": int(exp.timestamp())}
    return jwt.encode(claims, _secret(), algorithm=ALGORITHM), exp.isoformat()


def _unauthorized() -> TwiggyError:
    # One message for every failure: the caller learns nothing about which check failed.
    return TwiggyError("UNAUTHORIZED", "Missing, invalid or expired token.")


USER_CTX_SQL = """
SELECT u.id::text AS id, u.diet, u.allergens, u.unverifiable_allergens, u.default_budget,
       u.city, l.lat, l.lng, l.name AS locality, u.address_line, u.is_eval
FROM users u JOIN localities l ON l.id = u.locality_id
WHERE u.id = %s
"""


def delivery_label(row: dict) -> str:
    """'12 MG Road, Koramangala, Bengaluru', or 'City Centre, Pune' with no address line."""
    parts = [row.get("address_line"), row["locality"], row["city"]]
    return ", ".join(p.strip() for p in parts if p and p.strip())


async def load_user(conn: psycopg.AsyncConnection, user_id: str) -> UserCtx | None:
    cur = await conn.execute(USER_CTX_SQL, (user_id,))
    row = await cur.fetchone()
    if row is None:
        return None
    return UserCtx(
        id=row["id"],
        diet=row["diet"],
        allergens=list(row["allergens"]),
        unverifiable_allergens=list(row["unverifiable_allergens"]),
        default_budget=row["default_budget"],
        city=row["city"],
        lat=row["lat"],
        lng=row["lng"],
        delivery_label=delivery_label(row),
        is_test=row["is_eval"],
    )


async def verify_token(conn, token: str, audience: str | None = None) -> UserCtx:
    """Decode the JWT, load the user, return UserCtx. Raises TwiggyError('UNAUTHORIZED').

    `audience` is what /mcp accepts from OAuth tokens (D85). A token with no `aud` is a
    web or test token and works everywhere. A token with an `aud` works only where that exact
    value is expected, so an outside app's token is refused by the REST API."""
    try:
        claims = jwt.decode(
            token,
            _secret(),
            algorithms=[ALGORITHM],  # pinned: rejects alg=none and algorithm-confusion tokens
            options={"require": ["exp", "iat", "sub"], "verify_aud": False},
        )
        if "aud" in claims and (audience is None or claims["aud"] != audience):
            raise _unauthorized()
        user_id = str(uuid.UUID(claims["sub"]))  # a non-UUID sub never reaches the SQL
    except (jwt.PyJWTError, ValueError, TypeError) as e:
        raise _unauthorized() from e
    user = await load_user(conn, user_id)
    if user is None:  # deleted user, or a token from another deployment's secret
        raise _unauthorized()
    return user


def bearer_token(request: Request) -> str:
    """The token from `Authorization: Bearer <jwt>` (scheme case-insensitive), or 401."""
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise _unauthorized()
    return token.strip()


async def current_user(
    request: Request, conn: Annotated[psycopg.AsyncConnection, Depends(db.get_conn)]
) -> UserCtx:
    """FastAPI dependency for every authenticated REST route."""
    return await verify_token(conn, bearer_token(request))


# --- rate limit ------------------------------------------------------------------------------


class RateLimiter:
    """Sliding one-minute window per key, in memory.

    Per serverless instance, not global: two warm instances each allow `limit`. That is
    enough to stop a runaway client and costs no DB round trip; the cost is recorded in
    docs/learning/files/app/auth.py.md. `limit = 0` turns it off (tests); `reset()` clears it.
    """

    def __init__(self, limit: int, window_s: float = 60.0):
        self.limit = limit
        self.window_s = window_s
        self._hits: dict[str, deque[float]] = {}

    def reset(self) -> None:
        self._hits.clear()

    def check(self, key: str, now: float | None = None) -> None:
        if self.limit <= 0:
            return
        now = time.monotonic() if now is None else now
        hits = self._hits.setdefault(key, deque())
        while hits and hits[0] <= now - self.window_s:
            hits.popleft()
        if len(hits) >= self.limit:
            retry = max(1, int(hits[0] + self.window_s - now) + 1)
            raise TwiggyError(
                "RATE_LIMITED", "Too many requests; try again shortly.", {"retry_after_s": retry}
            )
        hits.append(now)
        if len(self._hits) > 10_000:  # bound memory: drop keys whose window has passed
            for k in [k for k, q in self._hits.items() if not q or q[-1] <= now - self.window_s]:
                del self._hits[k]


eval_token_limiter = RateLimiter(settings.rate_limit_per_min)
login_limiter = RateLimiter(settings.login_per_min)  # per IP: slows password guessing
signup_limiter = RateLimiter(settings.signup_per_min)  # per IP: slows mass fake accounts
mcp_limiter = RateLimiter(settings.mcp_per_min)  # per user: Genie calls /mcp from one address


def client_ip(request: Request) -> str:
    """The caller's IP. On Vercel the proxy is request.client, and Vercel overwrites
    x-real-ip / x-forwarded-for with the real client address, so a caller can't spoof them.
    Locally there is no proxy, so the headers are ignored (they would be spoofable)."""
    if settings.on_vercel:
        ip = request.headers.get("x-real-ip") or request.headers.get("x-forwarded-for", "")
        if ip:
            return ip.split(",")[0].strip()
    return request.client.host if request.client else "unknown"
