# app/genie/store.py
Owner: genie · Status: built; SQL tests written but not yet run (no test DB in this worktree) · Decisions: D22, D23, D35, D38

## What it does
Genie's database access: conversations and the `messages` rows (raw Claude blocks), the hourly chat count, and daily spend in `usage_daily`.

## Where it sits
Called by: `runtime.py` (builds one per request on the request's connection), `routes/chat.py`, `agent.py` (through the `Store` and `Spend` interfaces). Tables: `conversations`, `messages`, `users` (is_eval), `usage_daily`.

## Key lines
- `owns()`: a conversation id that isn't yours is just "not found" (D35), so ids don't leak.
- `append()` stores `content` as JSONB exactly as Claude returned it, plus `is_clarifying`, `pending_confirmation_id` and `usage` (D23).
- `history()` drops `thinking` blocks before sending a reload to the browser; they stay in the table for the model.
- `chats_last_hour()`: counts `role='user'` rows that are **not** tool results, so a turn with five tool calls is still one chat (D38).
- `SqlSpend`: scopes `global` (public link), `eval` (own higher cap, D38) and each user id. `record()` is an upsert (`ON CONFLICT … DO UPDATE`), so concurrent turns add up instead of overwriting. The day is the UTC date.

## If you changed it
`tests/genie/test_store.py` (needs `TEST_DATABASE_URL`): round trip, ownership, thinking hidden, human-message count, eval flag, spend caps and upsert.

## Examiner questions
- **Q:** How does the spend cap work without a background job? **A:** Each model call checks today's total in `usage_daily` first and adds its cost afterwards; no worker needed on serverless.
- **Q:** Can two parallel turns overshoot the cap? **A:** Slightly, by one call each; the cap is a cost guard, not an accounting system.
