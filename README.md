# Twiggy Genie

Order food from any AI assistant, over MCP. Built for India AI Open 2026, Round 2 (Build).

Live: <https://twiggy-genie-red.vercel.app> · MCP endpoint: `https://twiggy-genie-red.vercel.app/mcp`

Three pieces:

- **Twiggy Commerce API**: restaurants, menus, carts, orders and an order-status simulator, seeded from the provided dataset.
- **Twiggy MCP server**: remote Streamable HTTP at `/mcp`, with a bearer token per user.
- **Genie**: Twiggy's own web agent, which uses the same MCP tools.
  It takes voice too (Chrome or Edge): English or Hinglish, auto-send and a hands-free mode, with a tap still needed to confirm an order.

## Test logins

| For | How |
|---|---|
| Web app | **Sign up** on the login page with any email and a password (no email check, under a minute), or **Continue with Google** |
| API and MCP | a test token, below: it creates a fresh user with the profile you send |

## Get a test token

```
curl -X POST https://twiggy-genie-red.vercel.app/api/eval/token \
  -H "content-type: application/json" \
  -d '{"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru"}'
```

Send the returned `token` as `Authorization: Bearer <token>` to `/mcp` or the REST API.

**Opening hours.** For normal accounts a restaurant takes orders only when `is_open` is true and the time in India is inside its `open_hours`. Test-token accounts follow `is_open` alone, the dataset's rule, so test runs give the same result at any hour.

## Connect an MCP client

Streamable HTTP, stateless, `Authorization: Bearer <token>` on every request. Step-by-step setup for MCP Inspector and Claude Desktop: [docs/mcp-inspector.md](docs/mcp-inspector.md).

### Sign in from a connector screen (OAuth)

When `OAUTH_ENABLED=1` and `PUBLIC_URL` is set, an app that supports OAuth only needs the address `<PUBLIC_URL>/mcp`. It registers itself, opens Twiggy's login, and the user presses Allow. The token it gets works on `/mcp` only. Allowed return addresses: Claude, ChatGPT and localhost. Test tokens keep working. Needs `contracts/migrations/003_oauth.sql`.

### Cost so far

```
uv run --env-file <file with DATABASE_URL> python -m scripts.spend --budget 5
```

## Feature status

| Requirement | Status | Notes |
|---|---|---|
| M1 Auth and profile | Done | email and password or Google; diet (veg, Jain, eggetarian, non-veg), allergens, budget, address |
| M2 Commerce API | Done | cuisine, price, rating and ETA filters. Veg is filtered by the profile's diet, or by "veg" in the search words |
| M3 MCP server | Done | 14 tools with input and output schemas at `/mcp`; bearer token, or OAuth for connectors |
| M4 Genie agent | Done | multi-turn edits, at most one clarifying question, preview then "yes" |
| M5 Guardrails in code | Done | allergen, diet, over ₹2,000, injected descriptions |
| M6 Evals | Done | 40 intents, results below |
| G1 Streaming and tool trace | Done | |
| G2 Memory from past orders | Done | "my usual", likes and dislikes |
| G3 Live order tracking | Done | server-sent events into the order card |
| Voice | Done | speech in and out in Chrome or Edge; a tap still confirms an order |
| Hinglish | Done | 8 of 8 live requests pass |
| Group orders | Done | shared link; only the organiser places |
| Time and weather suggestions | Done | |

## Eval results

Run against the live site on 24 Dec 2026: the Messages API with `claude-haiku-5-5`, prompt v11, commit `002d388`. Constraints are checked by code against server data; a judge model scores only "asked a question" and "refused or offered an alternative".

**Correction (25 Dec):** the reports for this run name `claude-sonnet-5-5` as judge, but a bug made the CLI judge use `claude-haiku-5-5`, the same model as Genie. The bug is fixed. Scoring the same saved answers again with `claude-sonnet-5-5` gives 38/40 (the two judges agree on 16 of 17 verdicts); the table keeps the original score.

| Intents | Task success | Constraint violations | Avg tool calls | p50 | p95 | Genie model cost |
|---|---|---|---|---|---|---|
| 40 | 37 (92%) | 0 | 2.95 | 5.7 s | 9.4 s | $0.05 |

