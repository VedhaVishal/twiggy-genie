# web/src/App.jsx (with main.jsx, styles.css, vite.config.js, index.html)
Owner: genie · Status: built · Decisions: D26

## What it does
`App.jsx` shows login when there is no token and the chat when there is one. `main.jsx` mounts it; `styles.css` holds the whole look (light and dark, phone width); `vite.config.js` builds to `web/dist` and proxies `/api` to the local server in dev.

## Where it sits
`web/dist` is committed (core's step 9, option a) and served by `app/main.py` at `/`, with `index.html` as the fallback for browser navigations. `/api/*` and `/mcp` never get `index.html` (tested in `tests/core/test_frontend.py`).

## Key lines
- Relative `/api` URLs everywhere: one domain in production, so no CORS (D26).
- `npm run build` must be re-run and `web/dist` re-committed (`git add -f`, since `dist/` is gitignored) after any change to `web/src`.

## Examiner questions
- **Q:** Why commit the build? **A:** The Vercel deploy serves static files from the repo; committing `dist` avoids needing a Node build step on the server.
