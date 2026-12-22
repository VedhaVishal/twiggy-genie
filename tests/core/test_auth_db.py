"""Auth routes end to end on the test DB (TEST_DATABASE_URL only; skipped without it)."""

import uuid

import pytest

from app import auth

pytestmark = pytest.mark.usefixtures("reference_db")


def _email() -> str:
    return f"t-{uuid.uuid4().hex[:12]}@example.com"


async def _bengaluru_locality(api, name="Koramangala") -> int:
    r = await api.get("/api/localities", params={"city": "bengaluru"})
    assert r.status_code == 200
    return next(x["id"] for x in r.json() if x["name"] == name)


async def _signup(api, **over):
    body = {
        "email": _email(), "password": "correct horse", "display_name": "T",
        "diet": "veg", "allergens": ["Peanuts", "sesame"], "default_budget": 400,
        "city": "Bengaluru", "locality_id": await _bengaluru_locality(api),
        "address_line": "12 Test Road",
    }  # fmt: skip
    body.update(over)
    return body, await api.post("/api/auth/signup", json=body)


# --- eval token ------------------------------------------------------------------------------


async def test_eval_token_contract(api):
    r = await api.post(
        "/api/eval/token",
        json={"diet": "veg", "allergens": ["nuts", "sesame"], "city": "bengaluru", "budget": 500},
    )
    assert r.status_code == 200
    body = r.json()
    assert set(body) == {"token", "user_id", "expires_at", "unverifiable_allergens"}
    assert body["unverifiable_allergens"] == ["sesame"]

    me = await api.get("/api/me", headers={"Authorization": f"Bearer {body['token']}"})
    assert me.status_code == 200
    user = me.json()
    assert user["id"] == body["user_id"] and user["is_eval"] is True
    assert user["city"] == "Bengaluru"  # stored canonical, not as typed
    assert user["locality"] == "City Centre"
    assert user["allergens"] == ["peanut", "tree_nut"]  # D12 synonyms
    assert user["default_budget"] == 500 and user["email"] is None
    assert "password_hash" not in user


async def test_eval_token_without_optional_fields(api):
    r = await api.post("/api/eval/token", json={"diet": "nonveg", "city": "Chennai"})
    assert r.status_code == 200 and r.json()["unverifiable_allergens"] == []


async def test_eval_token_rate_limit_trips_and_resets(api):
    auth.eval_token_limiter.limit = 2
    body = {"diet": "veg", "city": "Pune"}
    assert (await api.post("/api/eval/token", json=body)).status_code == 200
    assert (await api.post("/api/eval/token", json=body)).status_code == 200
    r = await api.post("/api/eval/token", json=body)
    assert r.status_code == 429 and r.json()["error"]["code"] == "RATE_LIMITED"
    auth.eval_token_limiter.reset()
    assert (await api.post("/api/eval/token", json=body)).status_code == 200


# --- signup / login --------------------------------------------------------------------------


async def test_signup_then_login_and_me(api):
    tag = uuid.uuid4().hex[:8]  # the test DB keeps users between runs
    body, r = await _signup(api, email=f"  Mixed.Case.{tag}@Example.COM ")
    assert r.status_code == 200
    user = r.json()["user"]
    assert user["email"] == f"mixed.case.{tag}@example.com"
    assert user["allergens"] == ["peanut"] and user["unverifiable_allergens"] == ["sesame"]
    assert "password_hash" not in user

    login = await api.post(
        "/api/auth/login",
        json={"email": f"MIXED.case.{tag}@example.com", "password": "correct horse"},
    )
    assert login.status_code == 200
    me = await api.get("/api/me", headers={"Authorization": f"Bearer {login.json()['token']}"})
    assert me.json()["id"] == user["id"]


async def test_duplicate_email_is_refused(api):
    body, r = await _signup(api)
    assert r.status_code == 200
    _, again = await _signup(api, email=body["email"].upper())
    assert again.status_code == 409 and again.json()["error"]["code"] == "EMAIL_TAKEN"


async def test_wrong_password_and_unknown_email_give_the_same_401(api):
    body, _ = await _signup(api)
    wrong = await api.post(
        "/api/auth/login", json={"email": body["email"], "password": "nope-nope"}
    )
    unknown = await api.post("/api/auth/login", json={"email": _email(), "password": "nope-nope"})
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json()


async def test_signup_locality_must_be_in_the_city(api):
    _, r = await _signup(api, city="Mumbai")  # locality is Koramangala, Bengaluru
    assert r.status_code == 422 and r.json()["error"]["details"]["field"] == "locality_id"


async def test_token_for_a_deleted_user_is_401(api):
    token, _ = auth.issue_token(str(uuid.uuid4()), 1)  # valid signature, no such user
    r = await api.get("/api/me", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 401


# --- profile ---------------------------------------------------------------------------------


async def test_put_me_updates_profile_and_maps_allergens(api):
    _, r = await _signup(api)
    headers = {"Authorization": f"Bearer {r.json()['token']}"}
    indiranagar = await _bengaluru_locality(api, "Indiranagar")
    upd = await api.put(
        "/api/me",
        headers=headers,
        json={"diet": "jain", "allergens": ["milk", "kiwi"], "locality_id": indiranagar},
    )
    assert upd.status_code == 200
    u = upd.json()
    assert u["diet"] == "jain" and u["locality"] == "Indiranagar"
    assert u["allergens"] == ["dairy"] and u["unverifiable_allergens"] == ["kiwi"]


async def test_put_me_city_change_needs_a_matching_locality(api):
    _, r = await _signup(api)
    headers = {"Authorization": f"Bearer {r.json()['token']}"}
    r1 = await api.put("/api/me", headers=headers, json={"city": "Delhi"})
    assert r1.status_code == 422
    delhi = (await api.get("/api/localities", params={"city": "Delhi"})).json()[0]["id"]
    r2 = await api.put("/api/me", headers=headers, json={"city": "delhi", "locality_id": delhi})
    assert r2.status_code == 200 and r2.json()["city"] == "Delhi"


async def test_put_me_rejects_null_for_required_fields(api):
    _, r = await _signup(api)
    headers = {"Authorization": f"Bearer {r.json()['token']}"}
    assert (await api.put("/api/me", headers=headers, json={"diet": None})).status_code == 422


# --- localities ------------------------------------------------------------------------------


async def test_localities_public_and_city_filter(api):
    r = await api.get("/api/localities", params={"city": "PUNE"})
    assert r.status_code == 200
    rows = r.json()
    assert len(rows) == 6 and {x["city"] for x in rows} == {"Pune"}
    assert set(rows[0]) == {"id", "city", "name"}
    assert (await api.get("/api/localities", params={"city": "Goa"})).status_code == 422
    assert len((await api.get("/api/localities")).json()) == 36
