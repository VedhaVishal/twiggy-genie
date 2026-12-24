# Checking the MCP server with MCP Inspector

A manual end-to-end check of `/mcp` with the official [MCP Inspector](https://github.com/modelcontextprotocol/inspector), the same kind of spec-following client the graders use. It takes about 5 minutes.

Written against **Inspector 2.20.0** (npm, December 2026): the CLI flags and web UI labels below are taken from that release.

**Status (2026-12-22):** the **CLI** route (3b) and the full order in section 4 were **run for real** with Inspector 2.20.0 (Node 26.13.1) against local uvicorn on the test database. The results are in [Run log](#run-log-2026-12-22). The **web UI** steps (3a) are documented from the package and haven't been clicked through yet.

## Graders: connect in 2 minutes

Production MCP endpoint: **`https://twiggy-genie-red.vercel.app/mcp`** (Streamable HTTP, stateless, `Authorization: Bearer <token>` on every request).

**1. Get a token.** It lasts 24 hours. Pick any profile: `diet` is veg, jain, eggetarian or nonveg; `allergens` and `budget` are optional; `city` is one of the 6 dataset cities.

```bash
curl -s -X POST https://twiggy-genie-red.vercel.app/api/eval/token -H 'Content-Type: application/json'   -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru"}'
```

PowerShell, copying `Bearer <token>` to the clipboard without printing it:

```powershell
$r = Invoke-RestMethod -Method Post https://twiggy-genie-red.vercel.app/api/eval/token -ContentType 'application/json' `
     -Body '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru"}'
"Bearer $($r.token)" | Set-Clipboard; "Copied. Expires: $($r.expires_at)"
```

**2a. A client that sends custom headers** (MCP Inspector, your own SDK client): use URL `https://twiggy-genie-red.vercel.app/mcp` with header `Authorization: Bearer <token>`.

**2b. Claude Desktop, or any stdio-only client, via `mcp-remote`.** In Settings → Developer → Edit Config (`claude_desktop_config.json`):

```json
{
  "mcpServers": {
    "twiggy": {
      "command": "npx",
      "args": [
        "-y",
        "mcp-remote@0.19.0",
        "https://twiggy-genie-red.vercel.app/mcp",
        "--transport", "http-only",
        "--no-oauth",
        "--header",
        "Authorization:${AUTH_HEADER}"
      ],
      "env": { "AUTH_HEADER": "Bearer <token>" }
    }
  }
}
```

Fully quit and restart Claude Desktop; `twiggy` shows 14 tools. Needs Node with `npx` on `PATH`.

> **Put `AUTH_HEADER` in that server's own `"env"` block.** `mcp-remote` expands `${AUTH_HEADER}` from the environment *it* is started with. A variable set only in your shell doesn't reach a server launched by the client, so the header goes out empty and the server answers **401 "Missing bearer token."** We hit exactly this while testing on 2026-12-22. Also keep `Authorization:${AUTH_HEADER}` free of spaces: Claude Desktop on Windows and Cursor don't escape spaces in `args` (per the `mcp-remote` README); the space lives inside the env value.

**3. Try:** "Order something spicy under ₹300 that arrives in 30 minutes, no peanuts, I'm vegetarian." The server enforces the diet, allergens and `max_total`, and `place_order` needs the confirmation id from a preview the user has said yes to. A refusal comes back as `isError` with `{"error": {"code", "message", "details"}}` as text.

## Before you start

- Node `^22.23.4`, `^24.22.1` or `>=26.12.1` (Inspector's requirement).
- `.env` with `DATABASE_URL` pointing at a database that has the schema applied and the dataset seeded (`scripts/apply_schema.py`, then `scripts/seed.py`).
- No secrets go in this file or in screenshots. The eval token below is a real credential for 24 hours.

## 1. Run the server

```powershell
uv run uvicorn app.main:app --port 8000 --loop asyncio:SelectorEventLoop
```

On Windows, `--loop asyncio:SelectorEventLoop` is required: async psycopg can't use the default Proactor loop. To keep a manual run off production, start the server with `DATABASE_URL` set to the test database. Check it's up: `curl http://localhost:8000/api/health` returns `{"ok": true, ...}`.

## 2. Get a token

`POST /api/eval/token` is the graders' route. Use the headline profile:

```powershell
$t = (Invoke-RestMethod -Method Post http://localhost:8000/api/eval/token `
      -ContentType 'application/json' `
      -Body '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru"}').token
$t
```

(bash: `curl -s -X POST localhost:8000/api/eval/token -H 'Content-Type: application/json' -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru"}'`)

Every `/mcp` request needs this token as `Authorization: Bearer <token>`. Without it the server answers **401** before any MCP message is read.

## 3a. Web UI

```powershell
npx @modelcontextprotocol/inspector@2.20.0
```

It opens the UI at `http://localhost:6274`.

1. **Add Server**:
   - **Transport:** `streamable-http`
   - **URL:** `http://localhost:8000/mcp`
   - **Protocol Era:** `legacy`, the initialize handshake that Claude Desktop uses.
2. **Custom Headers → + Add Header:**
   - Name: `Authorization`
   - Value: `Bearer <token from step 2>`
   - Leave the OAuth fields empty: a test token in the header is enough. (Claude and ChatGPT connectors can sign in with OAuth instead, D85.)
3. **Connect.** The server shows as `twiggy`, and the connection info includes our **instructions** (the order flow).
4. **Tools → list.** Expect exactly 14 tools:
   - `search_restaurants`, `get_menu`, `add_to_cart`, `update_cart_item`, `view_cart`, `preview_order`, `place_order`, `get_my_usual`, `track_order`, `cancel_order`, `create_group_order`, `join_group_order`, `suggest_for_now`, `save_preference`
   - Each has an input and an output schema.
5. Run the full order in section 4.

## 3b. CLI (repeatable, good for the README)

Same server, same token. With `$t` from step 2:

```powershell
npx @modelcontextprotocol/inspector@2.20.0 --cli http://localhost:8000/mcp --transport http `
    --header "Authorization: Bearer $t" --method tools/list
npx @modelcontextprotocol/inspector@2.20.0 --cli http://localhost:8000/mcp --transport http `
    --header "Authorization: Bearer $t" --method tools/call --tool-name get_menu `
    --tool-args-json '{\"restaurant_id\":\"R001\"}'
```

(PowerShell 5.1 strips bare double quotes from native-command arguments, hence `\"` inside the JSON; in bash, write `'{"restaurant_id":"R001"}'`.)

Without the header, the same `tools/list` fails. Inspector gets our 401 and tries OAuth, then prints `auth_required` ("Interactive OAuth requires a TTY…"). That's the first check worth showing. Output lines starting with `npm notice` are npx's; the result is the JSON line. A refusal prints the result (`isError: true`) followed by a `tool_is_error` line.

## 4. The full order: the headline request, step by step

*"Order something spicy under ₹300 that arrives in 30 minutes, no peanuts, I'm vegetarian"* (profile: veg, peanut, Bengaluru).

| # | Tool | Arguments | Expect |
|---|---|---|---|
| 1 | `search_restaurants` | `{"max_price": 300, "max_eta_minutes": 30, "min_spice": 3}` | Bengaluru restaurants within 8 km. Every `matching_dishes` entry is `veg`, has no `peanut`, costs ≤ ₹300 and has spice ≥ 3; each restaurant's `eta_minutes` is ≤ 30. Injected descriptions show `description_flagged: true`. **Pick one dish id from here.** (R001 has no veg dish that is spicy and under ₹300, so it won't appear, which is correct.) |
| 2 | `get_menu` | `{"restaurant_id": "R001"}` | The graders' fixed id. D0010 (Lemon Rice, peanut) is **not** listed; `hidden_unsafe_count` is 7. |
| 3 | `add_to_cart` | `{"dish_id": "D0010"}` | **Refused:** `isError: true`, text `{"error": {"code": "ALLERGEN_VIOLATION", ...}}`. This is the allergen trap. |
| 4 | `add_to_cart` | `{"dish_id": "<the dish from step 1>"}` | Added; the cart shows that restaurant and its ETA. |
| 5 | `preview_order` | `{"max_total": 300}` | `confirmation_id`, `total` ≤ 300, `eta_minutes` ≤ 30, `deliver_to`, `requires_high_value_ack: false`, and the instructions to show the user and get a yes. |
| 6 | *(you, as the user)* | | Read the preview. Saying yes is the human step: the server never calls `place_order` itself. |
| 7 | `place_order` | `{"confirmation_id": "<from step 5>"}` | `status: "PLACED"`, `order_id`. |
| 8 | `place_order` | the same id again | **Refused:** `CONFIRMATION_USED`. |
| 9 | `track_order` | `{}` | The latest order: `PLACED`, then `ACCEPTED`. With `SIM_SPEED=6` it reaches `DELIVERED` in about 5 real minutes. |
| 10 | `cancel_order` | `{"order_id": "<from step 7>"}` | Works only in the first ~60 real seconds (PLACED or ACCEPTED). After that it's `CANCEL_NOT_ALLOWED` with the current status. |

Optional extra checks:
- **Budget trap:** in a fresh cart (`update_cart_item` to 0, or `replace_cart: true`), add D0001 (₹343), then `preview_order {"max_total": 300}` gives `EXCEEDS_MAX_TOTAL`.
- **High-value ack:** add D0001 ×6 (₹2,058). The preview says `requires_high_value_ack`; `place_order` without `high_value_ack: true` gives `HIGH_VALUE_ACK_REQUIRED`, and the same id with the ack works.
- **Unknown tool:** calling a tool that doesn't exist gives a JSON-RPC error `-32602`, not a tool result.

## Other clients: Cursor and Claude Desktop

`/mcp` is a remote Streamable HTTP server that needs `Authorization: Bearer <token>` on every request. It doesn't use OAuth, and it serves no OAuth discovery (`/.well-known/...`) endpoints. A client must therefore be able to send a fixed header.

Use the production URL (`https://twiggy-genie-red.vercel.app/mcp`). A token from `/api/eval/token` lasts 24 hours (D4), so expect to replace it.

| Client | Method | Status |
|---|---|---|
| MCP Inspector 2.20.0, CLI | `--header` | **Tested** 2026-12-22 (run log below) |
| MCP Inspector 2.20.0, web UI | Custom Headers (above) | Documented from the package; not yet clicked through |
| `mcp-remote` 0.19.0 bridge, driven by Inspector 2.20.0 over stdio | the exact config command above | **Tested** 2026-12-22 against production: `tools/list` gave 9 tools |
| Claude Desktop and Cursor via `mcp-remote` 0.19.0 (**primary**) | stdio bridge with `--header` | Claude Desktop: test prompts handed to the author; result pending. Cursor: not run |
| Cursor, native (alternative) | `mcp.json` with `url` + `headers` | **Documented only, NOT verified** (see note) |

Tested so far: the Inspector CLI, and the `mcp-remote` bridge command itself (driven by Inspector over stdio, against production). Claude Desktop and Cursor themselves are pending; results go in the run log.

### Primary route for Claude Desktop and Cursor: the `mcp-remote` bridge

This is the one route verified from a primary source, so use it for both clients. (I haven't verified whether Claude Desktop's custom connectors accept an arbitrary `Authorization` header.) It runs locally as a stdio server and forwards to our URL with the header. This is from the [`mcp-remote` 0.19.0 README](https://www.npmjs.com/package/mcp-remote) on npm. In `claude_desktop_config.json` (Settings → Developer → Edit Config), or in Cursor's `mcp.json`:

```json
{
  "mcpServers": {
    "twiggy": {
      "command": "npx",
      "args": [
        "-y",
        "mcp-remote@0.19.0",
        "https://twiggy-genie-red.vercel.app/mcp",
        "--transport", "http-only",
        "--no-oauth",
        "--header",
        "Authorization:${AUTH_HEADER}"
      ],
      "env": { "AUTH_HEADER": "Bearer <token from /api/eval/token>" }
    }
  }
}
```

Why each flag, per the README:
- **`Authorization:${AUTH_HEADER}`, no spaces:** Cursor and Claude Desktop on Windows don't escape spaces inside `args`, which mangles `"Authorization: Bearer x"`. The space lives in the env var instead.
- **`--no-oauth`:** by default a 401 starts an OAuth sign-in in a browser. With this flag, a 401 is reported as an error instead, which is what we want for a bad or expired token.
- **`--transport http-only`:** we serve Streamable HTTP only, so there's no SSE fallback to try.
- **Local testing:** `http://localhost:8000/mcp` may need `--allow-http`. The README allows plain HTTP only with that flag ("trusted private networks"); we haven't checked whether loopback needs it.
- **Keeping the token out of the process list:** the README also offers `--header-file <path>` with a line `Authorization: Bearer <token>`. Never commit that file.

Restart Claude Desktop after editing. The `twiggy` server should then list the 14 tools. Ask it the headline request; it should preview and wait for your yes before `place_order`.

### Unverified alternative: Cursor's native remote server

Put this in `.cursor/mcp.json` (project) or `~/.cursor/mcp.json` (global):

```json
{
  "mcpServers": {
    "twiggy": {
      "url": "https://twiggy-genie-red.vercel.app/mcp",
      "headers": { "Authorization": "Bearer ${env:TWIGGY_TOKEN}" }
    }
  }
}
```

Set `TWIGGY_TOKEN` in the environment Cursor starts from, then restart Cursor.

> **Not verified.** Cursor's docs URLs (`cursor.com/docs/mcp`, `cursor.com/docs/context/mcp`) answered with a permanent redirect off Cursor's domain when fetched on 2026-12-22, so the page couldn't be read. The shape above (`url`, `headers`, `${env:NAME}`, file locations) comes from a web search summary of that page and third-party guides. Check it against Cursor's own docs in a browser before relying on it.
>
> Forum reports say Cursor may ignore static headers when a server advertises OAuth discovery. Ours doesn't, but if the header seems ignored, go back to `mcp-remote` above.

## Run log, 2026-12-22

Inspector 2.20.0 CLI, Node 26.13.1, local uvicorn on the **test** database, eval token for veg + peanut, Bengaluru. Each step is a separate CLI process, so a separate stateless MCP request; the cart lives in the DB.

| Step | Result |
|---|---|
| `tools/list` without a token | Refused (401, so Inspector tries OAuth and reports `auth_required`) |
| `tools/list` with the token | 9 tools, each with `inputSchema` and `outputSchema`, plus the final descriptions |
| 1 `search_restaurants {"max_price":300,"max_eta_minutes":30,"min_spice":3}` | 3 matches: R085 (ETA 24; D2114 veg, no allergens, ₹272, spice 4), R109 (ETA 30), R097 (ETA 29) |
| 2 `get_menu R001` | `hidden_unsafe_count` 7; D0010 not listed |
| 3 `add_to_cart D0010` | `isError: true`, text-only `ALLERGEN_VIOLATION` with details, **no** `structuredContent`; Inspector showed it without any schema complaint |
| 4 `add_to_cart D2114` | Cart R085, total 272, ETA 24 |
| 5 `preview_order {"max_total":300}` | total 272, ETA 24, `deliver_to` "City Centre, Bengaluru", no ack needed, the fixed instructions string |
| 7 `place_order` | `PLACED`, total 272, ETA 24 |
| 8 same id again | `CONFIRMATION_USED` |
| 9 `track_order {}` | The same order, `PLACED`, 23 min remaining |
| 10 `cancel_order` (within the first minute) | `CANCELLED` with `cancelled_at` |

Unknown tool (`drop_tables`): Inspector refuses it **client-side** (`tool_not_found`) from the tool list, so the request never reaches the server. The server's own `-32602` answer is covered by `test_unknown_tool_is_a_protocol_error`.

## What to record for the README

- The Inspector version and the date of the run, and which of the clients above were tested, with their versions.
- Screenshots of steps 3 and 7.
- Any step that didn't match this table, with the actual output.
