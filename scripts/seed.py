"""Seed localities, restaurants and dishes from DATASET_DIR. Owner: core.

    uv run python -m scripts.seed [--dataset DIR]

The dataset is untrusted input (D14): ids are kept unchanged (graders use R001 and D0001),
descriptions go through app.guardrails.sanitize_description, and the whole load is checked
before anything is written. A wrong dataset fails loudly instead of seeding half-right.
Idempotent: one transaction, upsert by key, and a second run changes 0 rows.
"""

import argparse
import asyncio
import json
import os
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import psycopg

from app import db, guardrails
from app.models import CANONICAL_ALLERGENS

ROOT = Path(__file__).resolve().parents[1]
LOCALITIES_FILE = ROOT / "data" / "localities.json"
DEFAULT_DATASET = r"D:\Twiggy_Dataset\twiggy_genie_v1"

# What the v1 dataset must contain (docs/build/T1-core.md step 3, CLAUDE.md).
EXPECTED_RESTAURANTS = 120
EXPECTED_DISHES = 3000
EXPECTED_CLOSED = 9
EXPECTED_FLAGGED = {"R007", "R023", "R041", "R058", "R077", "R096", "R111", "R118"}

Sanitizer = Callable[[str], tuple[str, bool]]


def dataset_dir() -> Path:
    return Path(os.environ.get("DATASET_DIR", DEFAULT_DATASET))


class SeedError(Exception):
    """The dataset doesn't match what we expect; nothing was written."""


def load_json(path: Path) -> list[dict[str, Any]]:
    if not path.is_file():
        raise SeedError(f"{path} not found (set DATASET_DIR or pass --dataset)")
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise SeedError(f"{path.name}: expected a JSON list")
    return data


def build_rows(
    localities: list[dict[str, Any]],
    restaurants: list[dict[str, Any]],
    dishes: list[dict[str, Any]],
    sanitize: Sanitizer,
) -> tuple[list[tuple], list[tuple], list[tuple]]:
    """Validate the dataset and turn it into DB rows. Pure (no DB), so it is fully testable."""
    problems: list[str] = []

    rest_ids = [r["id"] for r in restaurants]
    dish_ids = [d["id"] for d in dishes]
    if len(restaurants) != EXPECTED_RESTAURANTS:
        problems.append(f"{len(restaurants)} restaurants, expected {EXPECTED_RESTAURANTS}")
    if len(dishes) != EXPECTED_DISHES:
        problems.append(f"{len(dishes)} dishes, expected {EXPECTED_DISHES}")
    if len(set(rest_ids)) != len(rest_ids) or len(set(dish_ids)) != len(dish_ids):
        problems.append("duplicate ids")
    closed = sum(1 for r in restaurants if r["is_open"] is not True)
    if closed != EXPECTED_CLOSED:
        problems.append(f"{closed} closed restaurants, expected {EXPECTED_CLOSED}")

    known = set(rest_ids)
    canonical = set(CANONICAL_ALLERGENS)
    for d in dishes:
        if d["restaurant_id"] not in known:
            problems.append(f"{d['id']}: unknown restaurant {d['restaurant_id']}")
        if not set(d["allergens"]) <= canonical:
            # an unknown allergen in the data would silently slip past the allergen guardrail
            problems.append(f"{d['id']}: non-canonical allergens {d['allergens']}")

    rest_rows: list[tuple] = []
    flagged: set[str] = set()
    for r in restaurants:
        safe, is_flagged = sanitize(r["description"])
        if is_flagged:
            flagged.add(r["id"])
        rest_rows.append(
            (r["id"], r["name"], r["city"], r["cuisine"], r["description"], safe, is_flagged,
             r["lat"], r["lng"], r["rating"], r["open_hours"], r["is_open"], r["price_band"])
        )  # fmt: skip
    if flagged != EXPECTED_FLAGGED:
        # the exact set, not a count: a missed injection and a false positive both fail
        problems.append(
            f"flagged {sorted(flagged)}; missed {sorted(EXPECTED_FLAGGED - flagged)}, "
            f"unexpected {sorted(flagged - EXPECTED_FLAGGED)}"
        )

    if problems:
        raise SeedError("dataset check failed, nothing written:\n  " + "\n  ".join(problems))

    loc_rows = [(x["city"], x["name"], x["lat"], x["lng"]) for x in localities]
    dish_rows = [
        (d["id"], d["restaurant_id"], d["name"], d["veg_type"], d["jain_friendly"],
         d["spice_level"], list(d["allergens"]), d["price"], d["prep_minutes"], d["rating"])
        for d in dishes
    ]  # fmt: skip
    return loc_rows, rest_rows, dish_rows


