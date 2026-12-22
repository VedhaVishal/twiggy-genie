# app/genie/policy.py
Owner: genie · Status: built and tested · Decisions: D24

## What it does
Enforces "at most one clarifying question per request" by counting flagged rows in the conversation's messages. The model judges whether a request is ambiguous; this code only caps how many times it may ask.

## Where it sits
Called by: the agent loop (step 3), which flags an assistant turn `is_clarifying` when it stores it, asks `may_ask_clarifying_question()` before letting the model ask, and otherwise tells it to act on defaults and show a preview.
Calls: nothing. Data it touches: `messages` rows (`id`, `role`, `is_clarifying`, `pending_confirmation_id`), passed in by the caller.

## Key lines
- `MAX_CLARIFYING_QUESTIONS = 1`: the D24 limit as one named constant. Acting is cheap because nothing orders without a preview and a yes; asking always costs a turn.
- `start = i + 1` on every row with `pending_confirmation_id`: a request ends at a preview. After one, the user has something concrete to react to, so "make it vegan" is a new request with its own one question. Rejected: counting the whole conversation, which would leave Genie unable to ask anything after the first question of the session. This reading of "per request" is my interpretation of D24 (needs author confirmation).
- `row.get("role") == "assistant" and row.get("is_clarifying")`: only assistant rows count, so a user row can't use up or reset the cap.
- `sorted(messages, key=id)`: the order comes from the ids, not from the caller's list order.

## If you changed it
Raising the cap or widening the window makes Genie interrogate users; dropping it lets the model keep asking instead of acting. `tests/genie/test_policy.py` covers the first/second question, a new request after a preview, and ordering.

## Examiner questions
- **Q:** Why is the cap in code and the ambiguity judgement in the prompt? **A:** Ambiguity is semantic, so the model judges it. The limit is mechanical, so code enforces it and no prompt tweak or injection can raise it.
- **Q:** What happens after the one question? **A:** The agent acts on stated defaults (the user's profile diet, allergens and budget) and shows a preview. The user can still say no or change it.
- **Q:** What counts as "one request"? **A:** Everything since the latest preview. A preview ends a request, and the next user message begins a new one.
- **Q:** Why count from the database, not memory? **A:** The server is stateless on Vercel serverless, so the messages table is the only state that survives between turns.
