# web/src/Chat.jsx
Owner: genie · Status: built; needs the live `/mcp` for an end-to-end run · Decisions: D25, D34, D40

## What it does
The main screen: the chat with streaming text and a readable trace of tool calls, the preview card with **Confirm order** and **Change**, the live cart panel, and (when an order exists) the tracking card.

## Where it sits
Called by: `App.jsx`. Calls: `POST /api/chat`, `POST /api/chat/confirm`, `GET /api/conversations/{id}`.

## Key lines
- `run(path, body, text)`: dispatches `send`, streams events into the reducer, and always dispatches a final `done`, so a dropped connection can't leave the box disabled. A 401 signs the user out.
- `Preview`: for orders needing the second ack (D9), the Confirm button stays disabled until the user ticks "I confirm the amount of ₹N". The button then sends `high_value_ack: true`, which the gate accepts (D40). Typing "yes ₹N" works too.
- `confirm()` calls `/api/chat/confirm` and not `place_order` directly: the button is just a "yes" (P4), and the yes-gate and server still decide.
- `change()`: puts "Change: " in the box instead of trying to edit locally; Genie edits through its tools and shows a new preview.
- Restores the last conversation from `localStorage` after a reload (text only).

## If you changed it
Reducer behaviour is tested in `chatState.test.js`. The component itself is checked by hand in the browser.

## Examiner questions
- **Q:** Can the UI order without the user's yes? **A:** No. The only order path is the Confirm button or a typed yes; both go through the gate (D34).
- **Q:** Why a tool trace in the UI? **A:** G1: the user and the examiner can see each step, including refused dishes with their reason.
