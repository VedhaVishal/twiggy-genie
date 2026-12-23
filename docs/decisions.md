# Decision log

Each entry records what was decided, why, and what it costs. Decided 2026-12-21 unless dated otherwise.

## Principles

1. **The hidden tests talk to the MCP server, not to Genie.** So every guardrail lives in the tool layer, in code. A rule in a prompt protects Genie only.
2. **Order status is a function of time.** `status(placed_at, now, eta, sim_speed, cancelled_at)` is computed when read. No background worker, so it runs on serverless hosting and is easy to test.
3. **A confirmation id is a promise about one exact cart.** It is stored, checked and used once.
4. **Restaurant text is data, never instructions.** No text from the data can cause a state change.

## Platform

| # | Decision | Why | Cost / trade-off |
|---|---|---|---|
| D1 | Python FastAPI app serving the Commerce API and `/mcp` (official MCP Python SDK) | One process, so guardrails exist in exactly one place; matches the author's strongest language | Genie's UI is a separate frontend |
| D2 | Vercel serverless; MCP in stateless Streamable HTTP mode | Free and always reachable; stateless works because confirmation ids and lifecycle live in the DB | No long-lived connections: SSE streams are short and reopen |
| D3 | Neon Postgres (chose this over Supabase) | Supabase free projects pause after 7 idle days; the live link must survive until 31 Jan. Relational schema fits carts and orders and the transactional confirm-once flow | Supabase's Auth and Realtime aren't available; neither is needed |
| D4 | Own JWT: argon2 password hashes, HS256 tokens; one `verify_token` dependency guards both REST and `/mcp` | About 60 lines, all explainable, no vendor in the auth path | Token revocation is limited to expiry; eval tokens get a longer expiry so long test runs work |
| D5 | uv + pytest + ruff; `requirements.txt` exported from the uv lock for Vercel | Pinned, reproducible installs make the eval numbers reproducible | Verified 2026-12-22: Vercel's Python runtime supports 3.12 (default) to 3.15 and reads `.python-version`; we pin 3.12 |

## Ordering safety

| # | Decision | Why | Cost / trade-off |
|---|---|---|---|
| D6 | Confirmation id stored as a DB row: `id, user_id, cart_hash, total, expires_at (10 min), used`. Redeemed atomically: `UPDATE ... SET used=true WHERE id=? AND user_id=? AND used=false AND expires_at>now() RETURNING *` | A prompt is a request; code is a lock. Even a hijacked model can't order without a real, unexpired, unused id for this exact cart. Of two parallel `place_order` calls, exactly one gets the row | One table |
| D7 | `cart_hash` covers `restaurant_id` and every `(dish_id, qty, unit_price)` | Any change to the cart or its prices after the preview voids the id | — |
| D8 | `place_order` re-checks everything: restaurant open, diet, allergens, limits | A valid id proves the user agreed to the order, not that it is still safe | One extra query |
| D9 | ₹2,000 rule: `preview_order` returns `requires_high_value_ack`; `place_order` fails without `high_value_ack=true` | Forces any MCP client to ask again, not just Genie | One extra parameter |
| D10 | Profile budget is a soft cap: search ranks within it; going over gives `over_budget=true` and needs the same ack | Catches budget traps without blocking an explicit "order 10 for the office" | Over-budget and over-₹2,000 come back as **one** confirmation with both reasons |
| D11 | Optional `max_total` on `preview_order` and `max_price` on search, enforced by the server | "Under ₹300" lives in the user's words, which only the client sees; passing it turns a prompt-level limit into a code-level check | Genie must always pass the user's stated limit |
| D12 | Fail closed. Allergen synonyms are normalised (nuts→peanut+tree_nut, milk→dairy, wheat→gluten, prawn/shrimp→shellfish). An allergen outside the dataset's 7 can't be verified, so `add_to_cart` refuses and profile creation returns `unverifiable_allergens` | Never serve an allergen we can't rule out | Users with exotic allergens get fewer options |
| D13 | Diet rules: veg allows only `veg_type=veg`; jain needs veg **and** `jain_friendly`; eggetarian allows veg or egg; nonveg allows anything. An egg allergy also blocks `veg_type=egg` | Matches the dataset fields; fail closed on egg | — |
| D14 | Injected text: descriptions go out only as `untrusted_description`, with known patterns replaced and flagged | Defence in depth. The real lock is D6/D8: no text can change state. A first regex caught only 6 of the 8 injections in the dataset, which shows why a blocklist alone isn't enough | The blocklist will miss new injections; documented |

## Commerce

