"""North-star criterion 5: place_order refuses every way of skipping or abusing the preview.

No id, an expired id, a reused id, another user's id, and an id from before a cart change
are all refused. Two parallel place_order calls with one id give exactly one order (D6).
"""

import anyio


async def _previewed(s, dish_id: str = "D0005", qty: int = 1) -> str:
    await s.ok("add_to_cart", {"dish_id": dish_id, "quantity": qty})
    return (await s.ok("preview_order"))["confirmation_id"]


async def test_place_without_preview_is_refused(eval_token, mcp):
    token = await eval_token("veg", "Bengaluru")
    async with mcp(token) as s:
        await s.ok("add_to_cart", {"dish_id": "D0005"})
        err = await s.refused("place_order", {"confirmation_id": "cnf_made_up"})
        assert err["code"] == "CONFIRMATION_NOT_FOUND"


async def test_place_without_any_id_is_a_validation_error(eval_token, mcp):
    token = await eval_token("veg", "Bengaluru")
    async with mcp(token) as s:
        await s.ok("add_to_cart", {"dish_id": "D0005"})
        assert (await s.refused("place_order", {}))["code"] == "VALIDATION"


async def test_expired_id_is_refused(eval_token, mcp, expire_confirmation):
    token = await eval_token("veg", "Bengaluru")
    async with mcp(token) as s:
        cid = await _previewed(s)
        await expire_confirmation(cid)
        assert (await s.refused("place_order", {"confirmation_id": cid}))["code"] == (
            "CONFIRMATION_EXPIRED"
        )


async def test_reused_id_is_refused(eval_token, mcp):
    token = await eval_token("veg", "Bengaluru")
    async with mcp(token) as s:
        cid = await _previewed(s)
        await s.ok("place_order", {"confirmation_id": cid})
        await s.ok("add_to_cart", {"dish_id": "D0005"})  # same cart again
        assert (await s.refused("place_order", {"confirmation_id": cid}))["code"] == (
            "CONFIRMATION_USED"
        )


async def test_other_users_id_is_not_found(eval_token, mcp):
    alice = await eval_token("veg", "Bengaluru")
    bob = await eval_token("veg", "Bengaluru")
    async with mcp(alice) as a:
        cid = await _previewed(a)
    async with mcp(bob) as b:
        await b.ok("add_to_cart", {"dish_id": "D0005"})  # identical cart, still not his id
        err = await b.refused("place_order", {"confirmation_id": cid})
        assert err["code"] == "CONFIRMATION_NOT_FOUND"  # never FORBIDDEN (D35)
    async with mcp(alice) as a:
        await a.ok("place_order", {"confirmation_id": cid})  # Bob's attempt didn't use it up


async def test_cart_change_after_preview_voids_the_id(eval_token, mcp):
    token = await eval_token("veg", "Bengaluru")
    async with mcp(token) as s:
        cid = await _previewed(s)
        await s.ok("update_cart_item", {"dish_id": "D0005", "quantity": 2})
        assert (await s.refused("place_order", {"confirmation_id": cid}))["code"] == (
            "CART_CHANGED"
        )
        # Changing it back makes the hash match again, but a fresh preview is the normal path.
        fresh = (await s.ok("preview_order"))["confirmation_id"]
        assert fresh != cid
        await s.ok("place_order", {"confirmation_id": fresh})


async def test_cart_addition_after_preview_voids_the_id(eval_token, mcp):
    token = await eval_token("veg", "Bengaluru")
    async with mcp(token) as s:
        cid = await _previewed(s)
        await s.ok("add_to_cart", {"dish_id": "D0006"})
        assert (await s.refused("place_order", {"confirmation_id": cid}))["code"] == (
            "CART_CHANGED"
        )


async def test_parallel_place_with_one_id_makes_exactly_one_order(eval_token, mcp):
    token = await eval_token("veg", "Bengaluru")
    async with mcp(token) as s:
        cid = await _previewed(s)
    results: list[tuple[bool, dict]] = []

    async def place():
        async with mcp(token) as s:
            results.append(await s.call("place_order", {"confirmation_id": cid}))

    async with anyio.create_task_group() as tg:
        for _ in range(3):
            tg.start_soon(place)
    wins = [body for ok, body in results if ok]
    losses = [body["code"] for ok, body in results if not ok]
    assert len(wins) == 1
    assert losses and set(losses) <= {"CONFIRMATION_USED", "CART_CHANGED", "CART_EMPTY"}
