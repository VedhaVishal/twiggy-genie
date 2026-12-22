# app/guardrails.py
Owner: mcp (author writes `diet_allows`) · Status: stub, being built on feat/mcp · Decisions: D12, D13, D14

## What it does
Pure functions that decide whether a dish is safe for a user (diet, allergens) and clean restaurant text of injected instructions. No database, no network: give inputs, get an answer.

## Where it sits
Called by: `services.py` on search (filter), add to cart, preview **and** place (re-check); `scripts/seed.py` (sanitising descriptions once at load).

## Key lines
- `diet_allows()` (**AUTHOR-WRITTEN**): veg → `veg` only; jain → `veg` and `jain_friendly`; eggetarian → `veg` or `egg`; nonveg → anything.
- `normalize_allergens()` returns `(canonical, unverifiable)`: "nuts" becomes peanut + tree_nut; "sesame" can't be checked against our data, so it's kept separately and **blocks every add** (fail closed).
- `dish_violations()` returns a **list of reasons**, not a bool, so the model can explain *why* and offer an alternative.
- An egg allergy also blocks `veg_type == "egg"`: belt and braces, in case a dish's allergen list misses the egg.

## If you changed it
A guardrail weakened here weakens it for every client, Genie and Claude Desktop alike. The tests run every dataset dish against every intent profile.

## Examiner questions
- **Q:** Why pure functions? **A:** They're the most important rules, so they must be the easiest to test exhaustively: 3,000 dishes × every profile in milliseconds, no database.
- **Q:** Why fail closed on unknown allergens? **A:** A missed allergen can hurt someone; a refused order only inconveniences them. The asymmetry of harm decides it.
- **Q:** Doesn't sanitising descriptions stop injection? **A:** Only partly: a blocklist misses new phrasings (a first regex caught 6 of our 8). The real defence is that no text can change state; every order needs typed parameters and a confirmation id.
