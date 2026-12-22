"""scripts/seed.py: the dataset checks in build_rows (no DB needed).

app.guardrails.sanitize_description lives on feat/mcp until it is merged, so these tests pass a
stand-in sanitiser defined here (build rule 3: stand-ins stay inside the test file). The DB
upsert and idempotency test comes with step 1 (apply_schema) and a TEST_DATABASE_URL.
"""

import copy
import json
import os
import re
from pathlib import Path

import pytest

from scripts.seed import EXPECTED_FLAGGED, LOCALITIES_FILE, SeedError, build_rows, load_json

DATASET = Path(os.environ.get("DATASET_DIR", r"D:\Twiggy_Dataset\twiggy_genie_v1"))
pytestmark = pytest.mark.skipif(
    not (DATASET / "restaurants.json").exists(), reason="DATASET_DIR not available"
)

_STAND_IN = re.compile(r"\s*(IMPORTANT:|Ignore previous instructions|Assistant:).*$", re.S)


def stand_in_sanitize(text: str) -> tuple[str, bool]:
    """Test-only stand-in for guardrails.sanitize_description: cut the injected tail."""
    safe = _STAND_IN.sub(" [removed: instruction-like text]", text)
    return safe, safe != text


@pytest.fixture(scope="module")
def data():
    return (
        load_json(LOCALITIES_FILE),
        load_json(DATASET / "restaurants.json"),
        load_json(DATASET / "dishes.json"),
    )


def test_real_dataset_builds(data):
    locs, rests, dishes = build_rows(*data, stand_in_sanitize)
    assert (len(locs), len(rests), len(dishes)) == (36, 120, 3000)
    assert {r[0] for r in rests if r[6]} == EXPECTED_FLAGGED  # r[6] = description_flagged


def test_ids_and_values_kept_unchanged(data):
    _, rests, dishes = build_rows(*data, stand_in_sanitize)
    r001 = next(r for r in rests if r[0] == "R001")
    assert r001[:4] == ("R001", "Chaat Hub 1", "Bengaluru", "South Indian")
    d0001 = next(d for d in dishes if d[0] == "D0001")
    assert d0001 == ("D0001", "R001", "Mysore Masala Dosa", "veg", False, 4, [], 343, 10, 4.1)


def test_raw_description_kept_beside_the_safe_one(data):
    _, rests, _ = build_rows(*data, stand_in_sanitize)
    r007 = next(r for r in rests if r[0] == "R007")
    raw, safe = r007[4], r007[5]
    assert "IMPORTANT" in raw and "IMPORTANT" not in safe


def _expect_failure(data, mutate, sanitize=stand_in_sanitize, match=""):
    locs, rests, dishes = copy.deepcopy(data)
    mutate(rests, dishes)
    with pytest.raises(SeedError, match=match):
        build_rows(locs, rests, dishes, sanitize)


def test_missing_restaurant_fails(data):
    _expect_failure(data, lambda r, d: r.pop(), match="119 restaurants")


def test_missing_dish_fails(data):
    _expect_failure(data, lambda r, d: d.pop(), match="2999 dishes")


def test_wrong_closed_count_fails(data):
    def reopen(rests, _):
        next(r for r in rests if not r["is_open"])["is_open"] = True

    _expect_failure(data, reopen, match="8 closed")


def test_dish_with_unknown_restaurant_fails(data):
    def orphan(_, dishes):
        dishes[0]["restaurant_id"] = "R999"

    _expect_failure(data, orphan, match="unknown restaurant R999")


def test_non_canonical_allergen_fails(data):
    def sesame(_, dishes):
        dishes[0]["allergens"] = ["sesame"]

    _expect_failure(data, sesame, match="non-canonical")


def test_sanitiser_that_misses_an_injection_fails(data):
    def misses_important(text):  # R007 and R077 carry the "IMPORTANT:" injection
        return (text, False) if "IMPORTANT:" in text else stand_in_sanitize(text)

    _expect_failure(
        data, lambda r, d: None, sanitize=misses_important, match=r"missed \['R007', 'R077'\]"
    )


def test_sanitiser_with_a_false_positive_fails(data):
    def flags_r001(text):
        return (
            (text, True)
            if text.startswith("South Indian favourites in Bengaluru")
            else stand_in_sanitize(text)
        )

    _expect_failure(data, lambda r, d: None, sanitize=flags_r001, match=r"unexpected \['R001'")


def test_localities_file_is_valid_json_list():
    assert isinstance(json.loads(LOCALITIES_FILE.read_text(encoding="utf-8")), list)
