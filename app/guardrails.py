"""Guardrails in code (M5). Owner: mcp. Pure functions, no DB: easy to test, used everywhere.

Core services call these on add, preview and place; nothing bypasses them.
"""

from app.models import Diet, Dish


def diet_allows(diet: Diet, dish: Dish) -> bool:
    # AUTHOR-WRITTEN (D13, D29): veg -> veg only; jain -> veg AND jain_friendly;
    # eggetarian -> veg or egg; nonveg -> anything.
    raise NotImplementedError("author writes this")


def normalize_allergens(raw: list[str]) -> tuple[list[str], list[str]]:
    """Map synonyms to the 7 canonical allergens (D12).

    Returns (canonical, unverifiable). 'nuts' -> peanut + tree_nut, 'milk' -> dairy,
    'prawns' -> shellfish; anything unrecognised (e.g. 'sesame') goes to unverifiable.
    """
    raise NotImplementedError


def dish_violations(
    diet: Diet, allergens: list[str], unverifiable: list[str], dish: Dish
) -> list[str]:
    """Every reason this dish is unsafe for this user; empty list = safe.

    Codes: DIET_VIOLATION, ALLERGEN_VIOLATION (incl. egg allergy vs veg_type=egg),
    UNVERIFIABLE_ALLERGEN (any unverifiable allergen blocks every dish: fail closed).
    """
    raise NotImplementedError


def sanitize_description(text: str) -> tuple[str, bool]:
    """Quarantine instruction-like text in restaurant data (D14). Returns (safe_text, flagged)."""
    raise NotImplementedError
