"""Twiggy MCP server (M3): 9 tools, stateless Streamable HTTP at /mcp. Owner: mcp.

Each tool: authenticate the bearer token -> app.auth.verify_token, then call the matching
app.services function, then return structuredContent (models.*Output) or isError with
TwiggyError.to_dict(). Tool logic lives in services; this module is only the adapter.
"""
