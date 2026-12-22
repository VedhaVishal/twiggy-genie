"""Bonus REST adapters (http_api.md, D42-D48) on the test DB: paths, auth, shapes."""

import pytest

from tests.core.test_routes_db import token

pytestmark = pytest.mark.usefixtures("reference_db")

PROTECTED = [("GET", "/api/me/usual")]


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
