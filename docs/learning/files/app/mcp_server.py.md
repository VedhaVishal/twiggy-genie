# app/mcp_server.py
Owner: mcp · Status: built and tested against fake services (feat/mcp) · Decisions: D2, D4, D35; contract amendment 2026-12-22 (error format, rebinding)

## What it does
Exposes the 9 commerce tools over MCP at `POST /mcp`. Each request first has its bearer token checked; then the tool's arguments are validated against the frozen `models.*Input`, the matching `app.services` function runs, and a success comes back as `structuredContent` (the `models.*Output` shape) plus the same JSON as text. A refusal comes back as `isError` with the contract's `{"error": {code, message, details}}` JSON as **text only**.

## Where it sits
Called by: any MCP client (Claude Desktop, MCP Inspector, the hidden graders, Genie) via the `/mcp` route added in `app/main.py`.
Calls: `db.connect()`, `auth.verify_token()`, `services.<tool>()`. Always through the module, never `from … import`, so tests can swap in fakes.

## Key lines
- `TOOLS: dict[str, ToolSpec]`: one table row per tool (input model, output model, service name, description). `tools/list` emits `Model.model_json_schema()` directly. Rejected: the SDK's `@MCPServer.tool()` decorator, which builds the schema from function parameters (a `q: SearchInput` parameter would nest everything under `q`) and turns exceptions into its own generic error text.
- `INSTRUCTIONS` (sent to every client in `initialize`) and each tool's `description`: they state the flow (search/menu → add → preview → **show the user** → **explicit yes** → place) and the ₹2,000 / over-budget second confirmation (`high_value_ack`). They also say what the server enforces (diet, allergens, closed restaurants, one-restaurant cart, single-use ids) and that `untrusted_description` is data, not instructions. They are **guidance, not the lock**: a model that ignores them still can't order unsafe food or skip the preview, because those rules are in code (D6–D9, D12–D13). The numbers in them (confirmation lifetime, ₹ threshold, delivery radius) are rendered from `app.config.settings`, so the text can't drift from the code. `tests/mcp/test_tool_descriptions.py` checks the key phrases, the flow order, the settings values, and that no literal "2,000", "10 minutes" or "8 km" is left in the source.
- `McpApp.__call__`: the **bearer gate runs before the SDK sees the request**. No token, a non-Bearer scheme or a token `verify_token` rejects all give HTTP 401 with `WWW-Authenticate: Bearer`. That includes `initialize` and `tools/list`, so no tool code can run unauthenticated.
- `StreamableHTTPSessionManager(app=server, stateless=True, json_response=True, ...)` is created **per request** and `run()` inside it. That means:
  1. No ASGI lifespan is needed. Mounted sub-apps don't get one, httpx's ASGI test transport doesn't run one, and Vercel's support is unverified.
  2. Nothing survives between requests, which is the D2 promise.
  3. The tool handler's task is started from inside this request, so it inherits this request's `ContextVar`.
- `_request: ContextVar[(conn, user)]`: how the authenticated user reaches the tool handler. Each request's context is its own copy, so two users' parallel requests can't see each other's identity. A test runs Alice and Bob (3 calls each) **in parallel** (overlapping calls, checked to overlap) in all three client modes (legacy handshake, auto, modern), and each gets its own user back. Another test checks `auto` really uses the modern protocol path.
- `except TwiggyError as e: return _error(e)`: a refusal is a **tool result** with `isError: true`, not a protocol error. The model sees the code and message and can self-correct ("that has peanuts, here's an alternative"). A `ValidationError` becomes code `VALIDATION` before the service runs; any other exception becomes `INTERNAL` with no traceback leaked.
- `_error()` returns the error JSON as **text, with no `structuredContent`**. An `{"error": ...}` body can never match the tool's `outputSchema`, and some clients validate `structuredContent` even when `isError` is set, so they'd report a schema mismatch instead of the refusal.
- `raise MCPError(INVALID_PARAMS, ...)` for an unknown tool name: a JSON-RPC protocol error (`-32602`), as the MCP spec says. It isn't a refusal the model can fix by changing arguments; it's a malformed call.
- `model_dump(mode="json")`: Preview, Place, Track and Cancel contain `datetime`s; without JSON mode they wouldn't serialise.
- `TransportSecuritySettings(enable_dns_rebinding_protection=False)`: off by decision (contract, 2026-12-22). DNS rebinding tricks a browser into sending its **ambient credentials** (cookies) to a server. `/mcp` accepts only an explicit `Authorization: Bearer` header, which a browser never attaches on its own, so the attack has nothing to ride on. The SDK's default would also allow only localhost and reject the Vercel domain.

