"""suggest_for_now (bonus, D46, D47): what to eat right now. Owner: core.

The candidates are exactly search_restaurants' set (open, the user's city, within the radius,
at least one dish safe for the profile), so every guardrail holds. The IST meal slot, the
listed hours and the weather only RANK; they never hide a restaurant (D46, D19: only is_open
closes one). Weather comes from Open-Meteo (keyless) with a 1.5 s timeout and a 15-minute
cache, and is skipped on any failure (D47).
"""

import time
from datetime import UTC, datetime, timedelta, timezone

import httpx

from app import models as m
from app.meals import eaten_at, suits_weather
from app.services import Conn, _dish, _summary, _violations, search_restaurants

IST = timezone(timedelta(hours=5, minutes=30), "IST")  # fixed offset: India has no DST

# (slot, start hour inclusive, end hour exclusive); late_night wraps midnight.
SLOTS: tuple[tuple[m.MealSlot, int, int], ...] = (
    ("breakfast", 6, 11),
    ("lunch", 11, 15),
    ("snacks", 15, 19),
    ("dinner", 19, 23),
)
SLOT_LABEL = {"breakfast": "Breakfast", "lunch": "Lunch", "snacks": "Snack",
              "dinner": "Dinner", "late_night": "Late-night"}  # fmt: skip
SLOT_CUISINES: dict[str, frozenset[str]] = {
    "breakfast": frozenset({"South Indian", "Healthy"}),
    "lunch": frozenset({"North Indian", "South Indian", "Biryani", "Chinese"}),
    "snacks": frozenset({"Street Food", "Desserts", "Chinese"}),
    "dinner": frozenset({"North Indian", "Biryani", "Chinese", "Seafood"}),
    "late_night": frozenset(),
}
SLOT_BONUS = 5.0
HOURS_BONUS = 8.0
MEAL_PENALTY = 20.0  # a restaurant with nothing for this meal ranks low, not hidden
HOT_C = 33.0
COOL_C = 22.0
HOT_BONUS = 3.0
HOT_CUISINES = frozenset({"Desserts", "Healthy"})

WEATHER_URL = "https://api.open-meteo.com/v1/forecast"
WEATHER_TIMEOUT_S = 1.5
WEATHER_TTL_S = 15 * 60
_weather_cache: dict[tuple[float, float], tuple[float, m.Weather]] = {}
# WMO weather codes for drizzle, rain, showers and thunderstorms.
RAIN_CODES = frozenset({*range(51, 68), *range(80, 83), *range(95, 100)})


def meal_slot(hour: int) -> m.MealSlot:
    for slot, start, end in SLOTS:
        if start <= hour < end:
            return slot
    return "late_night"  # 23:00-06:00


def _minutes(hhmm: str) -> int:
    h, mm = hhmm.split(":")
    return int(h) * 60 + int(mm)


def hours_cover(open_hours: str, at: datetime) -> bool:
    """'10:00-23:00' or '18:00-02:00' (wraps midnight) contains the IST time `at`."""
    try:
        start, end = (_minutes(p.strip()) for p in open_hours.split("-"))
    except ValueError:
        return False  # unparseable hours: no bonus, never a filter
    now = at.hour * 60 + at.minute
    return start <= now < end if start < end else now >= start or now < end


def crosses_midnight(open_hours: str) -> bool:
    try:
        start, end = (_minutes(p.strip()) for p in open_hours.split("-"))
    except ValueError:
        return False
    return end < start


async def fetch_weather(lat: float, lng: float) -> m.Weather | None:
    """Current weather, cached 15 minutes per ~11 km cell; None on any failure (D47)."""
    key = (round(lat, 1), round(lng, 1))
    hit = _weather_cache.get(key)
    if hit and hit[0] > time.monotonic():
        return hit[1]
    try:
        async with httpx.AsyncClient(timeout=WEATHER_TIMEOUT_S) as client:
            r = await client.get(
                WEATHER_URL,
                params={"latitude": key[0], "longitude": key[1],
                        "current": "temperature_2m,precipitation,weather_code"},
            )  # fmt: skip
            r.raise_for_status()
            cur = r.json()["current"]
            code = int(cur["weather_code"])
            weather = m.Weather(
                temp_c=float(cur["temperature_2m"]),
                raining=float(cur.get("precipitation") or 0) > 0 or code in RAIN_CODES,
                code=code,
            )
    except Exception:  # timeout, HTTP error, bad JSON: suggestions work without weather
        return None
    _weather_cache[key] = (time.monotonic() + WEATHER_TTL_S, weather)
    return weather


