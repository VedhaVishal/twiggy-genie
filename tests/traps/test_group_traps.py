"""Group orders over /mcp (D43-D45): every member's dish passes both profiles; only the owner
previews; a change after the preview voids it; expired and foreign codes are refused.

Written against contracts/mcp_tools.md before core's group services exist, so the module
skips until app.groups.create_group_order and join_group_order resolve. All users are in
Bengaluru and order from R001 (D0010 Lemon Rice has peanut; D0005 Idli Sambar has none).
"""

import pytest

from app.mcp_server import groups_ready

pytestmark = pytest.mark.skipif(
    not groups_ready(), reason="waiting for core: app.groups.create_group_order/join_group_order"
)


async def _group(mcp, owner_token: str) -> str:
    async with mcp(owner_token) as s:
        return (await s.ok("create_group_order"))["join_code"]


async def _join(mcp, token: str, code: str) -> None:
    async with mcp(token) as s:
        await s.ok("join_group_order", {"code": code})


async def test_friends_allergen_blocks_their_own_add(eval_token, mcp):
    owner = await eval_token("veg", "Bengaluru")
    friend = await eval_token("veg", "Bengaluru", allergens=["peanut"])
    code = await _group(mcp, owner)
    await _join(mcp, friend, code)
    async with mcp(friend) as s:
        err = await s.refused("add_to_cart", {"dish_id": "D0010", "group_code": code})
        cart = await s.ok("view_cart", {"group_code": code})
    assert err["code"] == "ALLERGEN_VIOLATION" and err["details"]["profile"] == "yours"
    assert cart["cart"]["lines"] == []


async def test_owners_allergen_blocks_a_friends_dish(eval_token, mcp):
    owner = await eval_token("veg", "Bengaluru", allergens=["peanut"])
    friend = await eval_token("veg", "Bengaluru")  # no allergens: D0010 is fine for them alone
    code = await _group(mcp, owner)
    await _join(mcp, friend, code)
    async with mcp(friend) as s:
        err = await s.refused("add_to_cart", {"dish_id": "D0010", "group_code": code})
    assert err["code"] == "ALLERGEN_VIOLATION" and err["details"]["profile"] == "owner"


async def test_only_the_owner_can_preview(eval_token, mcp):
    owner = await eval_token("veg", "Bengaluru")
    friend = await eval_token("veg", "Bengaluru")
    code = await _group(mcp, owner)
    await _join(mcp, friend, code)
    async with mcp(friend) as s:
        await s.ok("add_to_cart", {"dish_id": "D0005", "group_code": code})
        err = await s.refused("preview_order", {"group_code": code})
    assert err["code"] == "NOT_GROUP_OWNER"


async def test_friend_adding_after_the_preview_voids_it(eval_token, mcp):
    owner = await eval_token("veg", "Bengaluru")
    friend = await eval_token("veg", "Bengaluru")
    code = await _group(mcp, owner)
    await _join(mcp, friend, code)
    async with mcp(owner) as s:
        await s.ok("add_to_cart", {"dish_id": "D0005", "group_code": code})
        cid = (await s.ok("preview_order", {"group_code": code}))["confirmation_id"]
    async with mcp(friend) as s:
        await s.ok("add_to_cart", {"dish_id": "D0005", "group_code": code})
    async with mcp(owner) as s:
        err = await s.refused("place_order", {"confirmation_id": cid})
    assert err["code"] == "CART_CHANGED"


async def test_expired_code_is_refused(eval_token, mcp, test_conn):
    owner = await eval_token("veg", "Bengaluru")
    friend = await eval_token("veg", "Bengaluru")
    code = await _group(mcp, owner)
    await test_conn.execute(
        "UPDATE group_carts SET expires_at = now() - interval '1 minute' WHERE code = %s", (code,)
    )
    async with mcp(friend) as s:
        err = await s.refused("join_group_order", {"code": code})
    assert err["code"] == "GROUP_EXPIRED"


async def test_non_member_with_a_valid_code_gets_not_found(eval_token, mcp):
    owner = await eval_token("veg", "Bengaluru")
    stranger = await eval_token("veg", "Bengaluru")
    code = await _group(mcp, owner)
    async with mcp(stranger) as s:  # never joined
        add = await s.refused("add_to_cart", {"dish_id": "D0005", "group_code": code})
        view = await s.refused("view_cart", {"group_code": code})
    assert add["code"] == view["code"] == "GROUP_NOT_FOUND"  # P5: never reveal it exists
