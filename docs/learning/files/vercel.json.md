# vercel.json
Owner: core · Status: deployed and verified on the first Preview (2026-12-22) · Decisions: D2, D5

## What it does
Tells Vercel to send `/api/*`, `/mcp` and `/mcp/*` to the single Python function in `api/index.py`. Later (step 9) everything else will be served from the React build in `web/dist`.

## Where it sits
Read by: Vercel at build and routing time · Points at: `api/index.py` · Dependencies come from `requirements.txt`, exported from `uv.lock` with `uv export --no-dev --no-hashes` (D5)

## Key lines
- `{ "source": "/api/(.*)", "destination": "/api/index" }`: a rewrite, not a redirect. The client keeps its URL and FastAPI still sees the original path, so its own router decides. `rewrites` is what Vercel's docs recommend over the older `routes`.
- Separate `/mcp` and `/mcp/(.*)` rules: MCP clients POST to exactly `/mcp`, which `/mcp/(.*)` would not match.

- `"regions": ["sin1"]`: run the function in Singapore, next to the Neon database (AWS ap-southeast-1; Neon has no Indian region). One request makes several sequential DB queries (auth, cart, guardrail lookups, insert), so the function→DB hop is paid several times per request and the user→function hop only once. Rejected: Vercel's default `iad1` (US East), which would add roughly 200+ ms per query from Singapore, several times over per request. Rejected too: `bom1` (Mumbai), which is closer to users but one Mumbai→Singapore round trip away from every query.

## Known risk: FastAPI auto-detection
Vercel's docs (checked 2026-12-22) say that when it detects a Python framework it looks for an entrypoint named `app.py`, `index.py`, `server.py`, `main.py`, `wsgi.py` or `asgi.py`, at the root or inside `src/` or `app/`. **Our `app/main.py` matches.** In that mode "the application handles all requests" and "files in `api/` don't become separate functions", so our `api/index.py` and these rewrites could be ignored or clash. The first Preview deploy will show which. Fix if it clashes: `[tool.vercel] entrypoint = "api.index:app"` in `pyproject.toml` (a main-branch change).

## If you changed it
Drop the `/mcp` rule and the graders' MCP client gets a 404. Checked by curling the Preview URL after each deploy.

## Examiner questions
- **Q:** Why one function for everything? **A:** One cold start, one code path for REST and MCP, so guardrails can't diverge; the MCP server is stateless (D2), so serverless suits it.
- **Q:** Why ship a `requirements.txt` when you use uv? **A:** D5: exported from the lock so Vercel installs the same pinned versions we test with. The docs don't say which wins if both `pyproject.toml` and `requirements.txt` exist, so it is regenerated whenever `uv.lock` changes.

## What the first deploy showed (2026-12-22)
The risk above was real. Vercel's FastAPI preset detected the app and sent **every** request to it with the original path. The rewrites (`/api/(.*)` → `/api/index`) then replaced that path, so FastAPI saw `/api/index` and returned its own `{"detail":"Not Found"}` for every `/api/*` and `/mcp` call, while `/docs` (which no rewrite matched) worked. The FastAPI-shaped 404 body was the clue: the request reached our app, but with the wrong path. Fix: no `rewrites`; the file now only pins `regions: ["sin1"]`. `api/index.py` stays as a harmless re-export.

- **Q:** Why does vercel.json have no routes at all? **A:** With the FastAPI preset the whole app is one function that receives every path unchanged; FastAPI's router decides. Rewrites to a function path broke that by replacing the path the app saw.

## Static web app (step 9)
The web app is not configured here. FastAPI's `app.frontend()` serves `web/dist` (see `app/main.py`), and Vercel's FastAPI docs say the preset promotes that directory to the CDN at build time, with "every API route takes priority over frontend files". Not yet verified on a deploy, because `web/dist` doesn't exist until T3's build lands; decided 2026-12-22: `web/dist` is **committed to git** (T3 runs `npm run build` before each commit that touches `web/`), because building Node inside the Python preset is undocumented. Trade-off: build artifacts in git; revisit with a build hook after the deadline.
