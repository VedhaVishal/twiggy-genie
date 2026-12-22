# app/errors.py
Owner: core · Status: built · Decisions: D35

## What it does
One exception type, `TwiggyError(code, message, details)`, for every refusal: allergen blocked, closed restaurant, expired confirmation. REST turns it into JSON with an HTTP status; MCP turns it into a tool result with `isError: true`.

## Where it sits
Raised by: services, guardrails, auth. Caught by: the FastAPI exception handler in `main.py` and the MCP adapter in `mcp_server.py`.

## Key lines
- `self.code = code`: a **stable machine code** (`ALLERGEN_VIOLATION`) separate from the human message. **Why:** an LLM recovers better from "ALLERGEN_VIOLATION: D0412 contains peanut" than from a stack trace, and the evals count violations by code.
- `HTTP_STATUS.get(self.code, 409)`: business-rule refusals default to 409 Conflict ("your request conflicts with the rules"), not 500. A 500 means *we* broke, and a refusal is the system working.
- `"INTERNAL": 500`: the one code that means we broke (mcp_tools.md). Without it, the 409 default would report a server fault as a business refusal, misleading REST clients and making eval failures look like correct guardrail behaviour. `tests/core/test_errors.py` pins both.

## If you changed it
A new code must also appear in `contracts/mcp_tools.md`, or clients won't know it exists.

## Examiner questions
- **Q:** Why return errors to the model instead of raising them? **A:** The model is the brain: it reads the error and adapts ("that has peanut; here's a safe alternative"). A crash teaches it nothing.
- **Q:** Why `NOT_FOUND` for another user's order? **A:** `FORBIDDEN` would confirm the order exists, which leaks information (D35).
