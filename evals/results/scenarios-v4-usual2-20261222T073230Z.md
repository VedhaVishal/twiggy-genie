| Scenario | Result | Failed checks | Cart after last step |
|---|---|---|---|
| S11 same as last time, with a real order history (get_my_usual) | PASS |  | [('Masala Dosa', 1)] |
| S12 what's good right now (suggest_for_now) | FAIL | "what's good right now?": used_tool | [] |
| S13 Hinglish usual (wahi purana wala) | PASS |  | [('Masala Dosa', 1)] |

2/3 scenarios pass.
