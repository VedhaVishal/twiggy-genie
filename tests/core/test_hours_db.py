"""D79: a restaurant outside its listed hours is closed, not just ranked lower."""

from datetime import datetime

import pytest

from app import hours, services
from app import models as m
from tests.core.test_services_db import (  # noqa: F401  (fixtures and helpers)
    _author_stand_ins,
    dish_where,
    make_user,
    refused,
)

pytestmark = pytest.mark.usefixtures("reference_db")


@pytest.fixture
async def conn(test_conn):
    return test_conn


def clock(monkeypatch, hour):
    monkeypatch.setenv("ENFORCE_HOURS", "1")
    at = datetime(2026, 12, 23, hour, 30, tzinfo=hours.IST)
    monkeypatch.setattr(hours, "now_ist", lambda: at)


async def normal_user(conn, **kw):
    """make_user builds test-token accounts; hours apply to normal ones."""
    user = await make_user(conn, **kw)
    return user.model_copy(update={"is_test": False})


async def test_after_eleven_only_late_places_are_offered(conn, monkeypatch):
    clock(monkeypatch, 23)
    user = await normal_user(conn, city="Chennai")
    out = await services.search_restaurants(conn, user, m.SearchInput(limit=20))
    ids = [r.id for r in out.restaurants]
    assert ids
    rows = await conn.execute("SELECT open_hours FROM restaurants WHERE id = ANY(%s)", (ids,))
    assert {r["open_hours"] for r in await rows.fetchall()} == {"18:00-02:00"}


async def test_a_city_with_no_late_places_says_closed(conn, monkeypatch):
    clock(monkeypatch, 23)
    user = await normal_user(conn, city="Bengaluru")
    out = await services.search_restaurants(conn, user, m.SearchInput())
    assert out.restaurants == []
    assert "closed right now" in out.note and "10:00" in out.note


async def test_a_day_place_cannot_be_ordered_from_at_night(conn, monkeypatch):
    user = await normal_user(conn)
    dish = await dish_where(conn, "r.is_open AND r.city = 'Bengaluru'")
    clock(monkeypatch, 23)
    error = await refused(
        services.add_to_cart(conn, user, m.AddToCartInput(dish_id=dish["id"])),
        "RESTAURANT_CLOSED",
    )
    assert "opens at 10:00" in error.message


async def test_the_clock_check_can_be_switched_off(conn, monkeypatch):
    clock(monkeypatch, 3)
    monkeypatch.setenv("ENFORCE_HOURS", "0")
    user = await normal_user(conn)
    out = await services.search_restaurants(conn, user, m.SearchInput())
    assert out.restaurants


async def test_a_query_with_no_match_is_not_called_closed(conn, monkeypatch):
    clock(monkeypatch, 14)
    user = await normal_user(conn, city="Chennai")
    out = await services.search_restaurants(conn, user, m.SearchInput(query="sushi"))
    assert out.restaurants == []
    assert "closed" not in (out.note or "")


async def test_a_test_token_account_orders_at_any_hour(conn, monkeypatch):
    user = await make_user(conn)
    assert user.is_test
    dish = await dish_where(conn, "r.is_open AND r.city = 'Bengaluru'")
    clock(monkeypatch, 3)
    added = await services.add_to_cart(conn, user, m.AddToCartInput(dish_id=dish["id"]))
    assert added.cart.lines
