"""Sign in with Google (D90). The browser gets an ID token from Google; this checks it.

Off unless GOOGLE_CLIENT_ID is set. No client secret: the token is signed by Google, and the
audience check ties it to this app.
"""

import asyncio

import jwt

from app.config import settings
from app.errors import TwiggyError

CERTS_URL = "https://www.googleapis.com/oauth2/v3/certs"
ISSUERS = ("accounts.google.com", "https://accounts.google.com")

_keys = jwt.PyJWKClient(CERTS_URL, cache_keys=True, timeout=10)


def _signing_key(credential: str):
    return _keys.get_signing_key_from_jwt(credential).key


def _verify(credential: str) -> dict:
    claims = jwt.decode(
        credential,
        _signing_key(credential),
        algorithms=["RS256"],
        audience=settings.google_client_id,
        options={"require": ["exp", "aud", "iss", "email"]},
    )
    if claims["iss"] not in ISSUERS or claims.get("email_verified") is not True:
        raise jwt.InvalidTokenError("wrong issuer or unverified email")
    return claims


async def verify(credential: str) -> dict:
    """The verified claims (email, name), or 401."""
    if not settings.google_client_id:
        raise TwiggyError("NOT_FOUND", "Google sign-in is not turned on.")
    try:
        return await asyncio.to_thread(_verify, credential)  # fetches Google's keys
    except (jwt.PyJWTError, ValueError) as e:
        raise TwiggyError("UNAUTHORIZED", "Google sign-in failed. Please try again.") from e
