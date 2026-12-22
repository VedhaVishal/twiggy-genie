# app/config.py
Owner: core · Status: built · Decisions: D4, D6, D9, D16, D21, D22, D28, D36

## What it does
Reads every setting from environment variables once, at import, into a frozen `Settings` object. Locally it first loads `.env`; on Vercel the variables come from the project settings.

## Where it sits
Called by: almost every module (`from app.config import settings`) · Calls: `python-dotenv` · Data it touches: environment only

## Key lines
- `load_dotenv()` before the class body: the dataclass defaults read `os.environ` at import time, so `.env` must be loaded before the class is defined, or a local run sees an empty `DATABASE_URL`. `load_dotenv` never overrides variables that are already set, so it does nothing on Vercel.
- `@dataclass(frozen=True)`: settings can't be changed at runtime by accident; tests monkeypatch the module attribute instead.

## If you changed it
Move `load_dotenv()` below the class and local runs lose the DB URL (health returns 503).

## Examiner questions
- **Q:** Why not pydantic-settings? **A:** One more dependency for a dozen variables; a frozen dataclass plus `os.environ` is enough and easy to read.