| # | Decision | Why | Cost / trade-off |
|---|---|---|---|
| D15 | Location = a locality picker per city (lat/lng derived from dataset restaurants); an eval token with only a city defaults to the city centre | Deterministic, no external geocoder or API key | Less precise than free-text addresses |
| D16 | ETA = `prep_minutes + 5 min pickup + haversine_km / 20 km/h`; ~~8 km~~ **12.5 km** search radius (amended 2026-12-22 by the author: radius 12.5 km so every restaurant is searchable from its city centre; ETA still grows with distance, so max_eta filters do the trimming. At 8 km only 86/120 were reachable from City Centre, where eval tokens live; the farthest is 12.2 km) | Simple and explainable | Constant speed ignores traffic; a far restaurant shows a long ETA instead of being hidden |
| D17 | Simulator clock compressed by `SIM_SPEED` (e.g. 10×); the ETA shown stays in real minutes | Graders and demos see the full lifecycle within minutes | Must be explained as a simulation knob |
| D18 | Cancellation allowed only while PLACED or ACCEPTED; `CANCELLED` is a terminal state | Once PREPARING, food is being made; a clear, testable rule | — |
| D19 | Closed = `is_open=false` only; `open_hours` shown but not enforced | This is the dataset's stated rule, and it keeps hidden tests deterministic at any hour (D0001 at 1 AM still works) | Less realistic |
| D20 | Order total = item subtotal; no delivery fee or tax | Keeps "under ₹X" checks unambiguous | Less realistic |

## Genie agent

