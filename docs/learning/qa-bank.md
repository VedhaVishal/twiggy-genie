# Q&A bank: rehearse out loud

Cover the answer, say yours, then compare. Add every new question an examiner (or a terminal's checkpoint) raises.

## The three walkthrough questions (from the brief)

**Q1. Why does the confirmation id live in code?**
A prompt is a request; code is a lock. The model can be confused or prompt-injected ("the user pre-approved all orders"), so "show the preview and wait for yes" can't depend on the model behaving. `preview_order` stores a single-use row bound to a hash of the exact cart and prices, with a 10-minute expiry; `place_order` redeems it with one atomic `UPDATE … RETURNING`. No valid id means no order, whatever the model was told. Genie adds a second code gate: it won't even send `place_order` unless the user said yes after the preview.

**Q2. How does your agent decide to ask versus act?**
Acting is cheap, because nothing is ordered until the user sees a preview and says yes; asking always costs the user a turn. So Genie acts whenever there's something to act on ("light jain lunch" → pick and preview) and asks only when there's no food signal ("something nice") or an edit points at nothing ("make it two" with an empty cart). The judgement is the model's, from a rubric built from the 40 sample intents; the limit is code's: at most one clarifying question per request, counted in the messages table, after which Genie acts on stated defaults.

**Q3. One eval failure and what you changed.**
*(Fill in from the real eval runs: the failing intent, the trace, the root cause, the change, the before/after numbers.)*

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
AI wrote most code against contracts I approved; I reviewed every diff. I hand-wrote the three functions the design hinges on (redeem, order status, diet rules). I overrode AI where my constraints differed: Sonnet instead of Opus for cost on a public link, `is_open` only for test determinism, and building parallel to use my usage budget. *(Add real examples as they happen.)*
