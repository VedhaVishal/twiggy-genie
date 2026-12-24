"""OAuth 2.1 for outside AI apps (D85): Claude or ChatGPT sign a Twiggy user in and get a token
that works on /mcp only. Off unless OAUTH_ENABLED=1.

The protocol endpoints (/register, /authorize, /token, metadata) are the MCP SDK's own handlers;
they check PKCE, the redirect URI and the grant. This module is the storage behind them, the
redirect allowlist, and the consent step the user sees in the web app at /connect.

Nothing secret is stored: request ids, codes and refresh tokens are random, and only their
SHA-256 is kept. Access tokens are one-hour JWTs whose audience is this server's /mcp.
"""

import hashlib
import json
import re
import secrets
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated, Any

import jwt
from fastapi import APIRouter, Depends, FastAPI
from fastapi.responses import FileResponse
from mcp.server.auth.provider import (
    AuthorizationCode,
    AuthorizationParams,
    AuthorizeError,
    RefreshToken,
    RegistrationError,
    TokenError,
    construct_redirect_uri,
)
from mcp.server.auth.routes import create_auth_routes, create_protected_resource_routes
from mcp.server.auth.settings import ClientRegistrationOptions
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken
from psycopg.types.json import Jsonb
from pydantic import AnyHttpUrl, BaseModel, Field
from starlette.responses import JSONResponse
from starlette.routing import Route

from app import auth, db
from app import models as m
from app.config import settings
from app.errors import TwiggyError

ACCESS_SECONDS = 3600
CODE_SECONDS = 300
REQUEST_SECONDS = 600
REFRESH_DAYS = 30

# Where a sign-in may send the user back to. Anything else is refused at registration.
_REDIRECTS = re.compile(
    r"https://claude\.(ai|com)/api/mcp/auth_callback"
    r"|https://chatgpt\.com/connector_platform_oauth_redirect"
    r"|https://chatgpt\.com/connector/oauth/[A-Za-z0-9_-]+"
    r"|http://(localhost|127\.0\.0\.1)(:\d{1,5})?(/[A-Za-z0-9_\-./]*)?"
)

limiter = auth.RateLimiter(30)  # register / authorize / token, per IP per minute


def public_url() -> str:
    """The address clients know this server by. Configured, never taken from the request."""
    return settings.public_url.rstrip("/")


def resource() -> str:
    return f"{public_url()}/mcp"


def challenge() -> str:
    """The WWW-Authenticate value on a 401 from /mcp."""
    if not settings.oauth_enabled:
        return "Bearer"
    url = f"{public_url()}/.well-known/oauth-protected-resource/mcp"
    return f'Bearer resource_metadata="{url}"'


def redirect_allowed(uri: str) -> bool:
    return bool(_REDIRECTS.fullmatch(uri))


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


async def _one(sql: str, *args: Any) -> dict | None:
    conn = await db.connect()
    try:
        cur = await conn.execute(sql, args)
        return await cur.fetchone() if cur.description else None
    finally:
        await conn.close()


class _Code(AuthorizationCode):
    user_id: str


class _Refresh(RefreshToken):
    user_id: str


async def _issue(client_id: str, user_id: str, scopes: list[str]) -> OAuthToken:
    now = datetime.now(UTC)
    claims = {
        "sub": user_id,
        "aud": resource(),
        "client_id": client_id,
        "iat": int(now.timestamp()),
        "exp": int(now.timestamp()) + ACCESS_SECONDS,
    }
    refresh = secrets.token_urlsafe(32)
    await _one(
        "INSERT INTO oauth_refresh_tokens (token_hash, client_id, user_id, scopes, expires_at) "
        "VALUES (%s, %s, %s::uuid, %s, %s)",
        _digest(refresh),
        client_id,
        user_id,
        scopes,
        now + timedelta(days=REFRESH_DAYS),
    )
    return OAuthToken(
        access_token=jwt.encode(claims, auth._secret(), algorithm=auth.ALGORITHM),
        token_type="Bearer",
        expires_in=ACCESS_SECONDS,
        refresh_token=refresh,
        scope=" ".join(scopes) or None,
    )


class _Client(OAuthClientInformationFull):
    def validate_scope(self, requested_scope: str | None) -> list[str] | None:
        # Twiggy has no scopes. Some clients still send one; refusing it would block sign-in.
        return requested_scope.split() if requested_scope else None


