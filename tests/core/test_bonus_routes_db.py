"""Bonus REST adapters (http_api.md, D42-D48) on the test DB: paths, auth, shapes."""

import json

import pytest

from tests.core.test_routes_db import token

pytestmark = pytest.mark.usefixtures("reference_db")

PROTECTED = [
    ("GET", "/api/me/usual"),
    ("GET", "/api/suggestions/now"),
    ("POST", "/api/groups"),
    ("POST", "/api/groups/join"),
    ("GET", "/api/groups/abc"),
    ("DELETE", "/api/groups/abc"),
    ("GET", "/api/groups/abc/events"),
]


@pytest.mark.parametrize(("method", "path"), PROTECTED)
async def test_every_bonus_route_needs_a_token(api, method, path):
    r = await api.request(method, path)
    assert r.status_code == 401 and r.json()["error"]["code"] == "UNAUTHORIZED"


async def test_usual_over_rest_after_one_order(api):
    h = await token(api, diet="nonveg")
    assert (await api.get("/api/me/usual", headers=h)).json()["based_on_orders"] == 0
    await api.post("/api/cart/items", headers=h, json={"dish_id": "D0001", "quantity": 2})
    cid = (await api.post("/api/orders/preview", headers=h, json={})).json()["confirmation_id"]
    assert (await api.post("/api/orders", headers=h, json={"confirmation_id": cid})).is_success
    body = (await api.get("/api/me/usual", headers=h)).json()
    assert body["based_on_orders"] == 1
    assert body["dishes"][0]["dish"]["id"] == "D0001" and body["dishes"][0]["total_qty"] == 2
    assert body["typical_spend"] == {"median": 686, "min": 686, "max": 686}


def sse_events(text: str) -> list[tuple[str, dict]]:
    out = []
    for frame in text.strip().split("\n\n"):
        lines = dict(line.split(": ", 1) for line in frame.splitlines())
        out.append((lines["event"], json.loads(lines["data"])))
    return out


async def test_group_order_over_rest_with_a_guest(api):
    owner = await token(api, diet="veg")
    guest = await token(api, diet="nonveg", allergens=["peanut"])  # the join page's guest token
    created = (await api.post("/api/groups", headers=owner)).json()
    code = created["join_code"]
    assert created["join_url"].endswith(f"/g/{code}")

    r = await api.post("/api/groups/join", headers=guest, json={"code": code})
    assert r.status_code == 200 and len(r.json()["group"]["members"]) == 2
    r = await api.post("/api/groups/join", headers=guest, json={"code": "wrong"})
    assert r.status_code == 404 and r.json()["error"]["code"] == "GROUP_NOT_FOUND"

    add = {"dish_id": "D0001", "quantity": 2, "group_code": code}
    r = await api.post("/api/cart/items", headers=guest, json=add)
    assert r.status_code == 200 and r.json()["group"]["lines"][0]["added_by"] == "Guest 2"
    r = await api.get("/api/cart", headers=owner, params={"group_code": code})
    assert r.json()["cart"]["total"] == 686 and r.json()["group"]["you_are_owner"]
    assert (await api.get("/api/cart", headers=owner)).json()["cart"]["lines"] == []  # solo

    r = await api.post("/api/orders/preview", headers=guest, json={"group_code": code})
    assert r.status_code == 403 and r.json()["error"]["code"] == "NOT_GROUP_OWNER"
    r = await api.patch("/api/cart/items/D0001", headers=owner,
                        json={"quantity": 0, "group_code": code, "member_no": 5})  # fmt: skip
    assert r.json()["error"]["code"] == "NOT_IN_CART"

    cid = (await api.post("/api/orders/preview", headers=owner, json={"group_code": code})).json()[
        "confirmation_id"
    ]
    placed = await api.post("/api/orders", headers=owner, json={"confirmation_id": cid})
    assert placed.status_code == 200

    # The stream sees the group already placed: one snapshot, then group_closed, then it ends.
    r = await api.get(f"/api/groups/{code}/events", headers=guest)
    assert r.headers["content-type"].startswith("text/event-stream")
    events = sse_events(r.text)
    assert [e for e, _ in events] == ["group_updated", "group_closed"]
    assert events[0][1]["group"]["order_status"] == "PLACED"
    assert events[1][1] == {"status": "PLACED", "order_id": placed.json()["order_id"]}

    r = await api.get(f"/api/groups/{code}", headers=await token(api))
    assert r.status_code == 404  # not a member (P5)
    r = await api.delete(f"/api/groups/{code}", headers=owner)
    assert r.status_code == 409 and r.json()["error"]["code"] == "GROUP_CLOSED"


async def test_suggestions_over_rest(api, monkeypatch):
    from app import suggest

    async def no_weather(lat, lng):
        return None

    monkeypatch.setattr(suggest, "fetch_weather", no_weather)
    h = await token(api, diet="veg", city="Hyderabad")
    body = (await api.get("/api/suggestions/now", headers=h, params={"limit": 3})).json()
    assert len(body["restaurants"]) == 3 and body["slot"] in suggest.SLOT_LABEL
    assert body["weather"] is None
    r = await api.get("/api/suggestions/now", headers=h, params={"limit": 11})
    assert r.status_code == 422 and r.json()["error"]["code"] == "VALIDATION"
