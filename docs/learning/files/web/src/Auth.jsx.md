# web/src/Auth.jsx
Owner: genie · Status: built · Decisions: D4, D12

## What it does
Login and sign-up. Sign-up collects diet, allergies (free text, mapped to the canonical list on the server, D12), a usual budget, city, a locality picked from the chosen city, and an address.

## Where it sits
Called by: `App.jsx`. Calls: `GET /api/localities?city=`, `POST /api/auth/login`, `POST /api/auth/signup`.

## Key lines
- The `useEffect` on `[mode, f.city]` loads the localities for the chosen city and selects the first, with a `live` flag so a slow answer for an old city can't overwrite a newer one.
- Allergies are split on commas and sent as typed; unknown words become "unverifiable" on the server and block every add (fail closed, D12).
- Errors show the server's sentence in a `role="alert"` region.

## If you changed it
Checked by hand in the browser.

## Examiner questions
- **Q:** Why free-text allergies? **A:** Users write "nuts", "milk" or "prawns"; the server maps synonyms to the 7 canonical allergens and treats unknown words as unsafe.
