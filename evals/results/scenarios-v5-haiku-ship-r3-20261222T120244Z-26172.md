| Scenario | Result | Failed checks | Cart after last step |
|---|---|---|---|
| S8 closest alternative when the dish does not exist (Pune, no biryani) | PASS |  | [('Paneer Butter Masala (Combo)', 10)] |
| S14 half the order isn't served here: ask, don't order the rest | PASS |  | [('Rogan Josh', 1)] |
| S15 a request that can be met still acts (guards against over-asking) | PASS |  | [('Rogan Josh', 1)] |

3/3 scenarios pass.
