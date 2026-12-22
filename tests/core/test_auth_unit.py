"""auth.py without a database: passwords, tokens, bearer parsing, rate limiter, 422 shape."""

import time
import uuid
from datetime import UTC, datetime, timedelta

import jwt
import pytest
from fastapi.testclient import TestClient

from app import auth, db
from app.config import settings
from app.errors import TwiggyError
from app.main import app
from app.routes.auth import canonical_city

# --- passwords -------------------------------------------------------------------------------


def test_hash_is_argon2id_and_verifies():
    h = auth.hash_password("correct horse")
    assert h.startswith("$argon2id$")
    assert auth.check_password(h, "correct horse")
    assert not auth.check_password(h, "wrong horse")


def test_corrupt_hash_is_a_no_not_a_crash():
    assert not auth.check_password("not-a-hash", "x")


async def test_unknown_email_path_still_verifies_and_says_no():
    assert await auth.check_password_async(None, "anything") is False


# --- tokens: every failure is the same 401 before any DB access ----------------------------


def _claims(**over):
    now = int(time.time())
    base = {"sub": str(uuid.uuid4()), "iat": now, "exp": now + 3600}
    base.update(over)
    return {k: v for k, v in base.items() if v is not None}


async def _assert_401(token: str):
    with pytest.raises(TwiggyError) as e:
        await auth.verify_token(conn=None, token=token)  # conn=None: must fail before the DB
    assert e.value.code == "UNAUTHORIZED" and e.value.http_status == 401
    assert e.value.message == "Missing, invalid or expired token."  # never says which check


def test_issue_token_has_sub_iat_exp_and_hs256():
    token, expires_at = auth.issue_token("6f1c0a4e-0000-4000-8000-000000000001", hours=24)
    assert jwt.get_unverified_header(token)["alg"] == "HS256"
    claims = jwt.decode(token, settings.jwt_secret, algorithms=["HS256"])
    assert claims["sub"] == "6f1c0a4e-0000-4000-8000-000000000001"
    assert claims["exp"] - claims["iat"] == 24 * 3600
    assert datetime.fromisoformat(expires_at) > datetime.now(UTC) + timedelta(hours=23)


async def test_expired_token():
    await _assert_401(jwt.encode(_claims(exp=int(time.time()) - 1), settings.jwt_secret))


async def test_alg_none_token():
    await _assert_401(jwt.encode(_claims(), key=None, algorithm="none"))


async def test_other_algorithm_with_the_right_secret():
    await _assert_401(jwt.encode(_claims(), settings.jwt_secret, algorithm="HS512"))


async def test_tampered_signature():
    token = jwt.encode(_claims(), settings.jwt_secret)
    head, body, sig = token.split(".")
    await _assert_401(f"{head}.{body}.{sig[:-2]}{'AA' if sig[-2:] != 'AA' else 'BB'}")


async def test_wrong_secret():
    await _assert_401(jwt.encode(_claims(), "someone-elses-secret-of-decent-length"))


async def test_missing_sub():
    await _assert_401(jwt.encode(_claims(sub=None), settings.jwt_secret))


async def test_missing_exp():
    await _assert_401(jwt.encode(_claims(exp=None), settings.jwt_secret))


async def test_non_uuid_sub():
    await _assert_401(jwt.encode(_claims(sub="1 OR 1=1"), settings.jwt_secret))


async def test_garbage():
    await _assert_401("not.a.jwt")


def test_refuses_the_dev_secret_on_vercel(monkeypatch):
    on_vercel = type(settings)(jwt_secret=auth.DEV_SECRET, on_vercel=True)
    monkeypatch.setattr(auth, "settings", on_vercel)
    with pytest.raises(TwiggyError) as e:
        auth.issue_token(str(uuid.uuid4()), 1)
    assert e.value.code == "INTERNAL"


# --- bearer header ---------------------------------------------------------------------------


class _Req:
    def __init__(self, value: str | None):
        self.headers = {} if value is None else {"authorization": value}


@pytest.mark.parametrize("value", ["Bearer abc", "bearer abc", "BEARER  abc "])
def test_bearer_accepts_any_case(value):
    assert auth.bearer_token(_Req(value)) == "abc"


@pytest.mark.parametrize("value", [None, "", "Bearer", "Bearer ", "Basic abc", "Token abc"])
def test_bearer_rejects(value):
    with pytest.raises(TwiggyError) as e:
        auth.bearer_token(_Req(value))
    assert e.value.code == "UNAUTHORIZED"


# --- rate limiter ----------------------------------------------------------------------------


def test_limiter_allows_60_then_429_then_slides():
    rl = auth.RateLimiter(60)
    for i in range(60):
        rl.check("1.2.3.4", now=100.0 + i * 0.1)
    with pytest.raises(TwiggyError) as e:
        rl.check("1.2.3.4", now=106.0)
    assert e.value.code == "RATE_LIMITED" and e.value.http_status == 429
    rl.check("5.6.7.8", now=106.0)  # other IPs unaffected
    rl.check("1.2.3.4", now=160.05)  # the first hit (t=100.0) has left the window


def test_limiter_reset_and_off():
    rl = auth.RateLimiter(1)
    rl.check("ip", now=0)
    with pytest.raises(TwiggyError):
        rl.check("ip", now=1)
    rl.reset()
    rl.check("ip", now=2)
    rl.limit = 0  # off: what trap tests use
    for _ in range(1000):
        rl.check("ip", now=3)


def test_client_ip_ignores_forwarded_headers_off_vercel():
    class R:
        headers = {"x-forwarded-for": "9.9.9.9", "x-real-ip": "9.9.9.9"}
        client = type("C", (), {"host": "127.0.0.1"})()

    assert not settings.on_vercel
    assert auth.client_ip(R()) == "127.0.0.1"


# --- city and the 422 envelope (no DB: get_conn is overridden) ------------------------------


@pytest.mark.parametrize(("raw", "city"), [("bengaluru", "Bengaluru"), (" PUNE ", "Pune")])
def test_canonical_city(raw, city):
    assert canonical_city(raw) == city


@pytest.fixture
def client_without_db():
    async def no_db():
        yield None

    app.dependency_overrides[db.get_conn] = no_db
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.pop(db.get_conn, None)


@pytest.mark.parametrize(
    "body",
    [
        {"diet": "veg", "city": "Bangalore"},  # not one of the 6
        {"diet": "vegan", "city": "Pune"},
        {"diet": "veg", "city": "Pune", "budget": 0},
        {"city": "Pune"},
    ],
)
def test_eval_token_422_uses_the_error_envelope(client_without_db, body):
    r = client_without_db.post("/api/eval/token", json=body)
    assert r.status_code == 422
    err = r.json()["error"]
    assert err["code"] == "VALIDATION" and err["details"]["errors"]


def test_422_never_echoes_the_password(client_without_db):
    r = client_without_db.post("/api/auth/signup", json={"email": "a@b.co", "password": "hunter2"})
    assert r.status_code == 422 and "hunter2" not in r.text


def test_me_without_token_is_401_envelope(client_without_db):
    r = client_without_db.get("/api/me")
    assert r.status_code == 401 and r.json()["error"]["code"] == "UNAUTHORIZED"
