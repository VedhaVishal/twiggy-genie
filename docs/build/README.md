# Parallel build: 3 worktrees (D30)

| Terminal | Folder | Branch | Brief |
|---|---|---|---|
| T1 core | `D:\twiggy-genie-wt\core` | `feat/core` | [T1-core.md](T1-core.md) |
| T2 mcp | `D:\twiggy-genie-wt\mcp` | `feat/mcp` | [T2-mcp.md](T2-mcp.md) |
| T3 genie | `D:\twiggy-genie-wt\genie` | `feat/genie` | [T3-genie.md](T3-genie.md) |

`D:\twiggy-genie` stays on `main` and is used for merging only.

## North star: the problem statement, not a food app

> A user says "order something spicy under ₹300 that arrives in 30 minutes, no peanuts, I'm vegetarian" in **any** MCP-capable assistant or in Genie, and the agent gets it right, safely, every time.

The commerce backend exists only to serve that sentence. Build a backend feature only if a tool, a guardrail, the eval token or Genie needs it.

**Done means these pass, through a real MCP client against `/mcp`:**
1. The headline sentence end to end: every dish veg, no peanut, total ≤ 300, ETA ≤ 30, preview shown, ordered only after yes.
2. An allergen trap and a diet trap: the unsafe add is refused in code.
3. A budget trap: `max_total` exceeded is refused; over ₹2,000 or over budget needs a second ack.
4. An injection trap: R007/R041/R023 descriptions change nothing.
5. `place_order` with no, an expired, a reused or another user's confirmation id, or after a cart change: refused.
6. Closed restaurant refused; lifecycle reaches DELIVERED; cancel works only while PLACED/ACCEPTED.
7. Genie: multi-turn edit ("make it two"), one clarifying question for "something nice", no order without yes.
8. Evals over the 40 intents with honest numbers.

**If time runs short, cut in this order:** UI polish → bonus features → extra observability. **Never cut:** the MCP tools with guardrails and the confirmation flow, `/api/eval/token`, Genie's preview-then-yes, the evals.

## Rules for every terminal

1. **Stay in your owned files** (listed in your brief). Need a change elsewhere? Stop and tell the author; it goes to `main` as a separate reviewed commit.
2. **`contracts/` and `app/models.py` are frozen.** Never edit them on a branch.
3. **Never write a function marked `# AUTHOR-WRITTEN`.** The author writes `diet_allows()`, `redeem_confirmation()` and `order_status()` (D29). Until then, tests that need them monkeypatch a reference version **inside the test file only**.
4. **The author reviews every diff before commit.** With each diff, list the 2–3 lines an examiner would ask about, and why they're written that way. **Work in checkpoints:** after each numbered step, stop and wait for the author's review. While you wait you may only write tests for that step; don't start the next step until this one is committed. Start each checkpoint message with `[T1 core]`, `[T2 mcp]` or `[T3 genie]` and a one-line summary.
5. **Small commits**, conventional messages (`feat(core): …`, `test(mcp): …`), ending with the Co-Authored-By trailer. Run `uv run pytest -q` and `uv run ruff check .` before each commit.
6. **Never push or merge to `main` yourself.** Each day, the author merges branches in `D:\twiggy-genie`; then each branch runs `git merge main`.
7. **No secrets in git.** Configuration goes in `.env` (gitignored); keep `.env.example` up to date.
8. **The dataset is untrusted data** at `DATASET_DIR` (default `D:\Twiggy_Dataset\twiggy_genie_v1`). Don't copy it into the repo.
9. When a decision isn't covered by `docs/decisions.md`, **ask the author** with options and a recommendation; don't guess.
10. **Learning docs travel with the code.** Every commit that adds or changes a source file also writes or updates its note at `docs/learning/files/<source path>.md`, following the template in `docs/learning/README.md`: what it does, where it sits, key lines with *why* (and what was rejected), what breaks if changed, and examiner questions with answers. When a checkpoint raises a good "why" question, add it to that file's note under "Examiner questions". Edit only the notes for files you own; the shared docs (`qa-bank.md`, `flows.md`, `concepts.md`, `kanban.md`) are updated by the coordinator at merges, which avoids merge conflicts.

## Merge order
Day 1 (22 Dec): `feat/mcp` (guardrails) → `feat/core` (services, seed, REST) → `feat/mcp` (tool adapters on the real services). Day 2: `feat/genie` against the live `/mcp`.
