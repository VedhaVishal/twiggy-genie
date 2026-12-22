# web/src/Group.jsx (with group.js, Discover.jsx, discover.js, fixtures.js)
Owner: genie · Status: built; the REST flow was run live with two users on the test DB; the screen itself was checked only with fixtures (`?demo=1`) · Decisions: D43-D45, D40, D34

## What it does
`/g/<code>`: a shared group order. A guest signs in (eval token), joins (idempotent), sees the menu of the group's restaurant (the server already hides dishes unsafe for **that member**), adds or changes **their own** quantities with +/−, and watches the others live over SSE. The organiser can remove another member's line, close the group, and is the only one who sees Preview → Confirm (with the same ₹2,000 / over-budget amount tick-box as solo orders, D40).

## Key lines
- Deterministic, no model: every action is a plain REST call with `group_code` (`POST /api/cart/items`, `PATCH /api/cart/items/{dish}`, `POST /api/orders/preview`, `POST /api/orders`). It works without Genie or an API key.
- The page never decides what is allowed. Refusals come from the server and are shown with their message; a diet or allergen refusal says whose profile it was (`details.profile` = yours / organiser's, D45). A stale preview ends in `CART_CHANGED` if someone added a dish after it.
- `canPreview` only hides the button for non-owners; the server's `NOT_GROUP_OWNER` is the real rule (shown in the live run: a guest's preview got 403).
- SSE: the stream closes after ~25 s by design, so the page reopens it until `group_closed`. It uses `fetch` with a bearer header, never a token in the URL.
- Chips and "Order my usual" (`Discover.jsx`) only fill the text box, and hide themselves if their endpoint fails.

## Live check (test DB, two users)
Owner creates a group; a guest with a peanut allergy joins; the guest adds 2 then 1 Gulab Jamun, the owner adds a Fruit Custard; the guest's preview is refused (403 NOT_GROUP_OWNER); the owner's preview is ₹311; placing it turns the group PLACED; a stranger gets GROUP_NOT_FOUND; the order was cancelled afterwards.

## Not done
Not yet exercised in a real browser against live groups (only the fixtures view); a two-browser run is still to do.

## Examiner questions
- **Q:** Can a member order for the group? **A:** No; only the owner previews, and the server enforces it (403 `NOT_GROUP_OWNER`).
- **Q:** What if someone adds a dish after the owner's preview? **A:** The confirmation covers a hash of the group cart, so the order fails with `CART_CHANGED` and the owner previews again.
