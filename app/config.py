"""Settings read from environment variables. Owner: core."""

import os
from dataclasses import dataclass

from dotenv import load_dotenv

# Local runs read .env; on Vercel the file is absent and real env vars are used.
load_dotenv()


# The dataset's 6 cities, canonical spelling (http_api.md: matched case-insensitively).
CITIES = ("Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune")


@dataclass(frozen=True)
class Settings:
    database_url: str = os.environ.get("DATABASE_URL", "")
    jwt_secret: str = os.environ.get("JWT_SECRET", "dev-only-secret-change-me")
    login_token_hours: int = int(os.environ.get("LOGIN_TOKEN_HOURS", "12"))
    eval_token_hours: int = int(os.environ.get("EVAL_TOKEN_HOURS", "24"))  # D4
    sim_speed: float = float(os.environ.get("SIM_SPEED", "6"))  # D36
    confirmation_ttl_minutes: int = 10  # D6
    high_value_threshold: int = 2000  # D9
    delivery_radius_km: float = 8.0  # D16
    rider_kmph: float = 20.0  # D16
    pickup_buffer_minutes: int = 5  # D16
    genie_model: str = os.environ.get("GENIE_MODEL", "claude-sonnet-5-5")  # D22
    judge_model: str = os.environ.get("JUDGE_MODEL", "claude-haiku-5-5")  # D28
    mcp_url: str = os.environ.get("MCP_URL", "http://localhost:8000/mcp")  # D21
    # /api/eval/token limit per client IP (http_api.md); 0 turns it off (tests mint many tokens)
    rate_limit_per_min: int = int(os.environ.get("RATE_LIMIT_PER_MIN", "60"))
    on_vercel: bool = bool(os.environ.get("VERCEL"))  # set by the Vercel runtime
    daily_spend_cap_usd: float = float(os.environ.get("DAILY_SPEND_CAP_USD", "5"))


settings = Settings()
