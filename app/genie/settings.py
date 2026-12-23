"""Genie's own settings, all from env vars (D37, D38). Owner: genie.

Kept out of app/config.py, which core owns. Same pattern: read once at import.
"""

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class GenieSettings:
    model_timeout_s: float = float(os.environ.get("GENIE_MODEL_TIMEOUT_S", "15"))  # per read
    model_max_retries: int = int(os.environ.get("GENIE_MODEL_MAX_RETRIES", "0"))
    primary_retries: int = int(os.environ.get("GENIE_PRIMARY_RETRIES", "3"))  # D61
    fallback_model: str = os.environ.get("GENIE_FALLBACK_MODEL", "claude-sonnet-5-5")  # D61
    retry_backoff_s: float = float(os.environ.get("GENIE_RETRY_BACKOFF_S", "0.5"))
    turn_deadline_s: float = float(os.environ.get("GENIE_TURN_DEADLINE_S", "45"))  # D60
    history_turns: int = int(os.environ.get("GENIE_HISTORY_TURNS", "10"))  # D65
    max_tool_calls_per_turn: int = int(os.environ.get("GENIE_MAX_TOOL_CALLS", "8"))  # D38
    chats_per_hour: int = int(os.environ.get("GENIE_CHATS_PER_HOUR", "20"))  # D38 (step 4)
    daily_cap_usd: float = float(os.environ.get("GENIE_DAILY_CAP_USD", "10"))  # D38 (public link)
    eval_daily_cap_usd: float = float(os.environ.get("GENIE_EVAL_DAILY_CAP_USD", "2"))  # D38
    effort: str = os.environ.get("GENIE_EFFORT", "medium")  # D22, set explicitly
    max_tokens: int = int(os.environ.get("GENIE_MAX_TOKENS", "4096"))
    claude_bin: str = os.environ.get("GENIE_CLAUDE_BIN", "claude")  # D41 (cli backend)
    cli_model: str = os.environ.get("GENIE_CLI_MODEL", "sonnet")  # D41: a CLI alias


genie_settings = GenieSettings()


def resolve_backend(env_backend: str | None, api_key: str | None) -> str:
    """`api` (Messages API) or `cli` (the author's local Claude Code, D41).

    GENIE_BACKEND wins; otherwise `api` only if an API key exists, else `cli`.
    """
    if env_backend:
        b = env_backend.strip().lower()
        if b not in ("api", "cli"):
            raise ValueError(f"GENIE_BACKEND must be 'api' or 'cli', got {env_backend!r}")
        return b
    return "api" if api_key else "cli"


# $ per million tokens, Claude API list prices (claude-api skill, cached 2026-10-06).
# Cache write = 1.25x input, cache read = 0.1x input. Unknown models fall back to Sonnet 5.5.
PRICES = {
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-opus-5-5": (4.00, 20.00),
}