class Provider:
    """What the SDK handlers call."""

    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        row = await _one("SELECT info FROM oauth_clients WHERE client_id = %s", client_id)
        return _Client.model_validate(row["info"]) if row else None

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        uris = [str(u) for u in client_info.redirect_uris or []]
        if not uris or not all(redirect_allowed(u) for u in uris):
            raise RegistrationError("invalid_redirect_uri", "This redirect URI is not allowed.")
        # Every client is public (PKCE only), so there is no client secret to keep. The SDK
        # returns this same object to the client, which learns it has no secret.
        client_info.token_endpoint_auth_method = "none"
        client_info.client_secret = None
        client_info.client_secret_expires_at = None
        if client_info.client_name:
            client_info.client_name = client_info.client_name[:80]
        await _one(
            "INSERT INTO oauth_clients (client_id, info) VALUES (%s, %s)",
            client_info.client_id,
            Jsonb(client_info.model_dump(mode="json", exclude_none=True)),
        )

    async def authorize(
        self, client: OAuthClientInformationFull, params: AuthorizationParams
    ) -> str:
        """Park the request and send the browser to the consent page."""
        if params.resource and str(params.resource).rstrip("/") != resource():
            raise AuthorizeError("invalid_request", "Unknown resource.")
        request_id = secrets.token_urlsafe(32)
        await _one("DELETE FROM oauth_requests WHERE expires_at < now()")
        await _one(
            "INSERT INTO oauth_requests (request_hash, client_id, params, expires_at) "
            "VALUES (%s, %s, %s, now() + make_interval(secs => %s))",
            _digest(request_id),
            client.client_id,
            Jsonb(json.loads(params.model_dump_json())),
            REQUEST_SECONDS,
        )
        return f"{public_url()}/connect?request={request_id}"

    async def load_authorization_code(self, client, authorization_code: str) -> _Code | None:
        row = await _one(
            "SELECT client_id, user_id::text AS user_id, params, "
            "extract(epoch FROM expires_at)::float8 AS expires_at FROM oauth_codes "
            "WHERE code_hash = %s AND used_at IS NULL",
            _digest(authorization_code),
        )
        if not row:
            return None
        p = row["params"]
        return _Code(
            code=authorization_code,
            client_id=row["client_id"],
            user_id=row["user_id"],
            expires_at=row["expires_at"],
            scopes=p.get("scopes") or [],
            code_challenge=p["code_challenge"],
            redirect_uri=p["redirect_uri"],
            redirect_uri_provided_explicitly=p["redirect_uri_provided_explicitly"],
        )

    async def exchange_authorization_code(self, client, authorization_code: _Code) -> OAuthToken:
        # One statement checks and claims, so two requests with the same code can't both win.
        won = await _one(
            "UPDATE oauth_codes SET used_at = now() WHERE code_hash = %s AND used_at IS NULL "
            "AND expires_at > now() RETURNING 1 AS ok",
            _digest(authorization_code.code),
        )
        if not won:
            raise TokenError("invalid_grant", "authorization code already used")
        return await _issue(
            authorization_code.client_id, authorization_code.user_id, authorization_code.scopes
        )

    async def load_refresh_token(self, client, refresh_token: str) -> _Refresh | None:
        row = await _one(
            "SELECT client_id, user_id::text AS user_id, scopes, "
            "extract(epoch FROM expires_at)::bigint AS expires_at, "
            "revoked_at IS NOT NULL AS replaced FROM oauth_refresh_tokens WHERE token_hash = %s",
            _digest(refresh_token),
        )
        if not row:
            return None
        if row.pop("replaced"):
            # A replaced token coming back means two holders, one of them a thief. End every
            # refresh token this app holds for this user; the real owner signs in again.
            await _one(
                "UPDATE oauth_refresh_tokens SET revoked_at = now() WHERE client_id = %s "
                "AND user_id = %s::uuid AND revoked_at IS NULL",
                row["client_id"],
                row["user_id"],
            )
            return None
        return _Refresh(token=refresh_token, **row)

    async def exchange_refresh_token(self, client, refresh_token: _Refresh, scopes) -> OAuthToken:
        won = await _one(  # rotate: the old token dies in the same step
            "UPDATE oauth_refresh_tokens SET revoked_at = now() WHERE token_hash = %s "
            "AND revoked_at IS NULL AND expires_at > now() RETURNING 1 AS ok",
            _digest(refresh_token.token),
        )
        if not won:
            raise TokenError("invalid_grant", "refresh token already used")
        return await _issue(refresh_token.client_id, refresh_token.user_id, scopes)