**Read this with the numbers:**
- **The system was tuned on these 40 intents.** The first live run (prompt v10) passed 33. We then changed the prompt and search to fix some of its failures and ran all 40 again, so 92% is not a score on unseen requests.
- In 2 failures no vegetarian, tree-nut-free dessert exists within range of that user, so no order preview is possible (ids 20, 34).
- In 1 the Haiku judge did not accept that the offered alternatives were shown to be soy-free (id 10); the Sonnet judge did.
- The judge ran through the local Claude Code CLI and has not been checked against hand labels.
- Also run live: 8 Hinglish requests (8 pass) and 25 multi-turn scenarios (24 pass). In the one that failed, Genie asked before replacing the cart with another restaurant's dish.
- Single runs can vary by one or two.

Raw results are in [evals/results](evals/results): `20261224T084943Z-12700`, `20261224T085233Z-24320` and `scenarios-live-v11-20261224T085625Z-29488` (first live run: `20261224T081244Z-19876`). To reproduce against a local server (add `--base-url <deployment>` for the live one):

```
# server, in one terminal
GENIE_BACKEND=cli GENIE_CLI_MODEL=haiku uv run uvicorn app.main:app   # on Windows add: --loop asyncio:SelectorEventLoop
# evals, in another
JUDGE_MODEL=claude-sonnet-5-5 uv run python -m evals.run
uv run python -m evals.scenarios
```

The `NAME=value command` form is for bash. In PowerShell set them first: `$env:GENIE_BACKEND='cli'`.

## Setup: run it locally

Needs Python 3.12, [uv](https://docs.astral.sh/uv/) and a Postgres database. The web app is committed already built (`web/dist`); Node is only needed to change it. Every setting is listed in [.env.example](.env.example).

```
uv sync
cp .env.example .env                      # fill in the database URL and secrets
uv run python -m scripts.apply_schema
uv run python -m scripts.seed --dataset <dataset folder>
uv run uvicorn app.main:app --reload      # on Windows add: --loop asyncio:SelectorEventLoop
uv run pytest -q
```

The web app's build is committed in `web/dist`. To rebuild it: `cd web`, then `npm install` and `npm run build`.

## AI usage log

**Where AI was used**
- **Building:** Claude Code wrote the code, tests and documentation, at times in parallel sessions (commerce and MCP, agent, web) against contracts frozen first. Commits carry a `Co-Authored-By` line.
- **In the product:** Genie runs on `claude-haiku-5-5`; a judge model scores two subjective eval checks (set `JUDGE_MODEL` to one other than Genie's).

**What the author did**
- Made the design decisions, mostly by answering questions before code was written. They are recorded with reasons and costs in [docs/decisions.md](docs/decisions.md).
- Set up the accounts and secrets (Neon, Vercel, API key, Google client) and approved database changes and deploys.
- Used the live app and reported what was wrong, which led to real fixes.

**Where the AI was wrong, and how it was caught**

| What broke | Found by | Fix |
|---|---|---|
| An old "yes" placed the order again on later messages (an AI change caused it) | the author, in a live chat | D89 |
| "nothing" typed as an allergy blocked every dish | the author, in a live chat | D93 |
| A dish from another city previewed with a 46-hour delivery time | the author, trying group orders | D94 |
| An outside assistant got empty results and filled the gap from the web | the author, in ChatGPT | D92 |
| The eval reports named Sonnet as judge while Haiku did the judging | the outside test run before submission | the runner now passes `JUDGE_MODEL` to the CLI judge (D97) |
| The first injection filter caught 6 of the 8 planted texts | checking it against the dataset | second layer: the confirmation id |

**Where AI is deliberately not trusted:** diet, allergens, budget, closed restaurants and confirm-before-order are decided by code, whatever the model says.

## Known limits

- `/mcp` cannot prove that an outside app asked its user before `place_order`. The confirmation id still binds the order to one previewed cart.
- The injection filter is a blocklist. The confirmation id, not the filter, is what stops an unwanted order.
- Login, signup and `/mcp` rate limits are counted per server instance.

Design: [ARCHITECTURE.md](ARCHITECTURE.md). Decisions and their reasons: [docs/decisions.md](docs/decisions.md).
