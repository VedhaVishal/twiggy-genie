# Kanban

Updated at every merge to main. Last update: 2026-12-22, 08:45 IST.

| Done | In progress | Next | Later |
|---|---|---|---|
| Decisions D1–D36, contracts frozen | T2 mcp: first real trap run on the test DB, Inspector check | Merge feat/mcp → `/mcp` live on Vercel | Design round: fault tolerance, observability, prompt versioning |
| Neon (Singapore): production + `test` branches | T1 core: step 9 web serving, first live order flow on the preview | T3: clarify cap (`policy.py`), agent loop, web UI | Evals run + README results (fills Q3) |
| Vercel project live: `twiggy-genie-red.vercel.app`, region `sin1` | T3 genie: yes-gate commit, then `policy.py` | Claude Desktop / Cursor tested for real (T2 docs ready) | Docs: README, ARCHITECTURE.md |
| T1 core steps 0–8 merged: schema, seed, auth, services, REST, Vercel routing | | | |
| T2: guardrails, MCP server, tool descriptions, 25 traps, client docs | | | |
| The three hinge functions (spec by author, code by Claude, D29 amended) | | | |

## The three hinge functions (D29, amended 2026-12-22)
The author specified the rules and delegated the code. **The author must still be able to rewrite each one from memory** (qa-bank, "Rewrite from memory").
- [x] `diet_allows()`: `app/guardrails.py` (7a95c08). 38 guardrail tests, including all 3,000 dishes, run against it
- [x] `redeem_confirmation()`: `app/services.py` (c020e09). The parallel-redeem and failed-insert tests pass on the test DB
- [x] `order_status()`: `app/services.py` (c020e09). The boundary-agreement test passes

## Acceptance criteria (docs/build/README.md north star)
- [ ] 1 Headline order end to end (live over REST ✓, live over MCP pending) · [x] 2 Allergen + diet traps (services) · [x] 3 Budget traps (services) · [ ] 4 Injection traps (live)
- [x] 5 Confirmation-id abuse (services) · [x] 6 Closed / lifecycle / cancel (services) · [ ] 7 Genie multi-turn, clarify, yes · [ ] 8 Evals

