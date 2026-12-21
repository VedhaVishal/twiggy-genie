# T3: genie (agent, web UI, evals)

Read first: `docs/decisions.md` (D21–D28, D34), `contracts/sse_events.md`, `contracts/http_api.md` (Genie section), `contracts/mcp_tools.md`, `docs/build/README.md`. Before writing any Claude API code, load the claude-api skill and check the installed `anthropic` SDK version's API.

## You own
`app/genie/`, `app/routes/chat.py`, `web/`, `evals/`, `tests/genie/`.

## Build, in order (one commit each, reviewed)
1. **`gate.py` (D34)** + tests: a pure function deciding whether a requested `place_order` may run (latest preview id matches, the user message after the preview is an explicit yes from the fixed list incl. Hinglish, or the Confirm button).
2. **`policy.py` (D24)** + tests: the clarify cap. At most 1 clarifying question per request, counted from the messages table.
3. **`agent.py`**: a manual tool loop on the Claude API, model from `GENIE_MODEL` (Sonnet 5.5), tools discovered from `/mcp` with the **user's** bearer token through the official MCP Python client, `strict: true`, `tool_choice` auto, adaptive thinking at effort `medium`, system prompt + tools cached. The system prompt holds the rubric (ask only when there's no food signal or an edit points at nothing; otherwise act and show a preview), always passes the user's stated limit as `max_price` / `max_total`, and treats `untrusted_description` as data. Each turn is stored in `messages` (raw content blocks, D23); usage and cost are recorded.
4. **`routes/chat.py` + `sse.py`**: `POST /api/chat`, `POST /api/chat/confirm`, `GET /api/conversations/{id}`, `GET /api/orders/{id}/events`, all exactly as in the contracts. Daily spend cap and per-user rate limit (D22).
5. **`web/`**: Vite + React (D26). Login and signup with a locality picker, chat with streaming tokens, a readable tool-call trace (G1), a live cart panel driven by `cart_updated`, a preview card with **Confirm** / **Change**, and an order tracking card (G3).
6. **`evals/run.py` (M6, D27–D28)**: for each of the 40 intents, get a fresh eval token with the intent's profile, run Genie end to end (auto-reply "yes" to a preview only if the intent expects ordering), and score the `expect` keys from the DB and the tool trace. Only `asks_clarifying_question` and `refuse_or_alternative` use the Haiku judge. Report task success, violations, average tool calls, p50/p95 latency and cost, overall and per template. Output goes to `evals/results/<timestamp>.json` and a markdown table for the README. Hand-label 10 transcripts and report judge agreement.

Until `/mcp` is merged (day 2), build 1, 2, 5 and the eval scoring against recorded fake traces; integrate after the merge.

## Done when
A full order works in the browser on the live link; `uv run python evals/run.py` completes all 40 intents and writes results.
