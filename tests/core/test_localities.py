"""data/localities.json (D15). Checks against the dataset run only when DATASET_DIR exists."""

import json
import os
from collections import defaultdict
from pathlib import Path

import pytest

from app.config import settings
from app.geo import haversine_km

ROOT = Path(__file__).resolve().parents[2]
LOCALITIES = json.loads((ROOT / "data" / "localities.json").read_text(encoding="utf-8"))
CITIES = {"Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"}
DATASET = Path(os.environ.get("DATASET_DIR", r"D:\Twiggy_Dataset\twiggy_genie_v1"))
needs_dataset = pytest.mark.skipif(
    not (DATASET / "restaurants.json").exists(), reason="DATASET_DIR not available"
)


def _restaurants_by_city() -> dict[str, list[dict]]:
    rows = json.loads((DATASET / "restaurants.json").read_text(encoding="utf-8"))
    by_city: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        by_city[r["city"]].append(r)
    return by_city


def test_shape_and_uniqueness():
    assert {loc["city"] for loc in LOCALITIES} == CITIES
    keys = [(loc["city"], loc["name"]) for loc in LOCALITIES]
    assert len(keys) == len(set(keys))  # schema: UNIQUE (city, name)
    for loc in LOCALITIES:
        assert set(loc) == {"city", "name", "lat", "lng"}


@pytest.mark.parametrize("city", sorted(CITIES))
def test_every_city_has_city_centre_and_five_more(city):
    names = [loc["name"] for loc in LOCALITIES if loc["city"] == city]
    assert "City Centre" in names  # eval tokens default here (http_api.md)
    assert len(names) >= 6


@needs_dataset
@pytest.mark.parametrize("city", sorted(CITIES))
def test_city_centre_is_the_restaurant_centroid(city):
    rs = _restaurants_by_city()[city]
    centre = next(x for x in LOCALITIES if x["city"] == city and x["name"] == "City Centre")
    assert centre["lat"] == pytest.approx(sum(r["lat"] for r in rs) / len(rs), abs=1e-5)
    assert centre["lng"] == pytest.approx(sum(r["lng"] for r in rs) / len(rs), abs=1e-5)


@needs_dataset
@pytest.mark.parametrize("loc", LOCALITIES, ids=lambda x: f"{x['city']}-{x['name']}")
def test_inside_city_box_and_has_restaurants_in_radius(loc):
    rs = _restaurants_by_city()[loc["city"]]
    assert min(r["lat"] for r in rs) <= loc["lat"] <= max(r["lat"] for r in rs)
    assert min(r["lng"] for r in rs) <= loc["lng"] <= max(r["lng"] for r in rs)
    near = [
        r
        for r in rs
        if haversine_km(loc["lat"], loc["lng"], r["lat"], r["lng"]) <= settings.delivery_radius_km
    ]
    assert len(near) >= 5  # a user anywhere we offer must see a real choice in search
