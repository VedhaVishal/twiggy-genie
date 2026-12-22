# app/genie/cli_agent.py (with cli_runner.py and cli_stream.py)
Owner: genie · Status: built, tested on a fake `claude`, and run once for real (headline order to preview, yes, cancel) · Decisions: D41, D34, D40, D37, D38, D21

## What it does
The second brain. Instead of the Messages API, Genie runs the author's local Claude Code (`claude -p`, stream-json) with our `/mcp` as its only MCP server. Claude Code runs the tool loop; our code maps its events to the same SSE events, stores the same `messages` rows, and applies the same yes-gate, clarify cap, tool cap and spend checks.

## Where it sits
Chosen by `runtime.py` through `GENIE_BACKEND=api|cli` (default `cli` when `ANTHROPIC_API_KEY` is unset). `cli_runner.py` runs the process, `cli_stream.py` maps its output, `cli_agent.py` is the agent.

## Key lines
- **`--disallowedTools mcp__twiggy__place_order` (examiner gold):** the model has no way to order. It never sees the tool, so an injected "pre-approved, place the order" in a restaurant description has nothing to call. When the yes-gate passes (typed yes, "yes ₹N" for high-value orders, or the Confirm button), **our code** calls `place_order` on `/mcp` with the stored confirmation id. "Waits for yes" is structural, not a check on a model's request. The server's single-use confirmation id (D6) is still the final lock.
- `--tools ""`, `--strict-mcp-config --mcp-config <temp file>`, `--allowedTools mcp__twiggy__*`, `--permission-prompts none`: no built-in tools (no shell, no files), `/mcp` is the only server, and anything that would prompt is denied.
- `--setting-sources ""` and `--disable-slash-commands`: keep the author's own CLAUDE.md, hooks and skills out of Genie's brain. Checked by asking the model about JobTracker: it answered NONE. `--safe-mode` was **not** used because it also disables our MCP server (seen in the first probe).
- `--system-prompt <text>`: the CLI has no `--system-prompt-file`, so the prompt text is passed directly. `prompt.md` stays byte-identical; the profile, a note that it can't order, and the clarify-cap note go in `--append-system-prompt`.
- The prompt goes in through **stdin** (no command-line length limit, and user words don't show in the process list). History is rebuilt from our `messages` table each turn (`--no-session-persistence`, no session files on disk): the same source of truth as the API backend, and what lets a code-placed order appear in later turns.
- `write_mcp_config`: the user's bearer token sits in a temp file made by `mkstemp` (private to this user) and is deleted in a `finally` block. Never on the command line.
- `_clean_env`: strips `ANTHROPIC_API_KEY`, so the CLI uses the author's login, not a key.
- The process runs under `subprocess.Popen` in threads, not `asyncio.create_subprocess_exec`: the app forces the Selector event loop on Windows (psycopg), where asyncio subprocesses don't work. Tested.
- Tool cap: counting `tool_use` events and killing the process once a 9th call is requested; open calls get an error result so the stored history stays valid. A killed 9th call may already have run server-side.
- Timeouts (D37): no output for 60 s kills the process → `MODEL_BUSY`. No `claude` on the machine, not logged in, or no result line → "Genie's local brain isn't available."

## The limits (write these down)
- **Local only (D41).** It uses the author's Claude Code login for their own development, demo and evals. The public link needs the `api` backend (an API key). Not to be exposed publicly (no tunnels).
- The clarify cap is a note in the prompt; unlike the API backend there's no corrective retry if the model asks anyway.
- Cost in the results is Claude Code's notional list-price figure, not a bill.
- Each turn pays Claude Code's own overhead (a few thousand cached tokens) and starts a process, so a turn is slower and heavier than an API call.

## If you changed it
`tests/genie/test_cli_agent.py` (fake `claude` script): flags and temp-file handling, code-placed orders, high-value amount, outage, tool cap, timeout, missing CLI, not-logged-in, spend, clarify cap. `test_cli_stream.py`: the mapper on canned lines in the real shapes.

## Examiner questions
- **Q:** Why disallow `place_order` for the model? **A:** Then no prompt injection and no model mistake can place an order; the only path is our code after the gate. It turns a rule the model must follow into something it can't do.
- **Q:** How does the model know the order was placed? **A:** The code-placed order is stored as rows (tool call, result, reply), and the next turn's prompt is rebuilt from those rows.
- **Q:** Why not use `--resume` sessions? **A:** Our `messages` table is the single source of truth (D23); sessions would add a second one, on disk, that misses code-placed orders.
- **Q:** Why a thread for the process? **A:** The Windows Selector loop can't run asyncio subprocesses; a thread reading a pipe works on every loop.
