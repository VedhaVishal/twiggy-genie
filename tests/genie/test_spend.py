from datetime import date

from scripts.spend import table


def test_spend_table_adds_up_and_shows_what_is_left():
    money = [(date(2026, 12, 24), 3, 0.5)]
    tokens = [(date(2026, 12, 24), 10, 20, 30, 40), (date(2026, 12, 23), 1, 2, 3, 4)]
    out = table(money, tokens, 5.0).splitlines()
    assert out[1].startswith("2026-12-23")
    assert out[-2].split() == ["total", "3", "11", "22", "33", "44", "0.5000"]
    assert out[-1] == "spent $0.5000 of $5.00, about $4.50 left"