def weather_mood(weather: m.Weather | None) -> str | None:
    if weather is None:
        return None
    if weather.raining or weather.temp_c <= COOL_C:
        return "warm"
    return "light" if weather.temp_c >= HOT_C else None


async def _meal_dishes(
    conn: Conn, user: m.UserCtx, ids: list[str], slot: str, mood: str | None = None
) -> dict[str, list[m.DishSummary]]:
    """Per restaurant: safe dishes eaten in this slot; budget, then weather, then rating."""
    cur = await conn.execute(
        "SELECT * FROM dishes WHERE restaurant_id = ANY(%s) ORDER BY id", (ids,)
    )
    out: dict[str, list[m.DishSummary]] = {i: [] for i in ids}
    for row in await cur.fetchall():
        d = _dish(row)
        if eaten_at(d.name, slot) and not _violations(user, d):
            out[row["restaurant_id"]].append(_summary(d))
    budget = user.default_budget
    for dishes in out.values():
        dishes.sort(
            key=lambda d: (
                budget is not None and d.price > budget,
                not suits_weather(d.name, mood),
                -d.rating,
                d.price,
            )
        )
    return out


async def suggest_for_now(
    conn: Conn, user: m.UserCtx, q: m.SuggestInput, now: datetime | None = None
) -> m.SuggestOutput:
    """`now` is for tests only; the tool and the route always use the server clock."""
    local = (now or datetime.now(UTC)).astimezone(IST)
    slot = meal_slot(local.hour)
    found = await search_restaurants(conn, user, m.SearchInput(limit=20))
    hours = {
        r["id"]: r["open_hours"]
        for r in await (
            await conn.execute(
                "SELECT id, open_hours FROM restaurants WHERE city = %s", (user.city,)
            )
        ).fetchall()
    }
    weather = await fetch_weather(user.lat, user.lng)
    ids = [r.id for r in found.restaurants]
    meal_dishes = await _meal_dishes(conn, user, ids, slot, weather_mood(weather))
    eta_weight = 0.6 if weather and weather.raining else 0.3  # rain: prefer what's near

    scored: list[tuple[float, m.Suggestion]] = []
    for r in found.restaurants:
        open_now = hours_cover(hours[r.id], local)
        fits = r.cuisine in SLOT_CUISINES[slot]
        score = r.rating * 10 - r.eta_minutes * eta_weight
        score += SLOT_BONUS if fits else 0
        score += HOURS_BONUS if open_now else 0
        dishes = meal_dishes[r.id][:3]
        if not dishes and slot != "late_night":  # at night, being open matters most
            score -= MEAL_PENALTY
        if weather and weather.temp_c >= HOT_C and r.cuisine in HOT_CUISINES:
            score += HOT_BONUS
        why = [f"{SLOT_LABEL[slot]} pick"] if fits else []
        why += [f"{r.rating:.1f}★", f"{r.eta_minutes} min"]
        why.append("open now" if open_now else f"listed hours {hours[r.id]}")
        scored.append(
            (
                score,
                m.Suggestion(
                    id=r.id,
                    name=r.name,
                    cuisine=r.cuisine,
                    rating=r.rating,
                    is_open=r.is_open,
                    open_hours=hours[r.id],
                    open_now_by_hours=open_now,
                    eta_minutes=r.eta_minutes,
                    distance_km=r.distance_km,
                    untrusted_description=r.untrusted_description,  # sanitised (D14)
                    description_flagged=r.description_flagged,
                    why=" · ".join(why),  # a fixed server template, never model text
                    suggested_dishes=dishes,  # only dishes eaten at this time
                ),
            )
        )
    scored.sort(key=lambda s: (-s[0], s[1].eta_minutes, s[1].id))
    picks = [s for _, s in scored[: q.limit]]

    notes: list[str] = []
    if not scored:
        notes.append("Nothing near you has a dish that's safe for your profile right now.")
    elif not any(s.open_now_by_hours for _, s in scored):
        if slot == "late_night" and not any(crosses_midnight(h) for h in hours.values()):
            notes.append(
                f"No restaurant in {user.city} lists late-night hours; showing the best open"
                " ones by rating and delivery time."
            )
        else:
            notes.append(
                f"No restaurant near you lists hours covering {local:%H:%M} IST; showing the"
                " best open ones by rating and delivery time."
            )
    if weather is None:
        notes.append("Weather wasn't available, so it wasn't used.")
    elif weather.raining:
        notes.append("It's raining near you, so closer restaurants rank higher.")

    return m.SuggestOutput(
        slot=slot,
        ist_time=f"{local:%H:%M}",
        restaurants=picks,
        weather=weather,
        notes=notes,
    )
