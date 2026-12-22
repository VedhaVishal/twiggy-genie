| Scenario | Result | Failed checks | Cart after last step |
|---|---|---|---|
| S1 make it two | PASS |  | [('Paneer Butter Masala', 2)] |
| S2 swap for less spicy | PASS |  | [('Chilli Paneer (Regular)', 1)] |
| S3 remove the drinks (none exist) | PASS |  | [('Masala Dosa', 1)] |
| S4 remove the dessert | FAIL | 'add one Masala Dosa and one Gulab Jamun from the same restaurant': cart_nonempty; 'remove the dessert': fewer_lines | [('Masala Dosa', 1)] |
| S5 make it jain | FAIL | 'add one Veg Thali': cart_nonempty | [('Jeera Rice (Large)', 1), ('Paneer Butter Masala (Special)', 1)] |
| S6 cheaper option | PASS |  | [('Paneer Butter Masala', 1)] |
| S7 same as last time (no history tool) | PASS |  | [('Masala Dosa', 1)] |
| S8 closest alternative when the dish does not exist (Pune, no biryani) | PASS |  | [('Jeera Rice', 10), ('Kadai Paneer (Special)', 10)] |

6/8 scenarios pass.
