# Checking the MCP server with MCP Inspector

A manual end-to-end check of `/mcp` with the official [MCP Inspector](https://github.com/modelcontextprotocol/inspector), the same kind of spec-following client the graders use. It takes about 5 minutes.

Written against **Inspector 2.20.0** (npm, December 2026): the CLI flags and web UI labels below are taken from that release. **Status:** the first full run happens after `feat/core` merges, because it needs the real services and a seeded database.

## Before you start

- Node `^22.23.4`, `^24.22.1` or `>=26.12.1` (Inspector's requirement).
- `.env` with `DATABASE_URL` pointing at a database that has the schema applied and the dataset seeded (`scripts/apply_schema.py`, then `scripts/seed.py`).
- No secrets go in this file or in screenshots. The eval token below is a real credential for 24 hours.

## 1. Run the server

```powershell
uv run uvicorn app.main:app --port 8000
```

Check it's up: `curl http://localhost:8000/api/health` returns `{"ok": true, ...}`.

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
   - Leave the OAuth fields empty. We don't use OAuth (D4).
3. **Connect.** The server shows as `twiggy`, and the connection info includes our **instructions** (the order flow).
4. **Tools → list.** Expect exactly 9 tools:
   - `search_restaurants`, `get_menu`, `add_to_cart`, `update_cart_item`, `view_cart`, `preview_order`, `place_order`, `track_order`, `cancel_order`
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

Without the header, the same `tools/list` must fail with 401. That's the first check worth showing.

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

## What to record for the README

- The Inspector version and the date of the run.
- Screenshots of steps 3 and 7.
- Any step that didn't match this table, with the actual output.
