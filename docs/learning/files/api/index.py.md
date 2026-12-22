# api/index.py
Owner: core · Status: built · Decisions: D2, D5

## What it does
The Vercel entrypoint. It imports the FastAPI app from `app.main` and re-exports it, so one serverless function serves REST and MCP.

## Where it sits
Called by: Vercel's Python runtime (via the rewrites in `vercel.json`) · Calls: `app.main` · Data it touches: none

## Key lines
- `from app.main import app`: the app is built in one place; this file only gives Vercel a path in `api/`. One function (not one per route) means one cold start and one shared code path for both front doors (D2: stateless, so no per-instance state is lost between invocations).

## If you changed it
If the import breaks, every URL on the deployment returns 500. The first Preview deploy's `curl /api/health` catches it.

## Examiner questions
- **Q:** Why not put the app in `api/index.py` directly? **A:** Tests and uvicorn import `app.main`; keeping Vercel-specific code to one line avoids two definitions of the app.
