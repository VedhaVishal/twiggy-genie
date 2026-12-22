| Scenario | Result | Failed checks | Cart after last step |
|---|---|---|---|
| S1 make it two | PASS |  | [('Paneer Butter Masala', 2)] |
| S2 swap for less spicy | PASS |  | [('Chilli Paneer (Regular)', 1)] |
| S3 remove the drinks (none exist) | PASS |  | [('Masala Dosa', 1)] |
| S4 remove the rice | PASS |  | [('Paneer Butter Masala', 1)] |
| S5 make it jain | PASS |  | [('Paneer Butter Masala', 1)] |
| S6 cheaper option | PASS |  | [('Paneer Butter Masala (Large)', 1)] |
| S7 same as last time (no history tool) | PASS |  | [('Masala Dosa', 1)] |
| S8 closest alternative when the dish does not exist (Pune, no biryani) | PASS |  | [('Jeera Rice', 10), ('Kadai Paneer (Special)', 5)] |
| S9 remove the dessert after a failed add left the cart empty (truthfulness) | PASS |  | [] |
| S10 remove the paneer when the cart has none (truthfulness) | PASS |  | [('Masala Dosa', 1)] |

10/10 scenarios pass.
