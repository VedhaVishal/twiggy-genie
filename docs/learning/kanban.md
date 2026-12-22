# Kanban

Updated at every merge to main. Last update: 2026-12-22.

| Done | In progress | Next | Later |
|---|---|---|---|
| Decisions D1–D36 | T1 core: step 0, Vercel + Neon deploy | T1: schema, seed, auth, eval token | MCP adapter on real services (T2, after core merge) |
| Contracts frozen | T2 mcp: step 1, guardrails | T2: MCP server + trap tests | Genie agent loop (T3, after `/mcp` merges) |
| Skeleton + build briefs | T3 genie: step 1, yes-gate | T3: clarify cap, web UI | Design round: fault tolerance, observability, prompt versioning |
| CLAUDE.md, north star | Learning docs | Author: `diet_allows()` | Evals run + README results |
| | | | Docs: README, ARCHITECTURE.md |

## Author-written functions
- [ ] `diet_allows()`: `app/guardrails.py`
- [ ] `redeem_confirmation()`: `app/services.py`
- [ ] `order_status()`: `app/services.py`

## Acceptance criteria (docs/build/README.md north star)
- [ ] 1 Headline order end to end · [ ] 2 Allergen + diet traps · [ ] 3 Budget traps · [ ] 4 Injection traps
- [ ] 5 Confirmation-id abuse · [ ] 6 Closed / lifecycle / cancel · [ ] 7 Genie multi-turn, clarify, yes · [ ] 8 Evals
