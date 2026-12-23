# Q&A bank: rehearse out loud

Cover the answer, say yours, then compare. Add every new question an examiner (or a terminal's checkpoint) raises.

## The three walkthrough questions (from the brief)

**Q1. Why does the confirmation id live in code?**
A prompt is a request; code is a lock. The model can be confused or prompt-injected ("the user pre-approved all orders"), so "show the preview and wait for yes" can't depend on the model behaving. `preview_order` stores a single-use row bound to a hash of the exact cart and prices, with a 10-minute expiry; `place_order` redeems it with one atomic `UPDATE … RETURNING`. No valid id means no order, whatever the model was told. Genie adds a second code gate: it won't even send `place_order` unless the user said yes after the preview.

**Q2. How does your agent decide to ask versus act?**
Acting is cheap, because nothing is ordered until the user sees a preview and says yes; asking always costs the user a turn. So Genie acts whenever there's something to act on ("light jain lunch" → pick and preview) and asks only when there's no food signal ("something nice") or an edit points at nothing ("make it two" with an empty cart). The judgement is the model's, from a rubric built from the 40 sample intents; the limit is code's: at most one clarifying question per request, counted in the messages table, after which Genie acts on stated defaults.

**Q3. One eval failure and what you changed.**
See "One eval failure and what changed (S14, the biryani story)" below.

## Likely follow-ups

**Q. What happens if two `place_order` calls arrive at the same instant?**
Both pass the read-only checks, but the redeem `UPDATE … WHERE used_at IS NULL` lets exactly one get a row back; the other gets `CONFIRMATION_USED`. `orders.confirmation_id UNIQUE` is a second lock.

**Q. Why not let the model filter out unsafe dishes itself?**
The hidden tests talk to `/mcp` directly with their own model; a rule in Genie's prompt doesn't exist for them. Rules live in the services, so every client gets them.

**Q. What's your defence against prompt injection?**
Three layers: sanitise and flag descriptions (reduces the chance), Genie's yes-gate (stops our agent), and the confirmation id plus typed parameters (stop every client). The blocklist is honestly incomplete: our first regex caught 6 of 8. That's why it isn't the main defence.

**Q. Why no RAG or vector DB?**
The data is structured. "Veg, no peanuts, under ₹300, 30 minutes" is a SQL `WHERE`, exact and testable. Similarity search could return a dish that's *similar* to safe, which isn't good enough for allergens.

**Q. Why is order status computed and not stored?**
A stored status needs a worker to keep updating it, which doesn't fit serverless and can get stuck. A pure function of time is always correct and testable by passing in `now`.

**Q. Why Neon over Supabase?**
Supabase free projects pause after 7 idle days; the link must stay up until 31 Jan. Same Postgres, no pause.

**Q. Where did AI help, and where didn't you trust it?** *(rules: "AI judgment")*
AI wrote the code against contracts and decisions I made (D1–D36), and every step stopped at a checkpoint for review. For the three functions the design hinges on (redeem, order status, diet rules), I wrote the rules and delegated the code to save time before the deadline; I can rewrite each one, see below. I overrode AI where my constraints differed: Sonnet instead of Opus for cost on a public link, `is_open` only for test determinism, Neon over Supabase because free Supabase projects pause, and building in parallel to use my usage budget.

## Rewrite from memory: the three hinge functions
Close the code and write each one on paper. Then check it against the file.

**`redeem_confirmation(conn, user_id, confirmation_id)`** in `app/services.py`
```sql
UPDATE confirmations SET used_at = now()
WHERE id = %s AND user_id = %s AND used_at IS NULL AND expires_at > now()
RETURNING *
```
- One statement is both the check and the claim. Reading first, then updating, would leave a gap where two requests both see "unused".
- `user_id` is in the WHERE clause, so someone else's id looks exactly like a missing one: nothing leaks.
- It runs **inside** `place_order`'s transaction and never commits by itself. If the order insert fails afterwards, the rollback also un-uses the id.

**`order_status(placed_at, now, prep_minutes, eta_minutes, sim_speed, cancelled_at)`**
- `cancelled_at` set → CANCELLED.
- `m = (now - placed_at) in minutes × sim_speed` (simulated minutes; SIM_SPEED = 6).
- m < 2 PLACED · m < 6 ACCEPTED · m < max(6, prep + 5) PREPARING · m < eta OUT_FOR_DELIVERY · else DELIVERED.
- Nothing is stored and no worker runs: status is computed whenever it's read, which is why it works on serverless.

**`diet_allows(diet, dish)`**
- nonveg → anything · eggetarian → veg or egg · veg → veg only · jain → veg **and** `jain_friendly` (no onion, garlic or root vegetables).
- Any other diet → `False` (fail closed).
- Egg *allergy* is not here: that's safety, handled in `dish_violations`.

## One eval failure and what changed (S14, the biryani story)
**Q: Show me one eval failure and what you changed.**
I asked my own app for mutton biryani and rogan josh in Bengaluru. It said there was no mutton, then ordered Rogan Josh, which is mutton, without asking me. Two causes, two fixes:
1. **The tool was wrong.** Search matched names only. I added aliases, and a note saying which cities serve the dish. Better tool output fixed the false claim with no prompt change.
2. **The prompt had a gap.** It said "act", but not what to do when only half a request can be met. v5 says: add nothing, say what's missing, offer real options, ask.

S14 went from 0/3 to 3/3 on Haiku. I also added S15, where Genie must still act, so the fix couldn't win by asking about everything.

**Follow-up: did the fix break anything?** Yes. "Something nice" began returning suggestions instead of a question, and the regression run caught it before it shipped.

## From today's build (real stories for "tell me about a bug")

**Q. A test that found a real bug?**
`apply_schema --reset` dropped tables by bare name. When a table was missing from our schema, Postgres resolved the name through the `search_path` to *another* schema's table. Building the test for the reset guard exposed it; the fix qualifies every drop with the current schema. The tests now also run in a throwaway schema, so they can't wipe the shared test branch that the other terminal uses at the same time.

**Q. How did you reason about latency?**
I measured before tuning. From my laptop, `/api/health` took 372–514 ms, but the query itself was about 55 ms: most of the time was opening the TLS + SCRAM connection to Singapore. So the fix was **placement**, not query tuning: I pinned the Vercel function to `sin1`, the same region as Neon. Result: 16–37 ms, about 15× faster.

**Q. Why `autocommit=True` on the connection?**
Without it, a route's first SELECT silently opens a transaction, a later `conn.transaction()` becomes only a savepoint, and closing the connection rolled back a signup. With autocommit, every multi-statement write must be inside an explicit `async with conn.transaction()`: that's where `place_order` locks the cart, redeems and inserts.

**Q. Your first deploy returned 404 everywhere. Why?**
Vercel's FastAPI preset already routes every request to the app with its original path. Our `vercel.json` rewrites then replaced the path with `/api/index`, so FastAPI answered its own 404. The clue: the 404 body was FastAPI's, so the request *was* reaching the app. The fix: remove the rewrites, keep only the region pin.

**Q. Can login timing reveal which emails exist?**
No. An unknown email still runs one argon2 verify against a dummy hash, and returns the same 401 body as a wrong password.

**Q. Could someone forge a token with `alg: none`?**
No. `jwt.decode` pins `algorithms=["HS256"]` and requires `exp`, `iat` and `sub`. Tests cover alg=none, HS512 with our secret, a tampered signature, a wrong secret and an expired token; all give the identical 401. On Vercel, auth refuses to run with the dev-default secret at all.

**Q. Could the web app ever answer an MCP client with an HTML page?**
No. `/api/*` and `/mcp` have explicit routes that return the JSON 404, registered before the web build's fallback, and a test fails if anything is registered after the frontend.

**Q. Who actually calls `place_order` in Genie?**
On the live (API) path the model asks to call it, and `check_place_order` allows or blocks the call before it reaches `/mcp`; the model can't set `high_value_ack` itself. Only the local CLI path places it from code.

**Q. What did you find when you stress-tested your own design?**
Three things. The tools were sent with `strict: true`, which rejects the number limits in our schemas, so live chat would have failed on the first message; the evals had run on a different backend and never saw it. The yes-gate could get stuck: "yes", then "yes 2450", was refused because only the first reply counted (D52). And login had no rate limit (D54). Lesson: test the path that ships, not the one that is convenient.


**Q: Two messages arrive at once in one chat. What happens?** The first takes a lease on the conversation (one `UPDATE` setting `busy_until`); the second gets 409. A lease, not a lock: it expires if the server dies, and advisory locks don't survive a transaction pooler (D60).

**Q: How do you stop parallel requests overshooting the daily spend cap?** The estimated cost is added in the same statement that tests the cap, then corrected after the call (D63).

**Q: The model states a wrong price. Then what?** Code compares every ₹ amount with the tool results and adds a correction line (D56). It can't unsay a streamed word, and it doesn't check dish names.

**Q: How does voice work, and why not Whisper?** The browser turns speech into text and reads replies aloud, so there is no key, server or per-minute cost. Whisper or Sarvam would be more accurate, but the audio would go through our server and cost money (D74).

**Q: Can a misheard "yes" place an order?** Not from the web app: while a preview is open, spoken words only fill the box and need a tap (D74).

**Q: How is Hinglish handled?** The model reads it directly. Code adds two things: a table of Hindi food words so search works without a model, and a note to answer spoken Hindi in Roman letters (D75, D76).

**Q: How does group ordering stay safe?** Each dish is checked against the adder's and the organiser's diet and allergies; only the organiser previews and confirms, and any later change voids the preview (D45).

**Q: How do time and weather change suggestions?** The IST meal slot and listed hours rank restaurants, each dish has mealtimes, and rain, cold or heat reorder the dishes. Nothing is hidden, and if the weather service fails the rest still works (D46, D47, D78).

**Q: When is a restaurant closed?** When `is_open` is false, or the IST time is outside its `open_hours`. The check is code, in search, add, preview and place. No cache: the hours come with the row (D79). Price band is a rough cost level: the dataset README says 1 to 4, the data only has 1 to 3 (average dish about ₹214, ₹302, ₹328). Genie doesn't filter or rank by it.

**Q: Why do test-token accounts ignore opening hours?** The dataset's rule is `is_open`, and tests must give the same result at 3 AM as at noon. Real accounts follow the hours. It is written in the README, not hidden (D80).

**Q: How do you interrupt Genie while it talks?** A second recogniser listens only for stop words while it reads, plus a Stop button. Full talk-over needs echo cancellation the browser's speech API doesn't give (D82).

**Q: The transcript is wrong. What do you do?** A small model call fixes mishearings using nearby names, before anything is shown; code drops the fix if it changes a number, veg or non veg, cancel or a yes (D81).

**Q: What happens when the user says yes?** Code checks the gate (the latest preview, a plain yes, the amount for a big order) and calls `place_order` itself. No model is involved unless the order is refused, when the model explains why (D84).
