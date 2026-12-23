"""suggest_for_now (D46, D47): IST slots, listed hours and weather rank but never filter;
the candidates are search's guarded set; weather failures are skipped, not fatal."""

from datetime import UTC, datetime

import httpx
import pytest

from app import models as m
from app import services, suggest
from tests.core.conftest import needs_test_db
from tests.core.test_services_db import make_user


def utc_for_ist(hour: int, minute: int = 0) -> datetime:
    """The UTC instant that is hour:minute IST on 22 Dec 2026."""
    return datetime(2026, 12, 22, hour, minute, tzinfo=suggest.IST).astimezone(UTC)


@pytest.mark.parametrize(
    ("hour", "slot"),
    [(5, "late_night"), (6, "breakfast"), (10, "breakfast"), (11, "lunch"), (14, "lunch"),
     (15, "snacks"), (19, "dinner"), (22, "dinner"), (23, "late_night"), (0, "late_night")],
)  # fmt: skip
def test_meal_slots(hour, slot):
    assert suggest.meal_slot(hour) == slot


@pytest.mark.parametrize(
    ("hours", "ist", "expected"),
    [("10:00-23:00", (9, 59), False), ("10:00-23:00", (10, 0), True),
     ("10:00-23:00", (23, 0), False), ("18:00-02:00", (23, 30), True),
     ("18:00-02:00", (1, 59), True), ("18:00-02:00", (2, 0), False),
     ("18:00-02:00", (12, 0), False), ("garbage", (12, 0), False)],
)  # fmt: skip
def test_hours_cover_wraps_midnight(hours, ist, expected):
    at = datetime(2026, 12, 22, *ist, tzinfo=suggest.IST)
    assert suggest.hours_cover(hours, at) is expected


def test_ist_is_a_fixed_offset():
    assert utc_for_ist(23, 30) == datetime(2026, 12, 22, 18, 0, tzinfo=UTC)


# --- weather (D47) -----------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _fresh_cache():
    suggest._weather_cache.clear()
    yield
    suggest._weather_cache.clear()


async def test_weather_failure_is_none_not_an_error(monkeypatch):
    async def timeout(self, *a, **kw):
        raise httpx.ConnectTimeout("slow")

    monkeypatch.setattr(httpx.AsyncClient, "get", timeout)
    assert await suggest.fetch_weather(12.97, 77.59) is None


async def test_weather_is_parsed_and_cached(monkeypatch):
    calls = []

    async def ok(self, url, params=None):
        calls.append(params)
        body = {"current": {"temperature_2m": 24.5, "precipitation": 0.4, "weather_code": 61}}
        return httpx.Response(200, json=body, request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx.AsyncClient, "get", ok)
    w = await suggest.fetch_weather(12.97, 77.59)
    assert w == m.Weather(temp_c=24.5, raining=True, code=61)
    assert await suggest.fetch_weather(12.99, 77.61) == w  # same ~11 km cell: cached
    assert len(calls) == 1 and calls[0]["latitude"] == 13.0


# --- on the test DB ------------------------------------------------------------------------------


def weather(value):
    async def fake(lat, lng):
        return value

    return fake


@pytest.fixture
def no_weather(monkeypatch):
    monkeypatch.setattr(suggest, "fetch_weather", weather(None))


async def run(conn, user, hour, minute=0, limit=10):
    # model_construct: tests may look past the tool's 10-result cap to see every candidate
    q = m.SuggestInput.model_construct(limit=limit)
    return await suggest.suggest_for_now(conn, user, q, now=utc_for_ist(hour, minute))


@needs_test_db
async def test_late_night_in_hyderabad_puts_late_night_restaurants_first(test_conn, no_weather):
    user = await make_user(test_conn, city="Hyderabad")
    out = await run(test_conn, user, 23, 30)
    assert out.slot == "late_night" and out.ist_time == "23:30"
    assert out.restaurants[0].open_now_by_hours and out.restaurants[0].open_hours == "18:00-02:00"
    flags = [r.open_now_by_hours for r in out.restaurants]
    assert flags == sorted(flags, reverse=True)  # every open-by-hours one ranks first
    assert not any("late-night" in n for n in out.notes)


@needs_test_db
async def test_late_night_in_bengaluru_says_so_honestly(test_conn, no_weather):
    user = await make_user(test_conn, city="Bengaluru")
    out = await run(test_conn, user, 23, 30)
    assert out.restaurants  # never an empty list just because of hours (D46)
    assert not any(r.open_now_by_hours for r in out.restaurants)
    assert "No restaurant in Bengaluru lists late-night hours" in out.notes[0]
    assert all("listed hours 10:00-23:00" in r.why for r in out.restaurants)


@needs_test_db
async def test_three_am_in_mumbai_explains_nothing_lists_those_hours(test_conn, no_weather):
    user = await make_user(test_conn, city="Mumbai")
    out = await run(test_conn, user, 3)
    assert out.restaurants and "covering 03:00 IST" in out.notes[0]


@needs_test_db
async def test_candidates_are_searchs_guarded_set(test_conn, no_weather):
    user = await make_user(test_conn, diet="veg", allergens=["peanut"])
    out = await run(test_conn, user, 13, limit=10)
    found = await services.search_restaurants(test_conn, user, m.SearchInput(limit=20))
    assert {r.id for r in out.restaurants} <= {r.id for r in found.restaurants}
    for r in out.restaurants:
        assert r.is_open
        for d in r.suggested_dishes:
            assert d.veg_type == "veg" and "peanut" not in d.allergens
    assert len(out.restaurants) == min(10, found.total_matches)
    lunch = [r for r in out.restaurants if r.cuisine in suggest.SLOT_CUISINES["lunch"]]
    assert lunch and all(r.why.startswith("Lunch pick") for r in lunch)


@needs_test_db
async def test_unverifiable_allergen_gives_no_suggestions(test_conn, no_weather):
    user = await make_user(test_conn, unverifiable=["sesame"])
    out = await run(test_conn, user, 13)
    assert out.restaurants == [] and "safe for your profile" in out.notes[0]


@needs_test_db
async def test_weather_ranks_but_never_filters(test_conn, monkeypatch):
    user = await make_user(test_conn)
    monkeypatch.setattr(suggest, "fetch_weather", weather(None))
    dry = await run(test_conn, user, 13, limit=20)
    assert "Weather wasn't available" in dry.notes[-1] and dry.weather is None
    rain = m.Weather(temp_c=22, raining=True, code=63)
    monkeypatch.setattr(suggest, "fetch_weather", weather(rain))
    wet = await run(test_conn, user, 13, limit=20)
    assert wet.weather == rain and "raining" in wet.notes[-1]
    assert {r.id for r in wet.restaurants} == {r.id for r in dry.restaurants}


def test_dishes_are_offered_only_at_their_mealtime():
    from app.meals import eaten_at

    assert eaten_at("Idli Sambar (Combo)", "breakfast") and not eaten_at("Idli Sambar", "lunch")
    assert eaten_at("Masala Dosa (Large)", "dinner") and not eaten_at("Masala Dosa", "snacks")
    assert not eaten_at("Masala Dosa", "lunch") and eaten_at("Veg Thali", "lunch")
    assert eaten_at("Something New", "lunch")
