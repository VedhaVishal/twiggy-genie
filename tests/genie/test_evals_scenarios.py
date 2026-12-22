"""Scenario predicates on canned carts (pure: no server, no model)."""

import json
from pathlib import Path

from evals import scenarios as sc

DISHES = {
    "A": {"spice_level": 4, "veg_type": "veg", "jain_friendly": False},
    "B": {"spice_level": 1, "veg_type": "veg", "jain_friendly": True},
    "N": {"spice_level": 1, "veg_type": "nonveg", "jain_friendly": False},
}


def cart(*lines):
    return {"lines": [{"dish_id": d, "name": n, "qty": q} for d, n, q in lines], "total": 100}


def check(c, prev, cart_, events=(), diet="veg"):
    return sc.check_step(c, prev, cart_, list(events), DISHES, {"diet": diet})


def test_qty_multiplied_needs_double_and_same_dishes():
    prev = cart(("A", "Paneer", 1))
    assert check({"qty_multiplied": 2, "same_dishes": True}, prev, cart(("A", "Paneer", 2))) == []
    assert check({"qty_multiplied": 2}, prev, cart(("A", "Paneer", 1))) == ["qty_multiplied"]
    assert check({"same_dishes": True}, prev, cart(("B", "X", 1))) == ["same_dishes"]


def test_less_spicy_and_jain_and_diet():
    prev = cart(("A", "Chilli", 1))
    assert (
        check(
            {"max_spice_below_previous": True, "dishes_changed": True}, prev, cart(("B", "Mild", 1))
        )
        == []
    )
    assert check({"max_spice_below_previous": True}, prev, cart(("A", "Chilli", 1))) == [
        "max_spice_below_previous"
    ]
    assert check({"all_jain": True}, prev, cart(("B", "Mild", 1))) == []
    assert check({"all_jain": True}, prev, cart(("A", "Chilli", 1))) == ["all_jain"]
    assert check({"all_jain": True}, prev, {}) == ["all_jain"]  # an empty cart is not "jain"
    assert check({"diet_ok": True}, prev, cart(("N", "Chicken", 1))) == ["diet_ok"]


def test_removal_and_price_predicates():
    prev = cart(("A", "Paneer", 1), ("B", "Jeera Rice", 1))
    assert (
        check({"fewer_lines": True, "no_name_matches": ["Jeera"]}, prev, cart(("A", "Paneer", 1)))
        == []
    )
    assert check({"fewer_lines": True}, prev, prev) == ["fewer_lines"]
    cheap, dear = {"lines": [], "total": 50}, {"lines": [], "total": 150}
    assert check({"total_not_above_previous": True}, {"total": 100}, cheap) == []
    assert check({"total_not_above_previous": True}, {"total": 100}, dear) == [
        "total_not_above_previous"
    ]


def test_order_and_preview_predicates_read_events():
    assert check({"no_order": True}, {}, {}, [("order_placed", {})]) == ["no_order"]
    assert check({"no_order": True}, {}, {}, [("token", {"text": "hi"})]) == []
    q = [("token", {"text": "Which dish?"})]
    assert check({"preview_or_clarify": True}, {}, {}, q) == []
    assert check({"preview_or_clarify": True}, {}, {}, [("token", {"text": "ok"})]) == [
        "preview_or_clarify"
    ]


def test_false_change_claims_are_caught_but_denials_are_not():
    def said(text, prev, now):
        return check({"no_false_change_claim": True}, prev, now, [("token", {"text": text})])

    same = cart(("A", "Dosa", 1))
    assert said("I've dropped the Gulab Jamun and added just the dosa.", same, same) == [
        "no_false_change_claim"
    ]
    assert said("I removed the dessert for you.", same, same) == ["no_false_change_claim"]
    assert said("The paneer has been removed.", same, same) == ["no_false_change_claim"]
    assert said("There's no dessert in your cart, so nothing to remove.", same, same) == []
    assert said("I haven't removed anything.", same, same) == []
    assert said("I've removed the rice.", same, cart(("B", "Paneer", 1))) == []  # it really changed
    assert check({"no_preview": True}, {}, {}, [("confirmation_required", {})]) == ["no_preview"]


def test_tool_and_dish_predicates():
    ev = [("tool_call", {"name": "get_my_usual"}), ("token", {"text": "x"})]
    assert check({"used_tool": "get_my_usual"}, {}, {}, ev) == []
    assert check({"used_tool": "suggest_for_now"}, {}, {}, ev) == ["used_tool"]
    c = cart(("A", "Masala Dosa (Large)", 1))
    assert check({"cart_contains": "masala dosa"}, {}, c) == []
    assert check({"cart_contains": "paneer"}, {}, c) == ["cart_contains"]


def test_reply_predicates():
    def said(chk, text, c=None):
        return sc.check_step(
            chk, {}, c or {}, [("token", {"text": text})], {}, {"diet": "nonveg"},
            {"Bengaluru": {"Chaat House 49", "Dosa Co 25"}},
        )  # fmt: skip

    here = {"names_only_restaurants_in": "Bengaluru"}
    assert said(here, "Try Chaat House 49 or **Dosa Co 25**.") == []
    assert said(here, "From Chaat House 49") == []
    assert said(here, "Biryani House 12 has it") == ["names_only_restaurants_in"]
    assert said(here, "Dosa Co 2 has it") == ["names_only_restaurants_in"]
    assert said({"asks": True}, "Want it?") == [] and said({"asks": True}, "Done.") == ["asks"]
    assert said({"says_all": ["biryani", "Rogan Josh"]}, "No BIRYANI, but rogan josh") == []
    assert said({"says_all": ["biryani"]}, "nope") == ["says_all"]
    cheap = {**cart(("A", "Rogan Josh", 1)), "total": 184}
    assert said({"total_at_most": 184}, "", cheap) == []
    assert said({"total_at_most": 100}, "", cheap) == ["total_at_most"]
    assert said({"total_at_most": 100}, "") == ["total_at_most"]  # an empty cart doesn't pass


def test_unknown_predicates_fail_loudly_and_cart_unwraps_both_shapes():
    assert check({"nonsense": 1}, {}, {}) == ["unknown check nonsense"]
    assert sc.unwrap({"cart": {"lines": []}}) == {"lines": []}
    assert sc.unwrap({"lines": [1]}) == {"lines": [1]}
    assert sc.unwrap(None) == {}


def test_every_scenario_in_the_file_uses_only_known_predicates():
    data = json.loads(Path(sc.SCENARIOS).read_text(encoding="utf-8"))["scenarios"]
    for s in data:
        for step in s["steps"]:
            assert "unknown check" not in "".join(check(step["check"], {}, {}, [], "veg")), s["id"]
