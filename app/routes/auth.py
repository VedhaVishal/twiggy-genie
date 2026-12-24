"""Auth, profile, localities and the graders' eval token (contracts/http_api.md). Owner: core."""

from typing import Annotated, Any

import psycopg
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field, StringConstraints, field_validator

from app import auth, db, google_login
from app.config import CITIES, settings
from app.errors import TwiggyError
from app.guardrails import normalize_allergens
from app.models import Diet, UserCtx

router = APIRouter(prefix="/api")

Conn = Annotated[psycopg.AsyncConnection, Depends(db.get_conn)]
CurrentUser = Annotated[UserCtx, Depends(auth.current_user)]
EMAIL_PATTERN = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"  # shape only; we never send mail to it
Email = Annotated[
    str,
    StringConstraints(strip_whitespace=True, to_lower=True, max_length=254, pattern=EMAIL_PATTERN),
]
# Unknown allergies are stored as typed and shown to the model, so each one is short.
Allergen = Annotated[str, StringConstraints(max_length=40)]
_CITY_BY_KEY = {c.lower(): c for c in CITIES}


def canonical_city(value: str) -> str:
    """'bengaluru ' -> 'Bengaluru'. Stored canonical, because later lookups compare exactly."""
    city = _CITY_BY_KEY.get(value.strip().lower())
    if city is None:
        raise ValueError(f"city must be one of {', '.join(CITIES)}")
    return city


class _CityModel(BaseModel):
    @field_validator("city", check_fields=False)
    @classmethod
    def _city(cls, v: str | None) -> str | None:
        return None if v is None else canonical_city(v)


class EvalTokenIn(_CityModel):
    diet: Diet
    allergens: list[Allergen] = Field(default_factory=list, max_length=20)
    city: str
    budget: int | None = Field(None, gt=0)


class SignupIn(_CityModel):
    email: Email
    password: str = Field(min_length=8, max_length=256)
    display_name: str = Field(min_length=1, max_length=80)
    diet: Diet
    allergens: list[Allergen] = Field(default_factory=list, max_length=20)
    default_budget: int | None = Field(None, gt=0)
    city: str
    locality_id: int
    address_line: str | None = Field(None, max_length=200)


class LoginIn(BaseModel):
    email: Email
    password: str = Field(max_length=256)


class GoogleIn(_CityModel):
    """A Google ID token, plus the profile the first time (D90)."""

    credential: str = Field(min_length=20, max_length=4096)
    display_name: str | None = Field(None, min_length=1, max_length=80)
    diet: Diet | None = None
    allergens: list[Allergen] = Field(default_factory=list, max_length=20)
    default_budget: int | None = Field(None, gt=0)
    city: str | None = None
    locality_id: int | None = None
    address_line: str | None = Field(None, max_length=200)


class ProfileIn(_CityModel):
    display_name: str | None = Field(None, min_length=1, max_length=80)
    diet: Diet | None = None
    allergens: list[Allergen] | None = Field(None, max_length=20)
    default_budget: int | None = Field(None, gt=0)
    city: str | None = None
    locality_id: int | None = None
    address_line: str | None = Field(None, max_length=200)


USER_SQL = """
SELECT u.id::text AS id, u.email::text AS email, u.display_name, u.diet, u.allergens,
       u.unverifiable_allergens, u.default_budget, u.city, u.locality_id, l.name AS locality,
       u.address_line, u.is_eval, u.created_at
FROM users u JOIN localities l ON l.id = u.locality_id
WHERE u.id = %s
"""  # never selects password_hash


async def _user_out(conn: psycopg.AsyncConnection, user_id: str) -> dict[str, Any]:
    row = await (await conn.execute(USER_SQL, (user_id,))).fetchone()
    if row is None:
        raise TwiggyError("NOT_FOUND", "User not found.")
    row["created_at"] = row["created_at"].isoformat()
    return row


async def _check_locality(conn: psycopg.AsyncConnection, locality_id: int, city: str) -> None:
    """A locality from another city would put the user's point outside their city (D15)."""
    row = await (
        await conn.execute("SELECT city FROM localities WHERE id = %s", (locality_id,))
    ).fetchone()
    if row is None or row["city"] != city:
        raise TwiggyError(
            "VALIDATION",
            f"locality_id {locality_id} is not a locality in {city}.",
            {"field": "locality_id"},
        )


@router.post("/eval/token")
async def eval_token(body: EvalTokenIn, request: Request, conn: Conn) -> dict[str, Any]:
    """Graders' entry point: a fresh is_eval user at the city's City Centre (D15)."""
    auth.eval_token_limiter.check(auth.client_ip(request))
    allergens, unverifiable = normalize_allergens(body.allergens)  # D12 synonyms
    async with conn.transaction():
        row = await (
            await conn.execute(
                """
                INSERT INTO users (diet, allergens, unverifiable_allergens, default_budget,
                                   city, locality_id, is_eval)
                SELECT %s, %s, %s, %s, %s, id, true
                FROM localities WHERE city = %s AND name = 'City Centre'
                RETURNING id::text AS id
                """,
                (body.diet, allergens, unverifiable, body.budget, body.city, body.city),
            )
        ).fetchone()
    if row is None:  # the localities table isn't seeded: a server fault, not the caller's
        raise TwiggyError("INTERNAL", "Server not ready.")
    token, expires_at = auth.issue_token(row["id"], settings.eval_token_hours)
    return {
        "token": token,
        "user_id": row["id"],
        "expires_at": expires_at,
        "unverifiable_allergens": unverifiable,
    }


