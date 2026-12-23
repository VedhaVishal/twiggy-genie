# Twiggy Genie

Order food from any AI assistant, over MCP. Built for India AI Open 2026, Round 2 (Build).

Three pieces:

- **Twiggy Commerce API**: restaurants, menus, carts, orders and an order-status simulator, seeded from the provided dataset.
- **Twiggy MCP server**: remote Streamable HTTP at `/mcp`, with a bearer token per user.
- **Genie**: Twiggy's own web agent, which uses the same MCP tools.
  It takes voice too (Chrome or Edge): English or Hinglish, auto-send and a hands-free mode, with a tap still needed to confirm an order.

## Get a test token

```
curl -X POST https://twiggy-genie-red.vercel.app/api/eval/token \
  -H "content-type: application/json" \
  -d '{"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru"}'
```

Send the returned `token` as `Authorization: Bearer <token>` to `/mcp` or the REST API.

**Opening hours.** For normal accounts a restaurant takes orders only when `is_open` is true and the time in India is inside its `open_hours`. Test-token accounts follow `is_open` alone, the dataset's rule, so test runs give the same result at any hour.

> Work in progress. Design decisions and the reasons behind them are in [docs/decisions.md](docs/decisions.md).
