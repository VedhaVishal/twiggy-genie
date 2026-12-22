# Parallel build: 3 worktrees (D30)

| Terminal | Folder | Branch | Brief |
|---|---|---|---|
| T1 core | `D:\twiggy-genie-wt\core` | `feat/core` | [T1-core.md](T1-core.md) |
| T2 mcp | `D:\twiggy-genie-wt\mcp` | `feat/mcp` | [T2-mcp.md](T2-mcp.md) |
| T3 genie | `D:\twiggy-genie-wt\genie` | `feat/genie` | [T3-genie.md](T3-genie.md) |

`D:\twiggy-genie` stays on `main` and is used for merging only.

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

## Merge order
Day 1 (22 Dec): `feat/mcp` (guardrails) → `feat/core` (services, seed, REST) → `feat/mcp` (tool adapters on the real services). Day 2: `feat/genie` against the live `/mcp`.
