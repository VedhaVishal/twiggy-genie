# data/localities.json
Owner: core · Status: tested · Decisions: D15, D16, D33

## What it does
The fixed list of places a user can live: 6 per city (36 in all), each a `{city, name, lat, lng}`. Every city has a **"City Centre"**, the average lat/lng of that city's 20 restaurants, where eval tokens put their user. `scripts/seed.py` loads it into the `localities` table; ids come from the `SERIAL` in file order.

## Where it sits
Read by: `scripts/seed.py` · Used through the DB by: signup (`locality_id`), `/api/eval/token` (City Centre), `services.search_restaurants` (the user's point for the 8 km radius and every ETA)

## Key lines
- `"City Centre"` = centroid of the city's restaurants (e.g. Bengaluru 12.96801, 77.5871). The eval token has only a city, and the graders' searches must find something; the centroid sits in the middle of the restaurants, so it sees 11–18 of the 20 within 8 km. Rejected: a landmark's real coordinates (e.g. MG Road), which in some cities fall at the edge of the restaurant cluster.
- The other 5 are real neighbourhoods with approximate real coordinates, chosen to fall **inside the city's restaurant bounding box**. Rejected: well-known names that fall outside the box: Adyar and Anna Nagar (Chennai), Mayur Vihar and Rajouri Garden (Delhi).
- Coordinates are approximate (4 decimals ≈ 11 m). They only need to be plausible: D15 chose a fixed picker over geocoding to stay deterministic and need no API key.

## If you changed it
`tests/core/test_localities.py` checks: all 6 cities present; unique `(city, name)` (the schema's `UNIQUE`); a City Centre in each city that equals the restaurant centroid; every locality inside its city's box; and **at least 5 restaurants within 8 km** of every locality (the smallest is Hauz Khas, with 6). Move a point out and search returns little or nothing for users there.

## Examiner questions
- **Q:** Why not let users type an address? **A:** That needs a geocoder: an API key, network calls and non-deterministic results. A picker keeps evals reproducible (D15). The cost is precision, which a 20 km/h constant-speed ETA doesn't have anyway.
- **Q:** Why does the City Centre matter so much? **A:** Every grader request comes through `/api/eval/token` with only a city, so every graded search measures its radius and ETAs from that point.
