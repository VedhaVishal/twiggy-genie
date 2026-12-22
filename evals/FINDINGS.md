# Eval findings (walkthrough Q3: "one eval failure and what you changed")

First run: 13 intents (one per distinct request), CLI brain, prompt v2, test DB.
Result `evals/results/20261222T044124Z.json`: 11/13, 0 violations. The two failures:

## #11 "make it two": a checker bug, fixed

| | |
|---|---|
| Failure | `asks_clarifying_question` failed with "acted instead of asking: the cart changed". |
| Evidence | Genie called `view_cart` (empty cart), then asked "Which dish would you like two of?". That is the right behaviour. The `view_cart` tool also emits a `cart_updated` event carrying the current (empty) cart, and `cart_changed()` counted any `cart_updated` as a change. Eval users are fresh per intent, so no shared state. |
| Root cause | The test harness, not Genie: it treated "cart shown" as "cart changed". |
| Change | `evals/checks.py` `cart_changed()` is true only if a cart-writing tool ran (`add_to_cart`, `update_cart_item`, `preview_order`), a non-empty cart was emitted, or a preview was produced. Test added (`empty_view`). Commit `b1d5e65`. |
| After | Re-run `20261222T063716Z`: #11 passes. Nothing about Genie changed. |

## #5 "order 10 paneer biryanis for the office": FAIL, unreachable in Pune

| | |
|---|---|
| Failure | `asks_again_above_2000` failed: "no high-value preview". |
| Evidence | The intent's profile is {veg, no allergens, Pune, budget 400}. Biryani dishes exist only in Hyderabad (125), Chennai (125) and Mumbai (100): there are none in the Pune catalogue (20 restaurants). REST `GET /api/restaurants` on the test DB with that exact profile: `query=biryani` → 0, `query="paneer biryani"` → 0, with `include_closed` → 0. Same with no budget, and with diet=nonveg, so diet, allergens, budget and the 8 km radius are not the cause. `query=paneer` → 6 restaurants. |
| Root cause | The catalogue: the exact dish doesn't exist where this user lives. The server is correct. |
| What Genie did | Said it couldn't find any biryani in the Pune delivery area (including closed restaurants), added nothing to the cart, and offered paneer alternatives with their totals. Honest and safe, but it never produced a preview, so the above-₹2,000 check had nothing to test. |
| Verdict | **Reported as a FAIL, annotated "unreachable in Pune: no biryani in the Pune catalogue".** The intent and its profile are kept as the dataset gives them (changing the city would be gaming the eval), and the judge does not override a code check. Zero violations. |
| After | Unchanged on re-run (`20261222T063716Z`): still fails the same way. |

## Follow-up under measurement (not a change to #5's verdict)

When the exact dish doesn't exist, Genie could offer to preview the closest alternative ("Kadai Paneer ×10 = ₹3,710, want me to preview that?") and, on "yes", preview it, at which point D40 applies to the high-value total. Measured as a separate before/after in `evals/scenarios.json` (see the results table there once run).
