"""Passwords, JWTs and the request's user (D4). Owner: core.

verify_token is the one gate for both REST (FastAPI dependency) and /mcp (bearer check).
"""

from app.models import UserCtx


def hash_password(password: str) -> str:
    raise NotImplementedError


def check_password(password_hash: str, password: str) -> bool:
    raise NotImplementedError


def issue_token(user_id: str, hours: int) -> tuple[str, str]:
    """Returns (jwt, expires_at_iso)."""
    raise NotImplementedError


async def verify_token(conn, token: str) -> UserCtx:
    """Decode the JWT, load the user, return UserCtx. Raises TwiggyError('UNAUTHORIZED')."""
    raise NotImplementedError