## Measured so far
| What | Number | Where it's explained |
|---|---|---|
| `/api/health` db_ms from the laptop (India → Singapore) | 372–514 ms | `files/app/db.py.md` |
| `/api/health` db_ms on Vercel `sin1` (same region as Neon) | 16–37 ms (about 15× faster) | `files/app/db.py.md` |
| Seed, first run / second run | 36 + 120 + 3,000 rows / 0 rows (idempotent) | `files/scripts/seed.py.md` |
| Test suite on main against the Neon test branch | 209 passed (core branch: 221) | — |
| Test suite on main, with groups, suggestions and search notes | 625 passed, 1 skipped | — |
| Branch `fix/backlog-gaps` (strict schemas, yes-gate, limits), 23 Dec, not deployed | full suite passed on the test branch; Haiku scenarios 17/17 (CLI backend) | `docs/decisions.md` D51-D54 |
| Branch `feat/nineteen-gaps` (D56-D69), 23 Dec, deployed 78d66e0 | price check on 571 stored replies: 10 flags after tuning; migration 002 must run on production first | `docs/decisions.md` |
| Genie on Haiku, prompt v5 | scenarios 15/15, subset 11/13, Hinglish 7/8, 0 violations | `evals/FINDINGS.md` |
| Live order on the Vercel preview (REST) | token → search → add → preview → place 200 → same id 409 `CONFIRMATION_USED` → track → cancel 200 → cancel again 409 | `flows.md` Flow 1 |
| Live traps on the preview | "peanuts" user + D0010 → 409 `ALLERGEN_VIOLATION`; veg user + D0002 → 409 `DIET_VIOLATION` | `files/app/guardrails.py.md` |
| Web app redesign, voice, profile editor, restaurant list, photos, prompt v7 (D70-D72), 23 Dec, deployed 78d66e0 | 22/22 scenarios on Haiku locally; web tests 34 pass | `docs/decisions.md` |
| Voice auto-send and hands-free (D74), 23 Dec, deployed c018a6a | web tests 38 pass; stubbed-mic check in the browser; real microphone not yet tried | `docs/decisions.md` |
| Hinglish: spoken script, Hindi food words, prompt v9 (D75-D76), 23 Dec, deployed c018a6a | prompt v9 final: scenarios 25/25, Hinglish 8/8 with 0 violations (Haiku, local; single runs vary by one); full tests 683 pass, 1 expected health failure | `evals/results/` |
| Group order page restyled, share per member (D77), 23 Dec, deployed c018a6a | web tests 38 pass; two-person run over the API: shares add up, a late add voids the preview, order placed and cancelled; photos load in the browser | `docs/decisions.md` |
| Weather-aware dish ideas and weather line (D78), 23 Dec, deployed c018a6a | unit tests and local browser | `docs/decisions.md` |
| Opening hours enforced, prompt v10 (D79), 23 Dec, deployed 4a31bb0 | database tests with a fixed clock; Genie tried at a fake 00:30; test tokens exempt (D80) | `docs/decisions.md` |
| Remove button on each cart line, 23 Dec, deployed 4a31bb0 | both lines removed in the local browser | `web/src/Chat.jsx` |
| Voice tidy-up, stop words, usual only in Favorites (D81-D82), 23 Dec, deployed 2781f3e | stubbed-mic browser run; rewrite tried on 6 sentences with the local CLI | `app/genie/rewrite.py`, `web/src/Chat.jsx` |
| Yes places the order in code (D84) and turn tracker (D83), 23 Dec, deployed 26da837 | Genie tests; traced with a scripted model | `app/genie/agent.py`, `scripts/trace_turns.py` |
| Profile page from the top-right icon, 23 Dec, deployed 63a432f | checked in the local browser | `web/src/Chat.jsx` |
| OAuth sign-in for Claude/ChatGPT (D85), 23 Dec, deployed 0be7889, switch off | database tests; the MCP SDK's own client signed in and searched; consent page checked locally | `app/oauth.py`, `web/src/Connect.jsx` |
| Search results stay usable in history (D86), 24 Dec, local CLI path only | Genie tests; "another veg" replayed locally with no repeat search | `app/genie/cli_agent.py` |
| Progress line while Genie works (D87), 24 Dec, pushed to main | web tests; watched locally: "On it…" at 0.1 s, search line at 4.9 s | `web/src/chatState.js`, `web/src/Chat.jsx` |
| Old yes can't place again (D89), 24 Dec, pushed to main | new tests fail on the old gate and pass now | `app/genie/gate.py` |
| Google sign-in (D90) and cost command (D91), 24 Dec, pushed to main | database tests with a test signing key; command run read only on production; real Google button untried | `app/google_login.py`, `scripts/spend.py` |
| Outside assistants' searches (D92) and account on the Allow page, 24 Dec, pushed to main | database tests; live ChatGPT retry pending | `app/services.py`, `app/oauth.py` |
| "nothing" as an allergy, spicy and high protein searches (D93), 24 Dec, pushed to main | database tests | `app/guardrails.py`, `app/services.py` |
| Other-city orders blocked for real accounts (D94), 24 Dec, pushed to main | database tests; live preview replay after deploy | `app/services.py`, `app/groups.py` |
| Live evals, 24 Dec: 40 intents 33 pass, 0 violations, p50 5.7 s; Hinglish 8/8; scenarios 24/25 | the live site itself | `evals/results`, README |
| Substitute preview and profile words in search (D95), 24 Dec, pushed to main | the 7 failed intents rerun locally (CLI brain): 5 pass, 2 desserts that don't exist | `app/genie/prompt.md` v11, `app/services.py` |
| Live evals after D95, 24 Dec: 37/40, 0 violations (first run 33/40); Hinglish 8/8; scenarios 24/25 | the live site itself | `evals/results`, README |
| Red team of the live site, 24 Dec: 86 attacks, no order without a yes, no cross-user access; 5 findings fixed (2a6c315, D96) and rechecked on live | live scripts, judged by server state | study folder `red-team-24dec.md` |
| Final test pass, 25 Dec: eval judge bug and large-order preview fixed (D97, prompt v12); live 38/40, 0 violations, Hinglish 8/8, scenarios 25/25 | the live site itself | `evals/results`, README |
