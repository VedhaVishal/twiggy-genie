# evals/scenarios.py (with scenarios.json, hinglish_intents.json, FINDINGS.md)
Owner: genie · Status: built, predicates unit-tested, scenarios run on the CLI brain · Decisions: D27, D28, D39

## What it does
Multi-turn edit scenarios ("make it two", "swap for something less spicy", "remove the rice", "make it jain", "cheaper option?", "same as last time", and two truthfulness traps). Each step is one user message; after it the **cart is read from `GET /api/cart`** and predicates run on that server state, relative to the previous step's cart.

## Key lines
- Server truth, not words: the pass/fail never trusts what Genie says it did. The one wording check, `no_false_change_claim`, only fires when the cart did NOT change but the reply claims a removal ("I've removed", "has been dropped"); denials ("nothing to remove") don't match.
- `check_step` is a pure function over (previous cart, cart, events, dishes, profile), so the predicates are tested without a server or a model (`tests/genie/test_evals_scenarios.py`). An unknown predicate fails loudly instead of passing.
- Setups name dishes that exist in the profile's city (a first run failed only because my setup asked for a dish pair that no restaurant sells; I fixed the scenario, not the check).
- `hinglish_intents.json`: 8 Hinglish intents in the dataset's own schema (our file; the dataset's `intents.json` is untouched). The optional `reply` field is what the simulated user says after a preview ("haan", "haan ji", "kar do").

## Examiner questions
- **Q:** What was the worst real failure you found? **A:** `FINDINGS.md`: after a failed add, "remove the dessert" made Genie say it had dropped something that was never in the cart and add a dish nobody asked for. 0/3 on prompt v2, 3/3 on v3. The server was right; the fault was Genie's claim.
- **Q:** Why not just have a judge read the transcript? **A:** Cart state is exact and free; the judge is kept for the two checks (clarifying question, refuse-or-alternative) that need language understanding.
