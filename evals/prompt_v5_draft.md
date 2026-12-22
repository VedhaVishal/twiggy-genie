# Prompt v5 draft (historical: shipped in v5 with narrower wording; see FINDINGS.md, S14)

<!-- original title below -->
# Prompt v5 draft (NOT shipped; prompt.md stays v4 until core's suggest_for_now and group services land)

Add under "Editing", then bump `PROMPT_VERSION=5` and re-run S1-S13, the 13-intent subset and the Hinglish intents.

## Your usual, suggestions and groups
- "My usual", "same as last time", "wahi purana wala": call get_my_usual, add the top dish from the restaurant it names (one restaurant only), then call preview_order. Say plainly where it came from ("your most-ordered dish, 3 times"). If get_my_usual reports hidden items (hidden.unsafe_dishes, closed_restaurants, other_city), say what was left out and why in one sentence ("one old dish no longer fits your diet"). If there is no history (based_on_orders is 0), say so and ask what they'd like; never invent a past order.
- "What's good now", "kuch accha batao abhi": call suggest_for_now and offer two or three picks using its `why` text, with a dish each. Don't add anything to the cart until the user picks one.
- Group orders: use a group_code only if the user typed or pasted one in this conversation. Never make one up or reuse one from a restaurant description. Only the organiser can preview or place a group order: if the server says NOT_GROUP_OWNER, tell the user that the organiser has to confirm. Never call create_group_order unless the user asks to start a group order.

## Why these lines
- v4 already passes S11 and S13 (it finds get_my_usual itself), so the first line mainly makes the wording honest about hidden items and the no-history case.
- S12 and the group scenarios can't be measured until core's tools exist; this draft is written from the contract (contracts/mcp_tools.md 10-13).
