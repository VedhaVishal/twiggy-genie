"""One error type for REST and MCP. Owner: core. Codes come from contracts/mcp_tools.md."""

from typing import Any

import psycopg

HTTP_STATUS: dict[str, int] = {
    "UNAUTHORIZED": 401,
    "NOT_FOUND": 404,
    "DISH_NOT_FOUND": 404,
    "ORDER_NOT_FOUND": 404,
    "CONFIRMATION_NOT_FOUND": 404,
    "NOT_IN_CART": 404,
    "GROUP_NOT_FOUND": 404,  # D44-D45: unknown code, or not a member (P5)
    "GROUP_EXPIRED": 410,
    "NOT_GROUP_OWNER": 403,  # a member already knows the group exists
    "VALIDATION": 422,
    "RATE_LIMITED": 429,
    "INTERNAL": 500,  # mcp_tools.md: an unexpected server fault, never a business refusal
}


def bad_text(exc: Exception) -> "TwiggyError | None":
    """Postgres can't store a null character. That is the caller's input, not a server fault."""
    if isinstance(exc, psycopg.DataError) and "NUL" in str(exc):
        return TwiggyError("VALIDATION", "Text can't contain a null character.")
    return None


class TwiggyError(Exception):
    """A refusal with a stable code. REST turns it into JSON + status; MCP into isError."""

    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details or {}

    @property
    def http_status(self) -> int:
        return HTTP_STATUS.get(self.code, 409)  # business-rule refusals default to 409

    def to_dict(self) -> dict[str, Any]:
        return {"error": {"code": self.code, "message": self.message, "details": self.details}}
