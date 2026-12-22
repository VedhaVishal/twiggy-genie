"""get_my_usual (G2, D48) over /mcp: "your usual" never offers a dish now unsafe for the profile.

The user orders a dish, then changes their profile through PUT /api/me (the real path). The
dish must disappear from get_my_usual, be counted in hidden.unsafe_dishes, and still be
refused by add_to_cart. Restaurants' is_open is shared seed data, so the closed case is left
to core's DB tests.
"""

from tests.traps.conftest import _http


async def _order(s, dish_id: str) -> None:
    await s.ok("add_to_cart", {"dish_id": dish_id})
    cid = (await s.ok("preview_order"))["confirmation_id"]
    await s.ok("place_order", {"confirmation_id": cid})


def _dish_ids(usual: dict) -> set[str]:
    return {d["dish"]["id"] for d in usual["dishes"]}


async def _put_me(token: str, body: dict) -> None:
    async with _http(token) as http:
        r = await http.put("/api/me", json=body)
    assert r.status_code == 200, r.text


async def test_usual_is_empty_for_a_new_user(eval_token, mcp):
    async with mcp(await eval_token("veg", "Bengaluru")) as s:
        usual = await s.ok("get_my_usual")
    assert usual["based_on_orders"] == 0 and usual["dishes"] == [] and usual["restaurants"] == []


async def test_new_peanut_allergy_hides_the_usual_lemon_rice(eval_token, mcp):
    token = await eval_token("veg", "Bengaluru")
    async with mcp(token) as s:
        await _order(s, "D0010")  # Lemon Rice, peanut: allowed before the allergy was added
        assert "D0010" in _dish_ids(await s.ok("get_my_usual"))

    await _put_me(token, {"allergens": ["groundnut"]})  # a synonym: maps to peanut (D12)
    async with mcp(token) as s:
        usual = await s.ok("get_my_usual")
        assert "D0010" not in _dish_ids(usual)
        assert usual["hidden"]["unsafe_dishes"] >= 1
        err = await s.refused("add_to_cart", {"dish_id": "D0010"})
    assert err["code"] == "ALLERGEN_VIOLATION"


async def test_switching_to_veg_hides_the_usual_chicken(eval_token, mcp):
    token = await eval_token("nonveg", "Bengaluru")
    async with mcp(token) as s:
        await _order(s, "D0002")  # Chettinad Chicken
        await _order(s, "D0005")  # Idli Sambar, veg
        before = _dish_ids(await s.ok("get_my_usual"))
    assert {"D0002", "D0005"} <= before

    await _put_me(token, {"diet": "veg"})
    async with mcp(token) as s:
        usual = await s.ok("get_my_usual")
        assert _dish_ids(usual) == before - {"D0002"}  # the safe dish is still offered
        assert usual["hidden"]["unsafe_dishes"] >= 1
        assert (await s.refused("add_to_cart", {"dish_id": "D0002"}))["code"] == "DIET_VIOLATION"
