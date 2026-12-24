"""D90: Sign in with Google, with our own key standing in for Google's."""

import dataclasses
import time
import uuid

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa

from app import config, google_login

pytestmark = pytest.mark.usefixtures("reference_db")

CLIENT = "test-client.apps.googleusercontent.com"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture(autouse=True)
def google(monkeypatch):
    on = dataclasses.replace(config.settings, google_client_id=CLIENT)
    monkeypatch.setattr(google_login, "settings", on)
    monkeypatch.setattr(google_login, "_signing_key", lambda _: KEY.public_key())


def token(email, key=KEY, **over):
    claims = {
        "iss": "https://accounts.google.com", "aud": CLIENT, "email": email,
        "email_verified": True, "name": "Gee", "exp": int(time.time()) + 600, **over,
    }  # fmt: skip
    return jwt.encode(claims, key, algorithm="RS256")


def email():
    return f"g-{uuid.uuid4().hex[:12]}@example.com"


async def profile(api):
    rows = (await api.get("/api/localities", params={"city": "Pune"})).json()
    return {"diet": "veg", "allergens": ["peanuts"], "city": "Pune", "locality_id": rows[0]["id"]}


async def test_first_sign_in_asks_for_the_profile_then_logs_in(api):
    who = email()
    first = await api.post("/api/auth/google", json={"credential": token(who)})
    assert first.json() == {"needs_profile": True, "email": who, "name": "Gee"}
    body = {"credential": token(who), **await profile(api)}
    made = await api.post("/api/auth/google", json=body)
    assert made.json()["user"]["allergens"] == ["peanut"]
    again = await api.post("/api/auth/google", json={"credential": token(who)})
    assert again.json()["user"]["id"] == made.json()["user"]["id"]


async def test_a_password_account_is_not_taken_over(api):
    who = email()
    body = {"email": who, "password": "correct horse", "display_name": "T", **await profile(api)}
    assert (await api.post("/api/auth/signup", json=body)).status_code == 200
    r = await api.post("/api/auth/google", json={"credential": token(who)})
    assert r.status_code == 409 and r.json()["error"]["code"] == "EMAIL_TAKEN"


@pytest.mark.parametrize(
    "over",
    [
        {"aud": "another-app"},
        {"iss": "https://evil.example"},
        {"email_verified": False},
        {"exp": 1},
        {"key": rsa.generate_private_key(public_exponent=65537, key_size=2048)},
    ],
)
async def test_a_bad_google_token_is_refused(api, over):
    r = await api.post("/api/auth/google", json={"credential": token(email(), **over)})
    assert r.status_code == 401


async def account(api, city):
    rows = (await api.get("/api/localities", params={"city": city})).json()
    body = {"email": email(), "password": "correct horse", "display_name": "T", "diet": "nonveg",
            "allergens": [], "city": city, "locality_id": rows[0]["id"]}  # fmt: skip
    made = (await api.post("/api/auth/signup", json=body)).json()
    return {"Authorization": f"Bearer {made['token']}"}


async def test_real_accounts_order_only_in_the_delivery_city(api):
    """D94. D0001 is in Bengaluru; R001 too. The city is checked before opening hours."""
    pune, chennai = await account(api, "Pune"), await account(api, "Chennai")
    solo = await api.post("/api/cart/items", headers=pune, json={"dish_id": "D0001"})
    assert solo.json()["error"]["code"] == "OUT_OF_CITY"

    code = (await api.post("/api/groups", headers=pune)).json()["join_code"]
    await api.post("/api/groups/join", headers=chennai, json={"code": code})
    added = await api.post(
        "/api/cart/items", headers=chennai, json={"dish_id": "D0001", "group_code": code}
    )
    assert added.json()["error"]["details"]["delivery_city"] == "Pune"
    listed = (await api.get(f"/api/groups/{code}/restaurants", headers=chennai)).json()
    assert listed["applied_profile_filters"]["city"] == "Pune"
    stranger = await account(api, "Pune")
    r = await api.get(f"/api/groups/{code}/restaurants", headers=stranger)
    assert r.json()["error"]["code"] == "GROUP_NOT_FOUND"
