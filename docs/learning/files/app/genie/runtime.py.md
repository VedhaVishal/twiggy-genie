# app/genie/runtime.py
Owner: genie · Status: built; wiring exercised only through fakes until `/mcp` is merged · Decisions: D21, D37

## What it does
Builds everything one chat request needs: a DB connection, an MCP session with the user's token, the Claude client (60 s timeout, 2 retries) and an `Agent`. Routes ask it for a session; tests replace it with fakes.

## Where it sits
Called by: `routes/chat.py` through the `get_runtime` dependency. Calls: `db.connect`, `open_mcp`, `SqlStore`, `SqlSpend`, `Agent`.

## Key lines
- `profile_of()`: the only user data the model sees: diet, allergens, unverifiable allergens, budget, city. No email, address or coordinates.
- `session()`: a context manager, so the DB connection and MCP session are closed even if the client disconnects mid-stream.
- `resolve_mcp_url()`: `MCP_URL` wins (local runs, evals); otherwise Genie calls its own `/mcp` at the host the request came in on, so a Vercel preview URL needs no setting. Caveat: it trusts the request's scheme, so behind a proxy that reports `http` the self-call would use `http`; a deploy check covers it.
- `client()`: created once per process, with the D37 timeout and retries.

## If you changed it
Route tests swap this whole class for a fake (`tests/genie/test_routes.py`).

## Examiner questions
- **Q:** Why a runtime object? **A:** One seam where all I/O is created, so the routes stay thin and the tests need no network.
