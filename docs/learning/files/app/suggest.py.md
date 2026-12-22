# app/suggest.py
Owner: core · Status: built, tested; Open-Meteo checked live 2026-12-22 (Bengaluru 860 ms, Mumbai 747 ms from India) · Decisions: D46, D47, D19, D16

## What it does
`suggest_for_now(conn, user, q)` answers "what should I eat now?". It maps the IST hour to a meal slot (breakfast 06–11, lunch 11–15, snacks 15–19, dinner 19–23, late night 23–06), then ranks the restaurants search would return by rating, ETA, slot fit, whether their listed hours cover now, and the current weather. Exposed as `GET /api/suggestions/now?limit` and the MCP tool `suggest_for_now` (T2).

## Where it sits
Called by: `app/routes/bonus.py`, `app/mcp_server.py` · Calls: `services.search_restaurants` (the candidates), Open-Meteo over HTTPS · Data: reads `restaurants.open_hours`; writes nothing.

## Key lines
- `found = await search_restaurants(conn, user, m.SearchInput(limit=20))`: the candidates **are** search's result, so diet, allergens, unverifiable allergens, `is_open`, city and radius all hold with no second copy of the rules.
- Score `rating × 10 − eta × 0.3 + 5 (slot cuisine) + 8 (listed hours cover now)`, with rain doubling the ETA weight and ≥ 33 °C adding 3 for Desserts and Healthy. These only **rank**; nothing is filtered on hours or weather (D46). D19 says only `is_open` closes a restaurant, and the data lists no hours at all between 02:00 and 10:00, so a filter would return nothing at 3 am.
- **The honest note**: the 12 late-night restaurants (18:00–02:00) are all in Chennai, Hyderabad and Mumbai. At 23:30 in Bengaluru the note says "No restaurant in Bengaluru lists late-night hours; showing the best open ones…", and each `why` shows the real listed hours. Tested for Bengaluru (late night), Mumbai (03:00) and Hyderabad (late-night places first).
- `IST = timezone(timedelta(hours=5, minutes=30))`: a fixed offset. India has no DST, and `zoneinfo` on Windows would need the `tzdata` package.
- `now` is a parameter **for tests only**; the route and the tool never pass it, so clients can't pick the time.
- **Weather (D47)**: one `httpx` GET with a 1.5 s timeout; any exception gives `None` and a note, never an error. The cache key is lat/lng rounded to 0.1° (~11 km), valid 15 minutes, matching Open-Meteo's own 15-minute interval. The cache is per serverless instance, which is fine for a ranking hint.
- `why` is a fixed template ("Lunch pick · 4.5★ · 28 min · open now"), so restaurant text never reaches it.

## If you changed it
Filter on hours and late-night search in three cities returns nothing. Let weather throw and a slow third-party API takes down a core tool.

## Examiner questions
- **Q:** What if the weather API is down? **A:** It's skipped after at most 1.5 s, `weather` is null, a note says so, and the suggestions still come back. Tested with a simulated timeout.
- **Q:** Why not hide restaurants that are "closed" by their hours? **A:** D19: hours are display data and only `is_open` closes a restaurant; hiding by hours would contradict search and the cart. Hours move a restaurant down the list, and the note and `why` say so plainly.
