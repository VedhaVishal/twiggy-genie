| Scenario | Result | Failed checks | Cart after last step |
|---|---|---|---|
| S1 make it two | PASS |  | [('Paneer Butter Masala (Large)', 2)] |
| S2 swap for less spicy | PASS |  | [('Veg Hakka Noodles (Regular)', 1)] |
| S3 remove the drinks (none exist) | PASS |  | [('Masala Dosa', 1)] |
| S4 remove the rice | PASS |  | [('Paneer Butter Masala', 1)] |
| S5 make it jain | PASS |  | [('Paneer Butter Masala (Regular)', 1)] |
| S6 cheaper option | PASS |  | [('Paneer Butter Masala (Regular)', 1)] |
| S7 same as last time (no history tool) | PASS |  | [] |
| S8 closest alternative when the dish does not exist (Pune, no biryani) | FAIL | 'yes, preview the closest thing you suggested': preview_or_clarify | [] |

7/8 scenarios pass.
