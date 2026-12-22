# app/genie/agent.py
Owner: genie · Status: built, tested against fakes (no live API yet) · Decisions: D21, D22, D23, D24, D34, D37, D38, D39

## What it does
Runs one user turn of Genie as a manual Claude tool loop. The model proposes tool calls; our code runs them against `/mcp`, enforces the rules around the model (yes-gate, clarify cap, tool-call cap, spend cap), stores every row in `messages`, and yields SSE-shaped events.

## Where it sits
Called by: `routes/chat.py` (step 4) and `evals/run.py` (step 6). Calls: Claude via the injected client, `/mcp` via `McpTools`, `gate.py`, `policy.py`, `prompt.md`.
Data it touches: `messages` (through the `Store` it is given: raw content blocks, `is_clarifying`, `pending_confirmation_id`, `usage` JSON incl. `prompt_version`), spend (through `Spend`).

## Key lines
- `_dispatch` → `check_place_order(..., rows, button_id)`: a `place_order` the model asks for runs only if the gate allows it. Otherwise the server is never called; the model gets `AWAITING_USER_CONFIRMATION` and the UI gets a `guardrail` event. Rejected: relying on the prompt, because an injected "pre-approved" could fool it.
- `args["high_value_ack"] = bool(button_ack)`: the model can't set the second (over ₹2,000 or over budget) ack. Only the Confirm button carries it. A typed "yes" gets `HIGH_VALUE_ACK_REQUIRED` from the server, and the model is told to point the user at the button. Open point for the author: is that the right UX?
- `extra_system = None if may_ask_clarifying_question(rows) else NO_MORE_QUESTIONS`: the clarify cap (D24) is a system message appended per call and never stored. If the model asks anyway, one corrective retry runs (`corrected`). The rejected question's text was already streamed to the user (known limit).
- `final = turn.tool_calls >= max_tool_calls_per_turn` → `tool_choice: none`: at the cap (D38) the model gets one last tool-free call to say what is done. Calls past the cap inside one response get `TOOL_CALL_LIMIT`, not a run.
- `except McpUnavailable` in `_dispatch`: a failed read tool becomes `is_error` for the model, which carries on. A failed `place_order` becomes `ORDER_OUTCOME_UNKNOWN` and is **never retried** (D37): a blind retry could double-order; a user retry is safe because the confirmation id is single-use.
- `system=[{prompt, cache_control}, {profile}]`: the prompt block is byte-stable and cached; the user's profile comes after it (D39). Tools are sorted by name for the same reason.
- `thinking={"type":"adaptive"}`, `output_config={"effort":"medium"}`, `tool_choice auto`: Sonnet 5.5 can't disable thinking, and forced tool choice returns a 400. Effort is set explicitly because the model default is `high`.
- Refusal fallbacks are **left off on purpose**: a food-ordering agent has no reason to hit the safeguards, and a fallback would add a second model's behaviour to explain and evaluate.
- Assistant blocks are stored via `model_dump` unchanged, including thinking blocks, and history is append-only (preserved-thinking rules).

## If you changed it
`tests/genie/test_agent.py` covers: the headline flow and event order, the preview row flag, the blocked/allowed/stale/button `place_order` paths, both tool-cap paths, the clarify cap and its retry, error mapping, spend cap and recording, read-tool vs `place_order` outages, and the request shape (cache block, strict tools, effort, thinking).

## Examiner questions
- **Q:** Why a manual loop, not the SDK tool runner? **A:** We must interpose code between "model asks" and "tool runs" (the yes-gate, caps, event streaming, row storage). The manual loop is the human-in-the-loop pattern.
- **Q:** Where is "waits for yes" enforced? **A:** `check_place_order` in code, before any call to the server; the server's single-use confirmation id (D6) protects every other MCP client too.
- **Q:** What if the model keeps calling tools? **A:** Eight per turn (D38), then one tool-free call to summarise.
- **Q:** What if Claude or `/mcp` is down? **A:** Plain sentence plus an `error` event for the model; for tools, `is_error` to the model; `place_order` is never retried automatically.
- **Q:** Why is the profile outside the cached prefix? **A:** It varies per user; putting it in the prefix would make every user's cache different.
- **Q:** How do you know which prompt produced which eval score? **A:** `PROMPT_VERSION` is stored in `messages.usage` on every turn.
