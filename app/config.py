"""Settings read from environment variables. Owner: core."""

import logging
import os
from collections.abc import Mapping
from dataclasses import dataclass

from dotenv import load_dotenv

# Local runs read .env; on Vercel the file is absent and real env vars are used.
load_dotenv()


# The dataset's 6 cities, canonical spelling (http_api.md: matched case-insensitively).
CITIES = ("Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune")


def _oauth_on(env: Mapping[str, str]) -> bool:
    """On only with the switch and a usable address: a typo must not stop the whole server."""
    if env.get("OAUTH_ENABLED", "") != "1":
        return False
    url = env.get("PUBLIC_URL", "")
    if url.startswith(("https://", "http://localhost", "http://127.0.0.1")):
        return True
    logging.getLogger(__name__).error("OAuth stays off: PUBLIC_URL must be an https address")
    return False


@dataclass(frozen=True)
class Settings:
    database_url: str = os.environ.get("DATABASE_URL", "")
    jwt_secret: str = os.environ.get("JWT_SECRET", "dev-only-secret-change-me")
    login_token_hours: int = int(os.environ.get("LOGIN_TOKEN_HOURS", "12"))
    eval_token_hours: int = int(os.environ.get("EVAL_TOKEN_HOURS", "24"))  # D4
    public_url: str = os.environ.get("PUBLIC_URL", "")  # required for OAuth
    google_client_id: str = os.environ.get("GOOGLE_CLIENT_ID", "")  # D90; public, not a secret
    oauth_enabled: bool = _oauth_on(os.environ)  # D85
    sim_speed: float = float(os.environ.get("SIM_SPEED", "6"))  # D36
    confirmation_ttl_minutes: int = 10  # D6
    high_value_threshold: int = 2000  # D9
    # D16 (amended 2026-12-22): 12.5 km reaches every restaurant from its city's City Centre
    delivery_radius_km: float = float(os.environ.get("DELIVERY_RADIUS_KM", "12.5"))
    rider_kmph: float = 20.0  # D16
    pickup_buffer_minutes: int = 5  # D16
    genie_model: str = os.environ.get("GENIE_MODEL", "claude-haiku-5-5")  # D22
    judge_model: str = os.environ.get("JUDGE_MODEL", "claude-haiku-5-5")  # D28
    mcp_url: str = os.environ.get("MCP_URL", "http://localhost:8000/mcp")  # D21
    # /api/eval/token limit per client IP (http_api.md); 0 turns it off (tests mint many tokens)
    rate_limit_per_min: int = int(os.environ.get("RATE_LIMIT_PER_MIN", "60"))
    login_per_min: int = int(os.environ.get("LOGIN_PER_MIN", "10"))
    signup_per_min: int = int(os.environ.get("SIGNUP_PER_MIN", "10"))
    mcp_per_min: int = int(os.environ.get("MCP_PER_MIN", "120"))  # tool calls per user
    on_vercel: bool = bool(os.environ.get("VERCEL"))  # set by the Vercel runtime
    # Genie limits (D37, D38) live in app/genie/settings.py (GENIE_* env vars).


settings = Settings()