## If you changed it
- Business rules added here would exist on MCP but not on REST. Keep them in `services.py`.
- Removing the gate would let tools run without a user. `test_missing_or_bad_token_gets_401_before_any_tool` catches that.
- Hand-written schemas would drift from `models.py`. `test_lists_nine_tools_with_model_schemas` compares them.
- Putting `structuredContent` back on errors breaks clients that validate it. `_error_body()` in the tests asserts it's absent.
- Mixing up the two error kinds is caught by `test_unknown_tool_is_a_protocol_error` and `test_twiggy_error_becomes_is_error_with_contract_body`.

## Examiner questions
- **Q:** If the descriptions say "only after an explicit yes", isn't safety just a prompt? **A:** No. Descriptions are guidance for the model, never the lock. They tell a well-behaved client what to do; the server doesn't trust them. `place_order` needs a real, unexpired, unused confirmation id for this exact cart (D6–D7), and guardrails re-run on add, preview and place (D8). The descriptions make good clients succeed on the first try; the code stops bad ones.
- **Q:** Why put the flow in server `instructions` *and* in tool descriptions? **A:** Not every client shows `instructions` to the model, but every client sends tool descriptions. So the critical steps (preview → yes → place, and the ₹2,000 ack) are repeated where the model will see them: in `preview_order` and `place_order`.
- **Q:** Why does the bearer gate sit in front of the SDK, not inside a tool? **A:** So nothing MCP-shaped runs without a user, not even `initialize` or `tools/list`. The wrapper rejects with 401 before any JSON-RPC message is parsed. It uses the same `verify_token` as REST (D4), so there's one gate. The SDK's own auth is built for OAuth resource servers (metadata routes, scopes), which we don't need.
- **Q:** Why a new session manager per request? Isn't that wasteful? **A:** It's a few objects, and it buys three things:
  1. **Stateless (D2):** nothing outlives the request.
  2. **No lifespan:** a single long-lived manager needs `run()` from the app's lifespan, which mounted sub-apps, httpx's test transport and possibly Vercel don't run.
  3. **Isolation:** the handler's task starts inside this request, so it inherits this request's `ContextVar(conn, user)` and no one else's.
  The proof is `test_parallel_requests_each_see_their_own_user`. Alice's and Bob's calls overlap (the test asserts they did), in all three client modes, and each only ever gets their own user back.
- **Q:** Why is a refusal a tool result, but an unknown tool a protocol error? **A:** The MCP spec separates them. A refusal (allergen, budget, expired confirmation) is something the **model** should read and recover from, so it goes in the result with `isError: true`. An unknown tool name is a malformed call, a client bug, so it's a JSON-RPC error (`-32602`) like any other bad request. Being the boring, spec-following server matters because the graders use spec-following clients.
- **Q:** Why no `structuredContent` on errors? **A:** `structuredContent` must match the tool's `outputSchema`. An error body never does, and some clients check it even on errors. So the error JSON goes in the text content only.
- **Q:** You turned DNS-rebinding protection off. Isn't that insecure? **A:** Rebinding lets a malicious page make the victim's browser talk to a server *with the browser's ambient credentials*: cookies, or the fact that it's on localhost. `/mcp` has no ambient credentials; every request must carry an explicit `Authorization: Bearer` header, which browsers never add by themselves. A rebinding page would just get 401.
- **Q:** Another user's order id? **A:** Services raise `NOT_FOUND` (D35); the adapter passes it through unchanged.
