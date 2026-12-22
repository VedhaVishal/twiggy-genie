# app/genie/settings.py
Owner: genie · Status: built · Decisions: D22, D37, D38

## What it does
Genie's tunable numbers from env vars: model timeout (60 s) and retries (2), tool calls per turn (8), chats per hour (20), daily spend caps ($10 public, a higher one for eval tokens), effort (`medium`), `max_tokens`. Also the price table used to compute cost per call.

## Where it sits
Called by: `agent.py`; step 4 (`routes/chat.py`) will use the rate limit and caps. Separate from `app/config.py`, which core owns.

## Key lines
- Every value reads an env var with the D37/D38 default, so the limits can change on Vercel without a deploy.
- `PRICES`: list prices per million tokens; cache writes cost 1.25× and reads 0.1× the input price. The cost shown is our estimate, not Anthropic's invoice.

## If you changed it
Wrong prices make the spend cap trip too early or too late. Env names to add to `.env.example`: `GENIE_MODEL_TIMEOUT_S`, `GENIE_MODEL_MAX_RETRIES`, `GENIE_MAX_TOOL_CALLS`, `GENIE_CHATS_PER_HOUR`, `GENIE_DAILY_CAP_USD`, `GENIE_EVAL_DAILY_CAP_USD`, `GENIE_EFFORT`, `GENIE_MAX_TOKENS`.

## Examiner questions
- **Q:** Why a global daily cap? **A:** The link is public until 31 Jan; the cap bounds the worst-case bill (D22, D38).
