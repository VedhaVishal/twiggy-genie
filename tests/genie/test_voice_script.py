"""D75 (spoken Devanagari is answered in Roman) and D76 (Hindi food words in search)."""

import pytest

from app import services
from app.genie.policy import ROMAN_HINGLISH, script_note


def test_only_spoken_devanagari_asks_for_a_roman_reply():
    assert script_note("एक बिरयानी चाहिए", voice=True) == ROMAN_HINGLISH
    assert script_note("एक बिरयानी चाहिए", voice=False) is None  # typed Hindi stays Hindi
    assert script_note("ek biryani chahiye", voice=True) is None
    assert script_note(None, voice=True) is None


@pytest.mark.parametrize(
    ("query", "dish"),
    [
        ("anda biryani", "Egg Biryani"),
        ("jhinga", "Prawn Curry"),
        ("chawal", "Lemon Rice"),
        ("अंडा बिरयानी", "Egg Biryani"),
        ("पनीर", "Paneer Biryani"),
    ],
)
def test_hindi_food_words_find_the_english_dish(query, dish):
    restaurant = {"name": "Test Kitchen", "cuisine": "Indian"}
    assert services._matches_query(query, restaurant, dish)
