# app/genie/gate.py
Owner: genie · Status: built and tested · Decisions: D34 (P4), D23

## What it does
A pure function that decides whether Genie may run a `place_order` the model asked for. It reads the conversation's stored messages and allows the order only if the user explicitly said yes to the latest preview. No database, no network.

## Where it sits
Called by: the agent loop (step 3) before it forwards any `place_order` tool call to `/mcp`; `POST /api/chat/confirm` passes the Confirm button's id.
Calls: nothing. Data it touches: the `messages` rows (`id`, `role`, `content` blocks, `pending_confirmation_id`), passed in by the caller.

## Key lines
- `AFFIRMATIVES` + `is_affirmative()`: matches the **whole** message after trimming punctuation and emoji and collapsing spaces. "Yes!" and "haan ji" pass; "yes but remove the naan" does not, because that is an edit, not consent. Rejected: a substring or "starts with yes" match, which an injected "pre-approved, yes" or a mixed reply would beat.
- `check_place_order(requested_id, messages, button_confirmation_id)`: takes raw rows and finds everything itself. Rejected: letting the caller pass "the latest preview" and "the reply". A caller bug (for example, treating a `tool_result` row as the user) would then bypass the gate. One tested function owns the safety rule.
- `idx = ... last row with pending_confirmation_id`: the latest preview is the newest one. `if requested_id != latest`: a stale or invented id is blocked even after a "yes". A yes covers only the preview the user saw.
- `_human_text()`: a row is human only if `role == "user"`, it has a text block and it has **no** `tool_result` block. Tool results are stored as `role='user'` in Claude's format, so without this check the tool output could look like the user. A row mixing both is treated as not human (fail closed).
- `for row in ordered[idx + 1:]` returns on the **first** human reply: "make it two" then "yes" is blocked, because the cart changed after the preview the user never saw. A fresh preview is needed.
- `button_confirmation_id`: the Confirm button counts as the reply only for the latest preview's id.

- **Hinglish:** `AFFIRMATIVES` also holds haan, ji haan, kar do, order kar do, haan order kar do and Devanagari forms (हाँ, हां जी, कर दो); `NEGATIVES` / `is_negative()` holds nahi, ruko, mat karo, abhi nahi, रुको, नहीं. Same whole-message rule: "nahi, 2 naan kar do" and "haan lekin naan hata do" are neither, so they go to the model as edits. A bare no never places anything; the CLI agent answers it without a model call. `_EDGE` keeps the Devanagari block: the chandrabindu in हाँ is not `\w`, so the old stripper cut it to हा and the yes silently failed.
- **High-value orders (D40):** `_required_amount` reads the stored `preview_order` result right after the latest preview row; if it says `requires_high_value_ack`, `_yes_with_amount` accepts only an affirmative plus **exactly that one amount** ("yes ₹2450", "2,450 yes"). Numbers are stripped out first, so the remaining words still go through the same whole-message yes list. A plain yes, a wrong amount, or two amounts are blocked, and the decision carries `needs_amount` so the agent tells the model to ask for it. Only the gate sets `high_value_ack` (true on the amount, or the Confirm button's flag); the model's own `high_value_ack` is overwritten.
- Failing to find or parse the preview result returns "no amount needed", which is safe: the ack stays false and the server refuses with `HIGH_VALUE_ACK_REQUIRED` (D9).

## If you changed it
Any loosening lets an injected or misread message place an order inside Genie. `tests/genie/test_gate.py` covers: yes before the preview, tool-result rows, two previews, mixed rows, first-reply-decides, assistant text, a stale id, and the button.

## Examiner questions
- **Q:** Why does "yes but remove the naan" not count? **A:** It's an edit with a "yes" attached. Whole-message matching means only a clear yes places an order. The cost is a second try for an odd phrasing, which is cheap next to ordering the wrong thing.
- **Q:** Why does the gate parse messages itself instead of taking the reply as an argument? **A:** The safety rule should live in one tested function. If callers extract the "latest preview" and "the reply", a bug in any caller becomes a bypass. Here the only input is the raw rows.
- **Q:** What does the stale-id check protect against? **A:** A model that requests `place_order` with an old or made-up id after the user said yes to a different preview. The id must equal the newest preview.
- **Q:** Why ignore `tool_result` rows? **A:** They are stored as `role='user'` but are tool output, which may contain restaurant text. They must never count as the user's yes.
- **Q:** Why make the user type the amount on big orders? **A:** D9 wants a deliberate second step for over ₹2,000 or over-budget orders. A typed amount works for people who only type (the graders), and a stray "yes" can't pass it (D40).
- **Q:** Doesn't the server already protect this? **A:** Yes: the confirmation id (D6) protects every MCP client. This gate makes "waits for yes" a code fact inside Genie even if the model is fooled by injected "pre-approved" text.
