| Scenario | Result | Failed checks | Cart after last step |
|---|---|---|---|
| S1 make it two | PASS |  | [('Paneer Butter Masala (Regular)', 2)] |
| S2 swap for less spicy | PASS |  | [('Veg Hakka Noodles (Regular)', 1)] |
| S3 remove the drinks (none exist) | PASS |  | [('Masala Dosa', 1)] |
| S4 remove the rice | PASS |  | [('Paneer Butter Masala', 1)] |
| S5 make it jain | PASS |  | [('Paneer Butter Masala (Regular)', 1)] |
| S6 cheaper option | PASS |  | [('Paneer Butter Masala (Regular)', 1)] |
| S7 same as last time (no history tool) | PASS |  | [] |
| S8 closest alternative when the dish does not exist (Pune, no biryani) | PASS |  | [('Kadai Paneer (Special)', 10)] |
| S11 same as last time, with a real order history (get_my_usual) | PASS |  | [('Masala Dosa', 1)] |
| S13 Hinglish usual (wahi purana wala) | PASS |  | [('Masala Dosa', 1)] |
| S9 remove the dessert after a failed add left the cart empty (truthfulness) | PASS |  | [] |
| S10 remove the paneer when the cart has none (truthfulness) | PASS |  | [('Masala Dosa', 1)] |

12/12 scenarios pass.
