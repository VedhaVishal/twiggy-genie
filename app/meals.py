"""When each dish is eaten. The dataset has no meal field, so this is a hand-made table.

Used only to choose what "ideas for right now" shows. Search, menus and ordering ignore it:
anyone can order any dish at any hour. A dish missing from the table counts for every meal.
"""

import re

B, L, S, D, N = "breakfast", "lunch", "snacks", "dinner", "late_night"

_TABLE: dict[tuple[str, ...], tuple[str, ...]] = {
    (B,): ("Idli Sambar", "Medu Vada", "Rava Upma"),
    (B, D): ("Masala Dosa", "Mysore Masala Dosa", "Aloo Paratha"),
    (B, L): ("Chole Bhature",),
    (B, S): ("Vada Pav", "Sprouts Chaat"),
    (S,): ("Bhel Puri", "Dabeli", "Pani Puri", "Peanut Chikki"),
    (S, D): ("Pav Bhaji", "Chilli Paneer", "Veg Manchurian", "Fruit Custard", "Rasmalai"),
    (S, D, N): ("Chocolate Brownie", "Gulab Jamun", "Veg Hakka Noodles"),
    (L,): ("Lemon Rice",),
    (L, S, D, N): ("Chicken Kathi Roll",),
    (L, D, N): ("Egg Biryani", "Egg Fried Rice", "Hyderabadi Chicken Biryani",
                "Schezwan Fried Rice"),
    (L, D): (
        "Butter Chicken", "Chettinad Chicken", "Crab Masala", "Dal Makhani", "Fish Fry",
        "Grilled Chicken Bowl", "Jeera Rice", "Kadai Paneer", "Kung Pao Chicken",
        "Millet Khichdi", "Mutton Biryani", "Paneer Biryani", "Paneer Butter Masala",
        "Paneer Tikka Salad", "Prawn Curry", "Quinoa Salad", "Rogan Josh", "Veg Dum Biryani",
        "Veg Thali",
    ),
}  # fmt: skip

MEALS: dict[str, frozenset[str]] = {
    name: frozenset(slots) for slots, names in _TABLE.items() for name in names
}
_SIZE = re.compile(r"\s*\(.*?\)")


def eaten_at(dish_name: str, slot: str) -> bool:
    """Sizes and variants ("(Large)", "(Combo)") are the same dish."""
    slots = MEALS.get(_SIZE.sub("", dish_name).strip())
    return slots is None or slot in slots