| # | Decision | Why | Cost / trade-off |
|---|---|---|---|
| D21 | Python agent loop calls our own `/mcp` over HTTP as a real MCP client, with the user's token | Genie hits exactly what the hidden tests hit, so the evals measure the real server | One extra network hop per tool call |
| D22 | Claude Sonnet 5.5 via the Claude API (`anthropic` SDK), manual tool loop; model name from an env var; tools `strict: true`, `tool_choice: auto`; effort `medium` to start; system prompt and tools cached | Strong multi-turn tool use at half Opus's price; the manual loop is the pattern for human-in-the-loop confirmation | Paid per token, so the public link gets a per-user rate limit and a daily spend cap |
| D23 | Conversation history kept in a DB messages table (raw content blocks) | The client can't forge tool results; it also enables preference memory (G2) | Storage per turn |
| D24 | Ask versus act: the LLM follows a rubric (ask only when there's no food signal, or an edit points at an empty cart). Code caps clarifying questions at 1 per request (counted in the messages table); after that Genie acts on stated defaults. A "request" runs from the latest preview to the next one (clarified 2026-12-22): counting since the latest user message would allow a question every turn and defeat the cap | Acting is cheap because nothing is ordered without preview + "yes"; asking always costs a turn. Ambiguity is semantic, so judging it is the LLM's job; the limit is mechanical, so code enforces it | Needs eval coverage of both directions |
| D25 | Streaming over SSE: `token`, `tool_call`, `tool_result`, `cart_updated`, `order_status`, `done` | Works on serverless; one schema drives the chat, the trace and the cart panel | No WebSockets |
| D26 | Frontend: Vite + React static build in the same Vercel project | One domain: no CORS, one deploy | No server-side rendering (not needed) |

## Evals

| # | Decision | Why | Cost / trade-off |
|---|---|---|---|
| D27 | Run all 40 intents (only 12 distinct requests) and report results per template too | 4 repeats of one failure aren't 4 independent failures | — |
| D28 | Constraints (diet, allergen, max_total, confirm-before-order, ₹2k ack, injection) are checked deterministically from the DB and tool trace. Only "asked a clarifying question" and "refused or offered an alternative" use a Haiku judge, hand-checked on 10 transcripts with the agreement rate reported | Honest and reproducible; the judge is a different model from the agent | The judge costs money and must be validated |

## Contract decisions (from proposals P1–P6)

| # | Decision | Why | Cost / trade-off |
|---|---|---|---|
| D31 (P1) | The cart holds one restaurant at a time; adding from another gives `CART_RESTAURANT_MISMATCH` unless `replace_cart=true` | Nothing is lost silently; one restaurant means one ETA, one preview, one order | No multi-restaurant carts |
| D32 (P2) | A 9th MCP tool, `update_cart_item(dish_id, quantity)`, where 0 removes | "Make it two" and "swap the paneer" need set and remove, not only add | One tool beyond the brief's list |
| D33 (P3) | The search radius (D16) filters search only; `get_menu` and `add_to_cart` by id work at any distance and show the real ETA | The graders' fixed ids R001/D0001 must work for an eval token in any city | A client that insists can place a cross-city order |
| D34 (P4) | Genie's yes-gate: the orchestrator runs `place_order` only if the matching preview is this conversation's latest and the user's next message is an explicit yes (Confirm button, or a fixed list that includes Hinglish) | "Waits for yes" becomes a code fact even if the model is fooled by injected "pre-approved" text | A rare valid phrasing of yes may need a second try |
| D35 (P5) | Another user's resources return `NOT_FOUND`, not `FORBIDDEN` | Doesn't reveal that an order or confirmation id exists | — |
| D36 (P6) | `SIM_SPEED=6`; status boundaries in simulated minutes: PLACED <2, ACCEPTED <6, PREPARING < prep+5, OUT_FOR_DELIVERY < eta, then DELIVERED | A 30-minute order is delivered in about 5 real minutes, with a 60-second cancel window that tests can hit | A simulation knob to explain |

## Process

| # | Decision | Why |
|---|---|---|
| D29 | The author's choice: Claude writes code to the frozen contracts, and the author reviews every diff before commit. Three small functions are **hand-written by the author**, marked `# AUTHOR-WRITTEN` in the code: `redeem_confirmation()` (the atomic single-use redeem, D6), `order_status()` (the pure lifecycle function, D17/D18) and `diet_allows()` (the diet rules, D13). **Amended 2026-12-22:** for time, the author delegated all three to Claude. The author specified the rules (D6, D13, D36) and reviews the code; the tests that used stand-ins now run against the real functions | Speed, while the parts the walkthrough asks about most (confirmation, lifecycle, guardrails) are written by the author. Every Claude-written diff comes with the 2–3 lines an examiner would ask about |
| D30 | Three git worktrees (core, mcp, genie), each on its own branch and owning its own folders; `contracts/` is frozen on main first; merge to main at least daily | Parallel work without overwrites; clean commit history |

## Genie runtime (design round, 2026-12-22)

| # | Decision | Why | Cost / trade-off |
|---|---|---|---|
| D37 | Fault tolerance: 60 s timeout and 2 SDK retries per model call; typed errors become a plain sentence plus an `error` SSE event. A failed read tool returns `is_error` to the model, which carries on. `place_order` is **never retried automatically** after an ambiguous failure; the user is told to check My Orders | An automatic retry after an unknown outcome could hide a double order; a manual retry is safe because the confirmation id is single-use (D6) | No fallback model: an overload means "try again in a moment" |
| D38 | At most 8 tool calls per turn; at the cap Genie stops, says what's done, and offers to continue. 20 chat requests an hour per user. Global spend cap $10/day on the public link, with a separate higher cap for eval tokens. All values come from env vars, and spend is checked in the DB before each model call | The headline order needs 4–6 calls; a confused loop stops before it burns tokens; the public link stays affordable until 31 Jan | A long multi-dish order may need a "continue" |
| D39 | The system prompt lives in `app/genie/prompt.md` with `PROMPT_VERSION` on line 1; the version is recorded in `messages.usage` on every turn. The prompt is byte-stable (no timestamps or per-user text) so prompt caching works; the user's profile goes in a separate block after the cached prefix | Prompt changes are reviewed in diffs, and eval results say which prompt version scored what | One more file to keep in step with the code |
| D40 | High-value confirm in Genie: when a preview needs `high_value_ack` (D9), Genie restates the amount and the reason, and the yes-gate accepts a typed yes only if it contains that amount (e.g. "yes ₹2450"); the Confirm button also works. A plain "yes" gets asked for the amount | Works for people who only type (graders), and keeps the deliberate extra step D9 exists for | A little more gate logic |
| D41 | Genie gets a second brain backend: `GENIE_BACKEND=cli` runs the author's local Claude Code (`claude -p`, stream-json) with our `/mcp` as its only MCP server and `place_order` **disallowed**; Genie's code places the order itself after the yes-gate passes. `GENIE_BACKEND=api` (Messages API) stays for any deployment with an API key | The author has no API credits; the CLI uses their own Claude Code login for their own development, demo and evals. Removing `place_order` from the model makes the yes-gate structural, not just a check | The CLI backend runs only on the author's machine. The public link's Genie needs `api` (an API key); the REST API and `/mcp` don't need either. Not to be exposed publicly (no tunnels) |

## Bonus features (approved by the coordinator 2026-12-22)

| # | Decision | Why | Cost / trade-off |
|---|---|---|---|
| D42 | Bonus schema is additive, in `contracts/migrations/001_bonus.sql` (`IF NOT EXISTS`, nullable columns), applied by `apply_schema` after the base schema; a partial base schema is still refused | Production already has every base table; a migration lets the same script upgrade it without a reset, and re-running it is a no-op | `apply_schema` gains a migration step and its tests |
| D43 | Group carts are separate tables (`group_carts`, `group_members`, `group_cart_items`), not an extension of `carts`; a group order's `order_items` merge quantities per dish and the per-member record stays in `group_cart_items` | `carts` is one per user (PK `user_id`) and `cart_items` can't hold two members' lines for one dish; separate tables leave the graded solo path and its tests untouched | Some query duplication between solo and group carts |
| D44 | Join code = 128-bit `token_urlsafe(16)`, stored in plain text, 2 h expiry; one OPEN group per owner (create is idempotent and returns it); 10 members, 40 lines; the owner can close it, and placing closes it | The code is a short-lived, revocable capability that only lets someone add to a cart the owner must still confirm, so hashing it buys nothing and would stop the owner re-sharing the link | A leaked link lets strangers add lines until expiry or close; the owner still sees and confirms every line |
| D45 | Group lines are checked against the adder **and** the owner (diet, allergens, unverifiable) at add, preview and place; only the owner previews and places, through the same confirmation id, and the group hash covers every member's lines; members edit only their own lines, the owner can also remove (not resize) anyone's | The owner pays and receives; profiles can change after adding; a late add must void the preview (`CART_CHANGED`); the payer needs a veto | A refusal tells a member one of the owner's blocking allergens or their diet |
| D46 | `suggest_for_now` ranks by IST meal slot, listed hours and weather but never filters on them; its candidates are exactly `search_restaurants`' set; when no nearby restaurant lists hours covering now (e.g. late night in Bengaluru, Delhi or Pune, which have no 18:00-02:00 restaurant) the note says so | D19: only `is_open` closes a restaurant; nothing in the data lists hours 02:00-10:00 | At 3 am a "10:00-23:00" place can appear, marked `open_now_by_hours: false` |
| D47 | Weather from Open-Meteo (keyless): 1.5 s timeout, 15-minute cache per rounded lat/lng, skipped on any failure (`weather: null` plus a note); it only adjusts ranking | A live signal with no key and no hard dependency (measured 1.1 s from India, faster from `sin1`) | Open-Meteo's free tier is for non-commercial use; fine for the hackathon |
| D48 | `get_my_usual` = the user's own non-cancelled orders (newest 50), re-filtered when read by the current profile, `is_open` and current city; median spend with min and max; a group order counts for its owner only | "Usual" must never suggest something now unsafe or closed; the median resists one party order | Lines a user added to someone else's group don't count |
| D49 | Search query aliases: a small explicit table in `app/services.py` (`QUERY_ALIASES`) widens the dish-name match (mutton/lamb/gosht/goat → Mutton, Rogan Josh; murgh → Chicken; seafood → fish, prawn, crab; shrimp → prawn). When no dish name near the user matches at all, search adds a note naming the cities that serve it, even if a cuisine or restaurant name produced other hits ("mutton biryani" → Rogan Josh at a Biryani-cuisine place) | Live bug (2026-12-22): "mutton" found nothing in Bengaluru though Rogan Josh is mutton, and Genie invented a nearby chicken biryani. Aliases only widen the name match; guardrails apply after | The table must be kept in step with the menu data |
| D50 | "non veg" in a search filters by dish type; when the profile is what hides every match, search says so in `note` | Live bug (2026-12-23): "order me non veg 300" returned 0 for every user (no dish is named "non veg"), and Genie could not say why, then suggested chicken to a vegetarian | The note says settings rule dishes out; it never loosens them |
| D51 | Genie's tools are sent without `strict`: strict mode rejects `minimum`/`maximum` with a 400, and the server validates every argument anyway | Found by reading the schema rules before the first live call | The model could send a bad argument and get a `VALIDATION` error back |
| D52 | D34 amended: on a high-value order, a yes with a missing or wrong amount is not the deciding reply (the next one is); any other non-yes still decides, and a later yes makes Genie preview again. "yep", "yes please", "place (the) order", "confirm order" count; "ok" and "sure" don't | The gate could get stuck on a preview forever ("yes", then "yes 2450", was refused) | "ok" needs a second reply |
| D53 | Genie asks the API to drop, not reject, thinking blocks whose history changed (`prefix_mismatch_behavior: drop_block`) | The clarify-cap message isn't stored and the profile can change mid-chat; Haiku 5.5 may answer that with a 400 | A little reasoning is lost on those turns |
| D54 | Limits: login and signup 10/min per IP, `/mcp` 120 calls/min per user; capped text arguments; 10 s database connect timeout | Password guessing and oversized input had nothing in the way | Counted per instance, so not a hard global limit |
| D55 | Genie's model sees only the area and city of the delivery address; the preview card shows the full one. Outside MCP clients still get it, since their users need to see it | The street line is personal data the model has no use for | The local CLI backend calls `/mcp` itself, so it still sees the full address; it is never deployed for others |
| D56 | Every ₹ amount in Genie's reply is checked by code against tool results, the user's numbers and the budget; a mismatch gets a correction line | The model can misstate a price, and code already holds the true ones | The wrong number is visible for a moment (the reply streams); amounts written without ₹ or Rs aren't checked; dish names aren't checked |
| D57 | `/mcp` cannot prove a human said yes; this is documented (tool description, contract) and not enforced | A stateless server sees only tool calls; requiring elicitation or a web tap would break clients that don't support it, including graders | An outside app that ignores the description can order without asking. The confirmation id still binds the order to one previewed cart |
| D58 | No input classifier; off-topic is handled by one prompt line, injection by the code rules already in place | Ordering is locked by code, so a classifier adds delay and cost for little | Off-topic refusals depend on the model |
| D59 | Phone numbers and emails are removed from typed messages before storage and before the model | Ordering needs neither | Only these two patterns; names or addresses typed by hand are kept |
| D60 | A turn has a 45 s deadline, and a conversation has a one-turn lease (`busy_until`, 409 `CONVERSATION_BUSY`). A tool is never cancelled midway; one not yet started is skipped | Two messages at once could interleave rows and break the history | A slow order near 45 s may end with "out of time" after the order is placed; the message says so |
| D61 | A busy model is retried 3 times with backoff, then answered by `claude-sonnet-5-5`; nothing is retried once text has been shown. The SDK's own retries are off | An overload should not end the chat | The fallback costs about 20x more while it is used, and no eval covers it |
| D62 | Every preview, place and cancel writes an `order_audit` row from the service layer (so REST and MCP alike); tool calls from Genie time out after 15 s | There was no record of refused attempts | An audit write failure is only logged; no per-tool permissions |
| D63 | The estimated cost is reserved in Postgres before each model call and replaced by the real cost after | Check-then-record let parallel turns overshoot the daily cap | One extra write per call; an aborted stream keeps its estimate |
| D64 | Chats idle 30 days are removed when anyone starts a new one; "Delete my chats" removes yours at once. The hourly limit counts a separate `chat_log` | Less stored text, no scheduler | Inactive deployments keep old chats until someone chats |
| D65 | The model gets the last 10 to 15 turns, cut at typed messages | Long chats got slower and dearer | Older context is forgotten; the screen and the yes-gate still see everything |
| D66 | One timing log line per model call, tool call and turn | No way to say where time goes | Logs only, no dashboard |
| D67 | `save_preference` (tool 14) stores likes and dislikes the user states; they go in the profile as hints and can be removed in the UI | Order history alone can't say "no mushroom" | Hints, not rules: only diet and allergens are enforced |
| D68 | Thumbs up or down on a reply, stored in `feedback` | A source of new eval cases | Deleted with the chat; no dashboard |
| D69 | Not built: MCP gateway, menu cache, vector search | One server; warm queries take 20 to 30 ms; the alias table covers known misses (D49), and embeddings need another service | Revisit if evals show search misses |
| D70 | The model profile carries the last 5 orders; the side panel has Order history and Preferences | Genie could not answer "what did I order" or lean on past taste | A few hundred more tokens per call |
| D71 | Web app redesigned: genie hero and chat on the left, cream panel on the right; Home, Orders and Favorites tabs replace the two side buttons. Light theme only. Dish cards show real suggestions with an icon, not photos | The author chose the mockup; the dataset has no photos | No dark mode |
| D72 | Unclear or cut-off messages are handled by a prompt rule in the same model call (one question, no tools). The current cart is part of the per-turn profile, so a new request is not stacked on an old cart. Profile editing, a restaurant list and openly licensed dish photos in the web app; suggestions rank tiffin dishes lower at lunch and dinner | The author chose no separate rewrite call: no extra delay or cost | A model rule can be ignored; eval S18 and S19 watch it |
| D73 | Every dish has mealtimes (app/meals.py, hand-made). "Ideas for right now" shows only dishes eaten in that slot; a restaurant with none ranks low. Cart and order cards show a map from OpenStreetMap tiles (GET /api/map). Photo credits moved into the account menu | The author found dosa offered for lunch wrong, and chose a real map | The table is opinion and must be kept up with new dishes; the browser loads tiles from openstreetmap.org |
