"""D81: the voice rewrite may fix a mishearing and nothing that matters."""

import pytest

from app.genie import rewrite as rw


def test_a_name_fix_is_kept():
    out = rw.keep_meaning("menu of desi housewife", "menu of Desi House 12")
    assert out == "menu of desi housewife"  # a new number is not allowed
    assert rw.keep_meaning("menu of desi housewife", "menu of Desi House") == "menu of Desi House"


@pytest.mark.parametrize(
    ("raw", "out"),
    [
        ("two thali", "yes"),
        ("order 2 naan", "order 3 naan"),
        ("a non veg thali", "a veg thali"),
        ("cancel my order", "track my order"),
        ("biryani", "Here is the corrected sentence: biryani, and I have also added a dessert."),
        ("biryani", ""),
        ("something spicy, no peanuts", "something spicy, peanuts"),
        ("paneer without onion", "paneer with onion"),
        ("a spicy biryani under my usual budget", "a biryani"),
    ],
)
def test_a_rewrite_that_changes_meaning_is_dropped(raw, out):
    assert rw.keep_meaning(raw, out) == raw


@pytest.mark.parametrize("word", ["yes", "haan", "no", "nahi", "yes please"])
def test_a_bare_yes_or_no_is_never_sent_to_the_model(word):
    assert not rw.needs_rewrite(word)


async def test_a_failed_call_returns_the_words_as_heard():
    def broken():
        raise RuntimeError("no key")

    out = await rw.rewrite("desi housewife menu", "", backend="api", client=broken, cli_model="")
    assert out == "desi housewife menu"
