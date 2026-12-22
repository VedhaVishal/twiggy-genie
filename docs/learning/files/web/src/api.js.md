# web/src/api.js
Owner: genie · Status: built; the parser is tested, the fetch calls run against the live API later · Decisions: D25, D26

## What it does
Small helpers for calling our API: JSON requests with the bearer token, and a streaming reader for SSE over `fetch`.

## Where it sits
Called by: `App.jsx`, `Auth.jsx`, `Chat.jsx`, `OrderCard.jsx`. Calls: `/api/*` with relative URLs (one domain, no CORS, D26).

## Key lines
- `streamSSE`: reads `fetch` response bytes and splits on blank lines. It uses `fetch` and not `EventSource` because `EventSource` can't send an `Authorization` header.
- `parseFrames`: keeps an unfinished tail between chunks, so a frame split across two network chunks still parses.
- `toError`: turns the contract's `{error: {code, message}}` body into an `ApiError`, so the UI shows the server's plain sentence and `Chat.jsx` can sign out on 401.
- `store`: `localStorage` wrapped in try/catch, because it can throw in private windows.

## If you changed it
`chatState.test.js` (the parser case).

## Examiner questions
- **Q:** Where is the token kept? **A:** In `localStorage`, which is simple but readable by any script on the page. Acceptable here because the app serves no third-party scripts; the token lasts hours (D4).
