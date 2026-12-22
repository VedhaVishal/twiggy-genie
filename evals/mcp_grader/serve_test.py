"""Run the app on :8765 against TEST_DATABASE_URL, never production. For the grader simulator."""

import os
import sys
from pathlib import Path

from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[2]
env = dotenv_values(ROOT / ".env")
if not env.get("TEST_DATABASE_URL") or env["TEST_DATABASE_URL"] == env.get("DATABASE_URL"):
    sys.exit("refusing: TEST_DATABASE_URL unset or equal to DATABASE_URL")
for key in ("JWT_SECRET", "SIM_SPEED", "DATASET_DIR"):
    if env.get(key):
        os.environ[key] = env[key]
os.environ["DATABASE_URL"] = env["TEST_DATABASE_URL"]
os.chdir(ROOT)
args = ["-m", "uvicorn", "app.main:app", "--port", "8765"]
if os.name == "nt":  # psycopg async can't use the Proactor loop
    args += ["--loop", "asyncio:SelectorEventLoop"]
os.execv(sys.executable, [sys.executable, *args])
