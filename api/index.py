"""Vercel entrypoint (D5): re-exports the FastAPI app so one function serves /api/* and /mcp."""

from app.main import app

__all__ = ["app"]
