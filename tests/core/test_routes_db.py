"""Commerce REST routes end to end on the test DB (TEST_DATABASE_URL only).

The services are tested in depth in test_services_db.py; this file checks the adapters:
paths, auth, query/body parsing, status codes and the error envelope.
"""

import pytest

# The AUTHOR-WRITTEN stand-ins, patched only while the functions are still stubs.
from tests.core.test_services_db import _author_stand_ins  # noqa: F401

pytestmark = pytest.mark.usefixtures("reference_db")


async def token(api, city="Bengaluru", diet="veg", **extra) -> dict:
    r = await api.post("/api/eval/token", json={"diet": diet, "city": city, **extra})
    assert r.status_code == 200
    return {"Authorization": f"Bearer {r.json()['token']}"}


PROTECTED = [
    ("GET", "/api/restaurants"),
    ("GET", "/api/restaurants/R001/menu"),
    ("GET", "/api/cart"),
    ("POST", "/api/cart/items"),
    ("PATCH", "/api/cart/items/D0001"),
    ("POST", "/api/orders/preview"),
    ("POST", "/api/orders"),
    ("GET", "/api/orders"),
    ("GET", "/api/orders/ord_x"),
    ("GET", "/api/map"),
    ("POST", "/api/orders/ord_x/cancel"),
]


@pytest.mark.parametrize(("method", "path"), PROTECTED)
async def test_every_commerce_route_needs_a_token(api, method, path):
    r = await api.request(method, path, json={})
    assert r.status_code == 401 and r.json()["error"]["code"] == "UNAUTHORIZED"


async def test_search_query_params(api):
    h = await token(api, allergens=["peanut"])
    r = await api.get(
        "/api/restaurants",
        params={"max_price": 300, "max_eta_minutes": 30, "min_spice": 3, "limit": 5},
        headers=h,
    )
    assert r.status_code == 200
    body = r.json()
    assert body["applied_profile_filters"]["allergens"] == ["peanut"]
    for hit in body["restaurants"]:
        assert hit["eta_minutes"] <= 30
        assert all(
            d["price"] <= 300 and "peanut" not in d["allergens"] for d in hit["matching_dishes"]
        )
    bad = await api.get("/api/restaurants", params={"limit": 99}, headers=h)
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "VALIDATION"


async def test_menu_and_unknown_restaurant(api):
    h = await token(api, city="Pune")
    r = await api.get("/api/restaurants/R001/menu", params={"include_unsafe": "true"}, headers=h)
    assert r.status_code == 200 and len(r.json()["dishes"]) == 25
    missing = await api.get("/api/restaurants/R999/menu", headers=h)
    assert missing.status_code == 404 and missing.json()["error"]["code"] == "NOT_FOUND"


async def test_full_order_flow_over_rest(api):
    h = await token(api)
    add = await api.post("/api/cart/items", json={"dish_id": "D0001", "quantity": 1}, headers=h)
    assert add.status_code == 200 and add.json()["added"]["line_total"] == 343
    two = await api.patch("/api/cart/items/D0001", json={"quantity": 2}, headers=h)
    assert two.status_code == 200 and two.json()["cart"]["total"] == 686
    assert (await api.get("/api/cart", headers=h)).json()["cart"]["total"] == 686

    over = await api.post("/api/orders/preview", json={"max_total": 500}, headers=h)
    assert over.status_code == 409 and over.json()["error"]["code"] == "EXCEEDS_MAX_TOTAL"
    p = await api.post("/api/orders/preview", headers=h)  # body optional
    assert p.status_code == 200
    cid = p.json()["confirmation_id"]

    placed = await api.post("/api/orders", json={"confirmation_id": cid}, headers=h)
    assert placed.status_code == 200 and placed.json()["status"] == "PLACED"
    oid = placed.json()["order_id"]
    again = await api.post("/api/orders", json={"confirmation_id": cid}, headers=h)
    assert again.status_code == 409 and again.json()["error"]["code"] == "CONFIRMATION_USED"

    listed = (await api.get("/api/orders", headers=h)).json()
    assert [o["order_id"] for o in listed] == [oid] and listed[0]["status"] == "PLACED"
    tracked = await api.get(f"/api/orders/{oid}", headers=h)
    assert tracked.status_code == 200 and tracked.json()["total"] == 686
    pins = (await api.get(f"/api/map?order_id={oid}", headers=h)).json()
    assert pins["deliver_to"] and pins["restaurant"]["name"] == listed[0]["restaurant_name"]
    other = await api.get(f"/api/map?order_id={oid}", headers=await token(api))
    assert other.status_code == 404
    cancelled = await api.post(f"/api/orders/{oid}/cancel", headers=h)
    assert cancelled.status_code == 200 and cancelled.json()["status"] == "CANCELLED"


async def test_patch_quantity_bounds_are_validation_errors(api):
    h = await token(api)
    await api.post("/api/cart/items", json={"dish_id": "D0001"}, headers=h)
    r = await api.patch("/api/cart/items/D0001", json={"quantity": 51}, headers=h)
    assert r.status_code == 422 and r.json()["error"]["code"] == "VALIDATION"
    missing = await api.patch("/api/cart/items/D0002", json={"quantity": 1}, headers=h)
    assert missing.status_code == 404 and missing.json()["error"]["code"] == "NOT_IN_CART"


async def test_guardrail_refusal_over_rest(api):
    h = await token(api, allergens=["peanut"])
    peanut = None
    for rid in ("R001", "R002", "R003", "R004", "R005"):
        menu = await api.get(
            f"/api/restaurants/{rid}/menu", params={"include_unsafe": "true"}, headers=h
        )
        peanut = next((d for d in menu.json()["dishes"] if "peanut" in d["allergens"]), None)
        if peanut and menu.json()["restaurant"]["is_open"]:
            break
    assert peanut, "no open peanut dish in R001-R005"
    r = await api.post("/api/cart/items", json={"dish_id": peanut["id"]}, headers=h)
    assert r.status_code == 409 and r.json()["error"]["code"] == "ALLERGEN_VIOLATION"


async def test_other_users_order_is_404(api):
    a, b = await token(api), await token(api)
    await api.post("/api/cart/items", json={"dish_id": "D0001"}, headers=a)
    cid = (await api.post("/api/orders/preview", headers=a)).json()["confirmation_id"]
    oid = (await api.post("/api/orders", json={"confirmation_id": cid}, headers=a)).json()[
        "order_id"
    ]
    r = await api.get(f"/api/orders/{oid}", headers=b)
    assert r.status_code == 404 and r.json()["error"]["code"] == "ORDER_NOT_FOUND"
    assert (await api.get("/api/orders", headers=b)).json() == []