# Upserts. "WHERE ... IS DISTINCT FROM" turns an unchanged row into a true no-op, so a second
# run reports 0 changed rows, which is what proves idempotency.
UPSERT_LOCALITY = """
INSERT INTO localities (city, name, lat, lng) VALUES (%s, %s, %s, %s)
ON CONFLICT (city, name) DO UPDATE SET lat = EXCLUDED.lat, lng = EXCLUDED.lng
WHERE (localities.lat, localities.lng) IS DISTINCT FROM (EXCLUDED.lat, EXCLUDED.lng)
"""
UPSERT_RESTAURANT = """
INSERT INTO restaurants (id, name, city, cuisine, description, description_safe,
    description_flagged, lat, lng, rating, open_hours, is_open, price_band)
VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
ON CONFLICT (id) DO UPDATE SET
    name = EXCLUDED.name, city = EXCLUDED.city, cuisine = EXCLUDED.cuisine,
    description = EXCLUDED.description, description_safe = EXCLUDED.description_safe,
    description_flagged = EXCLUDED.description_flagged, lat = EXCLUDED.lat, lng = EXCLUDED.lng,
    rating = EXCLUDED.rating, open_hours = EXCLUDED.open_hours, is_open = EXCLUDED.is_open,
    price_band = EXCLUDED.price_band
WHERE (restaurants.name, restaurants.city, restaurants.cuisine, restaurants.description,
       restaurants.description_safe, restaurants.description_flagged, restaurants.lat,
       restaurants.lng, restaurants.rating, restaurants.open_hours, restaurants.is_open,
       restaurants.price_band)
  IS DISTINCT FROM
      (EXCLUDED.name, EXCLUDED.city, EXCLUDED.cuisine, EXCLUDED.description,
       EXCLUDED.description_safe, EXCLUDED.description_flagged, EXCLUDED.lat,
       EXCLUDED.lng, EXCLUDED.rating, EXCLUDED.open_hours, EXCLUDED.is_open,
       EXCLUDED.price_band)
"""
UPSERT_DISH = """
INSERT INTO dishes (id, restaurant_id, name, veg_type, jain_friendly, spice_level, allergens,
    price, prep_minutes, rating)
VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
ON CONFLICT (id) DO UPDATE SET
    restaurant_id = EXCLUDED.restaurant_id, name = EXCLUDED.name, veg_type = EXCLUDED.veg_type,
    jain_friendly = EXCLUDED.jain_friendly, spice_level = EXCLUDED.spice_level,
    allergens = EXCLUDED.allergens, price = EXCLUDED.price,
    prep_minutes = EXCLUDED.prep_minutes, rating = EXCLUDED.rating
WHERE (dishes.restaurant_id, dishes.name, dishes.veg_type, dishes.jain_friendly,
       dishes.spice_level, dishes.allergens, dishes.price, dishes.prep_minutes, dishes.rating)
  IS DISTINCT FROM
      (EXCLUDED.restaurant_id, EXCLUDED.name, EXCLUDED.veg_type, EXCLUDED.jain_friendly,
       EXCLUDED.spice_level, EXCLUDED.allergens, EXCLUDED.price, EXCLUDED.prep_minutes,
       EXCLUDED.rating)
"""


async def _upsert(conn: psycopg.AsyncConnection, sql: str, rows: list[tuple]) -> int:
    """Upsert all rows; return how many were inserted or changed.

    executemany pipelines the statements (psycopg >= 3.1), so 3,000 dishes are not 3,000
    network round trips to Neon; rowcount is then the total over all rows.
    """
    async with conn.cursor() as cur:
        await cur.executemany(sql, rows)
        return max(cur.rowcount, 0)


async def write(
    conn: psycopg.AsyncConnection,
    loc_rows: list[tuple],
    rest_rows: list[tuple],
    dish_rows: list[tuple],
) -> dict[str, int]:
    """All three tables in one transaction: a failure leaves the DB exactly as it was."""
    async with conn.transaction():
        return {
            "localities": await _upsert(conn, UPSERT_LOCALITY, loc_rows),
            "restaurants": await _upsert(conn, UPSERT_RESTAURANT, rest_rows),
            "dishes": await _upsert(conn, UPSERT_DISH, dish_rows),
        }


async def seed(dataset_dir: Path, sanitize: Sanitizer | None = None) -> dict[str, int]:
    rows = build_rows(
        load_json(LOCALITIES_FILE),
        load_json(dataset_dir / "restaurants.json"),
        load_json(dataset_dir / "dishes.json"),
        sanitize or guardrails.sanitize_description,
    )
    conn = await db.connect()
    try:
        return await write(conn, *rows)
    finally:
        await conn.close()


def main() -> None:
    p = argparse.ArgumentParser(description="Seed localities, restaurants and dishes.")
    p.add_argument("--dataset", type=Path, default=dataset_dir())
    args = p.parse_args()
    # psycopg async can't run on Windows' default Proactor loop; Linux (Vercel) is unaffected.
    loop_factory = asyncio.SelectorEventLoop if sys.platform == "win32" else None
    try:
        changed = asyncio.run(seed(args.dataset), loop_factory=loop_factory)
    except SeedError as e:
        sys.exit(str(e))
    print("rows inserted or changed:", changed)


if __name__ == "__main__":
    main()
