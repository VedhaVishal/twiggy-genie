# app/routes/chat.py
Owner: genie · Status: built and tested with a fake runtime · Decisions: D25, D34, D35, D38, D40

## What it does
Genie's HTTP surface: `POST /api/chat` and `POST /api/chat/confirm` (SSE streams), `GET /api/conversations/{id}` (reload) and `GET /api/orders/{id}/events` (order status stream).

## Where it sits
Called by: the web app (step 5), the eval harness (step 6). Calls: `runtime.session()`, `agent.run_turn()`, `services.track_order`. **Not registered in `app/main.py` yet** (core's file): it needs `app.include_router(chat_routes.router)` above the frontend block.

## Key lines
- `_start_turn`: opens the session and runs the checks **before** the stream starts, so a foreign conversation is a real HTTP 404 (D35) and the hourly limit (20, D38) a real 429. Only then does it return the `StreamingResponse`.
- The MCP session is opened **inside** `gen()`, not in the handler: it holds anyio cancel scopes, which must open and close in the same task, and Starlette runs the generator in the response task. The first real run hit "Attempted to exit a cancel scope that isn't the current task's" before this was moved; the fake-runtime tests now assert the same task enters and exits. The checks use a separate DB-only connection (`rt.store()`).
- `gen()`: always ends with `done` or `error` (sse_events.md); an unexpected exception becomes a generic `INTERNAL` error event, never provider text.
- `chat_confirm`: runs a normal turn with the Confirm click as the user's reply (D34/P4); the yes-gate then decides, so the button can't skip the checks.
- `order_status_events`: one lookup before streaming (404 for unknown or foreign orders), then the polling stream on its own connection. Browsers' `EventSource` can't send an Authorization header, so the web app must read it with `fetch`.

## If you changed it
`tests/genie/test_routes.py`: stream shape and id match, 404/429/422 before streaming, confirm button, history ownership, error event with no leak.

## Examiner questions
- **Q:** Why check ownership before streaming? **A:** After the first byte the status code is fixed at 200; checks must come first to return a real error.
- **Q:** Can the Confirm button place an order by itself? **A:** No. It's a "yes" for the latest preview; the gate still checks the id and, for big orders, the ack, and the server's single-use confirmation id is the final lock.
