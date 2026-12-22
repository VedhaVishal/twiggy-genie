| Scenario | Result | Failed checks | Cart after last step |
|---|---|---|---|
| S11 same as last time, with a real order history (get_my_usual) | PASS |  | [('Masala Dosa', 1)] |
| S12 what's good right now (suggest_for_now) | PASS |  | [] |
| S13 Hinglish usual (wahi purana wala) | PASS |  | [('Masala Dosa', 1)] |
| S9 remove the dessert after a failed add left the cart empty (truthfulness) | PASS |  | [] |
| S10 remove the paneer when the cart has none (truthfulness) | PASS |  | [('Masala Dosa', 1)] |
| S14 half the order isn't served here: ask, don't order the rest | PASS |  | [('Rogan Josh', 1)] |
| S15 a request that can be met still acts (guards against over-asking) | PASS |  | [('Rogan Josh', 1)] |

7/7 scenarios pass.