# --- the consent step, called by the web app with the user's own token -------------------------

router = APIRouter(prefix="/api/oauth")

User = Annotated[m.UserCtx, Depends(auth.current_user)]

_EXPIRED = "This sign-in link has expired. Start again from your assistant."


class Decision(BaseModel):
    request: str = Field(min_length=10, max_length=200)
    approve: bool


@router.get("/request")
async def pending(request: str, user: User) -> dict[str, str]:
    row = await _one(
        "SELECT c.info, r.params FROM oauth_requests r JOIN oauth_clients c USING (client_id) "
        "WHERE r.request_hash = %s AND r.expires_at > now()",
        _digest(request),
    )
    if not row:
        raise TwiggyError("NOT_FOUND", _EXPIRED)
    me = await _one("SELECT display_name, email::text AS email FROM users WHERE id = %s", user.id)
    return {
        # who is about to be connected: the browser's login, not the assistant's
        "account_name": me["display_name"] or "Test user",
        "account_email": me["email"] or "test account",
        "app_name": row["info"].get("client_name") or "An app",
        "redirect_host": AnyHttpUrl(row["params"]["redirect_uri"]).host or "",
    }


@router.post("/decision")
async def decide(body: Decision, user: User) -> dict[str, str]:
    row = await _one(  # the request can be answered once
        "DELETE FROM oauth_requests WHERE request_hash = %s AND expires_at > now() "
        "RETURNING client_id, params",
        _digest(body.request),
    )
    if not row:
        raise TwiggyError("NOT_FOUND", _EXPIRED)
    p = row["params"]
    if not body.approve:
        answer = {"error": "access_denied"}
    else:
        code = secrets.token_urlsafe(32)
        await _one("DELETE FROM oauth_codes WHERE expires_at < now() - interval '1 day'")
        await _one(
            "INSERT INTO oauth_codes (code_hash, client_id, user_id, params, expires_at) "
            "VALUES (%s, %s, %s::uuid, %s, to_timestamp(%s))",
            _digest(code),
            row["client_id"],
            user.id,
            Jsonb(p),
            time.time() + CODE_SECONDS,
        )
        answer = {"code": code}
    if p.get("state") is not None:
        answer["state"] = p["state"]
    return {"redirect_to": construct_redirect_uri(p["redirect_uri"], **answer)}


_INDEX = Path(__file__).resolve().parents[1] / "web" / "dist" / "index.html"


async def consent_page() -> FileResponse:
    """The web app's /connect. The Allow button must not be clickable inside another site."""
    headers = {"Content-Security-Policy": "frame-ancestors 'none'", "X-Frame-Options": "DENY"}
    return FileResponse(_INDEX, headers=headers)


class _Guard:
    """Rate limit on the endpoints a stranger can reach without signing in."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        ip = (scope.get("client") or ("unknown",))[0]
        headers = dict(scope.get("headers") or [])
        if settings.on_vercel and (real := headers.get(b"x-real-ip")):
            ip = real.decode("latin-1")
        try:
            limiter.check(ip)
        except TwiggyError:
            body = {"error": "temporarily_unavailable", "error_description": "Try again shortly."}
            await JSONResponse(body, status_code=429)(scope, receive, send)
            return
        await self.app(scope, receive, send)


def install(app: FastAPI) -> None:
    """Add the OAuth routes. Call only when enabled, before the frontend fallback."""
    issuer = AnyHttpUrl(public_url())
    routes = create_auth_routes(
        Provider(),
        issuer,
        client_registration_options=ClientRegistrationOptions(enabled=True),
    )
    for route in routes:
        if route.path in ("/register", "/authorize", "/token"):
            route.app = _Guard(route.app)
    protected = create_protected_resource_routes(AnyHttpUrl(resource()), [issuer])
    # Some clients look at the root form of the address, so serve it at both.
    root = Route(
        "/.well-known/oauth-protected-resource",
        endpoint=protected[0].endpoint,
        methods=["GET", "OPTIONS"],
    )
    app.router.routes.extend([*routes, *protected, root])
    app.include_router(router)
    app.add_api_route("/connect", consent_page, methods=["GET"], include_in_schema=False)