@router.post("/auth/signup")
async def signup(body: SignupIn, request: Request, conn: Conn) -> dict[str, Any]:
    auth.signup_limiter.check(auth.client_ip(request))
    await _check_locality(conn, body.locality_id, body.city)
    allergens, unverifiable = normalize_allergens(body.allergens)
    password_hash = await auth.hash_password_async(body.password)
    async with conn.transaction():
        row = await (
            await conn.execute(
                """
                INSERT INTO users (email, password_hash, display_name, diet, allergens,
                    unverifiable_allergens, default_budget, city, locality_id, address_line)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (email) DO NOTHING
                RETURNING id::text AS id
                """,
                (body.email, password_hash, body.display_name, body.diet, allergens,
                 unverifiable, body.default_budget, body.city, body.locality_id,
                 body.address_line),
            )
        ).fetchone()  # fmt: skip
    if row is None:
        raise TwiggyError("EMAIL_TAKEN", "An account with this email already exists.")
    token, _ = auth.issue_token(row["id"], settings.login_token_hours)
    return {"token": token, "user": await _user_out(conn, row["id"])}


@router.post("/auth/login")
async def login(body: LoginIn, request: Request, conn: Conn) -> dict[str, Any]:
    auth.login_limiter.check(auth.client_ip(request))
    row = await (
        await conn.execute(
            "SELECT id::text AS id, password_hash FROM users WHERE email = %s", (body.email,)
        )
    ).fetchone()
    # Always one argon2 verify (a dummy hash for unknown emails): same 401, similar timing.
    ok = await auth.check_password_async(row["password_hash"] if row else None, body.password)
    if not (row and ok):
        raise TwiggyError("UNAUTHORIZED", "Wrong email or password.")
    token, _ = auth.issue_token(row["id"], settings.login_token_hours)
    return {"token": token, "user": await _user_out(conn, row["id"])}


@router.get("/auth/config")
async def auth_config() -> dict[str, str | None]:
    """What the login page may offer."""
    return {"google_client_id": settings.google_client_id or None}


@router.post("/auth/google")
async def google_sign_in(body: GoogleIn, request: Request, conn: Conn) -> dict[str, Any]:
    """Log in with Google, or create the account once the profile is filled in. An email that
    has a password account is never linked: signup doesn't verify emails, so whoever made that
    account may not own the address."""
    auth.login_limiter.check(auth.client_ip(request))
    claims = await google_login.verify(body.credential)
    email = claims["email"].strip().lower()
    find = "SELECT id::text AS id, password_hash FROM users WHERE email = %s"
    row = await (await conn.execute(find, (email,))).fetchone()
    if row is not None and row["password_hash"] is not None:
        raise TwiggyError("EMAIL_TAKEN", "This email has a password account. Log in with it.")
    if row is None:
        name = body.display_name or str(claims.get("name") or "")[:80]
        if not (body.diet and body.city and body.locality_id):
            return {"needs_profile": True, "email": email, "name": name}
        await _check_locality(conn, body.locality_id, body.city)
        allergens, unverifiable = normalize_allergens(body.allergens)
        async with conn.transaction():
            await conn.execute(
                """
                INSERT INTO users (email, display_name, diet, allergens, unverifiable_allergens,
                    default_budget, city, locality_id, address_line)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (email) DO NOTHING
                """,
                (email, name or "You", body.diet, allergens, unverifiable, body.default_budget,
                 body.city, body.locality_id, body.address_line),
            )  # fmt: skip
        row = await (await conn.execute(find, (email,))).fetchone()
        if row["password_hash"] is not None:  # a password signup won the race
            raise TwiggyError("EMAIL_TAKEN", "This email has a password account. Log in with it.")
    token, _ = auth.issue_token(row["id"], settings.login_token_hours)
    return {"token": token, "user": await _user_out(conn, row["id"])}


@router.get("/me")
async def get_me(user: CurrentUser, conn: Conn) -> dict[str, Any]:
    return await _user_out(conn, user.id)


@router.put("/me")
async def put_me(body: ProfileIn, user: CurrentUser, conn: Conn) -> dict[str, Any]:
    changes = body.model_dump(exclude_unset=True)
    for field in ("diet", "city", "locality_id", "display_name"):  # NOT NULL in the schema
        if field in changes and changes[field] is None:
            raise TwiggyError("VALIDATION", f"{field} can't be null.", {"field": field})
    if "city" in changes or "locality_id" in changes:
        city = changes.get("city", user.city)
        if "locality_id" not in changes:
            raise TwiggyError(
                "VALIDATION", "Changing city needs a locality_id in that city.",
                {"field": "locality_id"},
            )  # fmt: skip
        await _check_locality(conn, changes["locality_id"], city)
        changes["city"] = city
    if "allergens" in changes:
        changes["allergens"], changes["unverifiable_allergens"] = normalize_allergens(
            changes["allergens"] or []
        )
    if changes:
        # column names come from ProfileIn's fixed fields, never from the request body's keys
        cols = ", ".join(f"{c} = %({c})s" for c in changes)
        await conn.execute(f"UPDATE users SET {cols} WHERE id = %(id)s", {**changes, "id": user.id})
    return await _user_out(conn, user.id)


@router.get("/localities")
async def localities(conn: Conn, city: str | None = None) -> list[dict[str, Any]]:
    if city is None:
        cur = await conn.execute("SELECT id, city, name FROM localities ORDER BY city, id")
    else:
        try:
            city = canonical_city(city)
        except ValueError as e:
            raise TwiggyError("VALIDATION", str(e), {"field": "city"}) from e
        cur = await conn.execute(
            "SELECT id, city, name FROM localities WHERE city = %s ORDER BY id", (city,)
        )
    return await cur.fetchall()
