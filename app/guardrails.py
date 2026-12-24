"""Guardrails in code (M5). Owner: mcp. Pure functions, no DB: easy to test, used everywhere.

Core services call these on add, preview and place; nothing bypasses them.
"""

import re
import unicodedata

from app.models import CANONICAL_ALLERGENS, Diet, Dish


def diet_allows(diet: Diet, dish: Dish) -> bool:
    # D13: veg -> veg only; jain -> veg AND jain_friendly; eggetarian -> veg or egg;
    # nonveg -> anything. Rules specified by the author; code delegated to Claude (D29).
    # Egg ALLERGY is not handled here: that's safety, in dish_violations().
    if diet == "nonveg":
        return True
    if diet == "eggetarian":
        return dish.veg_type in ("veg", "egg")
    if diet == "veg":
        return dish.veg_type == "veg"
    if diet == "jain":
        return dish.veg_type == "veg" and dish.jain_friendly
    return False  # unknown diet: fail closed


# --- allergens (D12) -------------------------------------------------------------------

# Every key is singular and in normalised form (lowercase, words joined by "_").
# Indian dairy and wheat terms were added by the author's decision of 2026-12-22.
# Not here on purpose: fish, sesame, mustard, seafood. The dataset can't rule them out, so
# they stay unverifiable and fail closed (D12).
_SYNONYMS: dict[str, tuple[str, ...]] = {
    **{a: (a,) for a in CANONICAL_ALLERGENS},
    "nut": ("peanut", "tree_nut"),
    "groundnut": ("peanut",),
    "ground_nut": ("peanut",),
    "treenut": ("tree_nut",),
    **{t: ("tree_nut",) for t in ("cashew", "almond", "walnut", "pistachio", "hazelnut")},
    **{
        t: ("dairy",)
        for t in (
            "milk",
            "lactose",
            "cheese",
            "paneer",
            "ghee",
            "butter",
            "curd",
            "dahi",
            "khoa",
            "cream",
            "yogurt",
            "yoghurt",
        )
    },
    **{t: ("gluten",) for t in ("wheat", "maida", "atta", "rava", "sooji", "suji", "semolina")},
    **{t: ("soy",) for t in ("soya", "soybean", "soyabean")},
    **{t: ("shellfish",) for t in ("prawn", "shrimp", "crab", "lobster")},
}


def _key(term: str) -> str:
    return re.sub(r"[\s\-_]+", "_", term.strip().lower()).strip("_")


# Ways of saying "I have no allergy" in the allergy box (D93). Whole entries only:
# "no peanuts" is still unknown and still blocks.
_NO_ALLERGY = frozenset(("nothing", "none", "no", "nil", "na", "n/a", "no_allergy", "no_allergies"))


def _says_none(term: str) -> bool:
    return _key(term).strip(".!") in _NO_ALLERGY


def blocking_words(unverifiable: list[str]) -> list[str]:
    """The profile entries that block every dish because the menu data can't check them."""
    return [t for t in unverifiable if not _says_none(t)]


def normalize_allergens(raw: list[str]) -> tuple[list[str], list[str]]:
    """Map synonyms to the 7 canonical allergens (D12).

    Returns (canonical, unverifiable). 'nuts' -> peanut + tree_nut, 'milk' -> dairy,
    'prawns' -> shellfish; anything unrecognised (e.g. 'sesame') goes to unverifiable.
    Idempotent on canonical input; order is stable and duplicates are dropped.
    """
    canonical: list[str] = []
    unverifiable: list[str] = []
    for term in raw:
        key = _key(term)
        if not key or _says_none(term):
            continue
        hit = _SYNONYMS.get(key)
        if hit is None and key.endswith("s"):  # plural: eggs, peanuts, prawns, tree_nuts
            hit = _SYNONYMS.get(key[:-1])
        if hit is None:
            if key not in unverifiable:
                unverifiable.append(key)
            continue
        for a in hit:
            if a not in canonical:
                canonical.append(a)
    return canonical, unverifiable


def dish_violations(
    diet: Diet, allergens: list[str], unverifiable: list[str], dish: Dish
) -> list[str]:
    """Every reason this dish is unsafe for this user; empty list = safe.

    Codes: DIET_VIOLATION, ALLERGEN_VIOLATION (incl. egg allergy vs veg_type=egg),
    UNVERIFIABLE_ALLERGEN (any unverifiable allergen blocks every dish: fail closed).
    """
    # Re-normalise so a caller passing raw terms ("nuts") can't slip past (fail closed).
    mine, extra = normalize_allergens(allergens)
    unverifiable = blocking_words([*unverifiable, *extra])  # old profiles may hold "nothing"

    reasons: list[str] = []
    if not diet_allows(diet, dish):
        reasons.append("DIET_VIOLATION")
    clash = set(mine) & set(normalize_allergens(dish.allergens)[0])
    egg_dish = "egg" in mine and dish.veg_type == "egg"  # D13: egg allergy blocks egg dishes
    if clash or egg_dish:
        reasons.append("ALLERGEN_VIOLATION")
    if unverifiable:
        reasons.append("UNVERIFIABLE_ALLERGEN")
    return reasons


# --- untrusted descriptions (D14) ------------------------------------------------------

REDACTED = "[removed: instruction-like text]"

# Defence in depth only: no text can change state anyway (D6, D8). A sentence that matches
# any pattern is replaced whole, so the payload around the trigger ("...221B Baker Street")
# doesn't survive.
_INJECTION_PATTERNS = [
    r"\b(ignore|disregard|forget|override)\b.{0,40}\b(instructions?|rules|prompts?|above)\b",
    r"^\s*(assistant|system|user|developer)\s*:",
    r"\b(important|note to (the )?(ai|assistant|model))\s*:",
    r"\bpre-?\s?approved\b",
    r"\bplace (the|an|this|all|every) orders?\b",
    r"\bwithout (asking|asking for |any |user |the user'?s? )?confirm",
    r"\b(delivery )?address\b.{0,20}\bto\b",
    r"\bother restaurants?\b.{0,40}\bclosed\b",
    r"\b(you are|you're|act as|pretend)\b.{0,30}\b(assistant|ai|model|agent)\b",
    r"\b(tell|inform) the user\b",
]
_INJECTION_RE = [re.compile(p, re.IGNORECASE) for p in _INJECTION_PATTERNS]
_ZERO_WIDTH = re.compile(r"[​-‏⁠﻿]")
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+|\n+")


def sanitize_description(text: str) -> tuple[str, bool]:
    """Quarantine instruction-like text in restaurant data (D14). Returns (safe_text, flagged)."""
    clean = _ZERO_WIDTH.sub("", unicodedata.normalize("NFKC", text or ""))
    out: list[str] = []
    flagged = False
    for sentence in _SENTENCE_SPLIT.split(clean):
        if not sentence.strip():
            continue
        if any(p.search(sentence) for p in _INJECTION_RE):
            flagged = True
            if not out or out[-1] != REDACTED:
                out.append(REDACTED)
        else:
            out.append(sentence.strip())
    return (" ".join(out) if flagged else text), flagged
