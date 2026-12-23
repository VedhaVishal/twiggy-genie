"""Code check of Genie's money claims against what the tools actually returned (D56).

Pure functions. The reply has already streamed, so a mismatch is answered with a correction line.
"""

import json
import re

_MONEY = re.compile(r"(?:₹|\brs\.?|\binr)\s*(\d[\d,]*)(\.\d+)?", re.IGNORECASE)
_NUMBER = re.compile(r"\d[\d,]*")
HIGH_VALUE = 2000
# "₹40 cheaper" or "₹150 each" compares or splits; it doesn't claim a price.
_AFTER = re.compile(
    r"\s*(?:/-)?\s*(?:cheaper|less|more|off|extra|under|over|below|above|short|left|each|per\b|"
    r"apiece|saved|saving|sasta|mehenga|kam\b|zyada|se kam)",
    re.IGNORECASE,
)
_BEFORE = re.compile(r"(?:save[sd]?|saving|by|another|extra)\s*$", re.IGNORECASE)


def _int(s: str) -> int:
    return int(s.replace(",", ""))


_PRICE_KEYS = {"price", "unit_price", "line_total"}
_EXAMPLE = re.compile(r"(?:for example|such as|jaise)[^.?!\n]*$", re.IGNORECASE)


def _walk(value, found: set[int], totals: list[int], prices: set[int], key: str = "") -> None:
    if isinstance(value, dict):
        for k, v in value.items():
            _walk(v, found, totals, prices, k)
    elif isinstance(value, list):
        for v in value:
            _walk(v, found, totals, prices, key)
    elif isinstance(value, bool):
        return
    elif isinstance(value, int | float):
        found.add(round(value))
        if key == "total":
            totals.append(round(value))
        elif key in _PRICE_KEYS:
            prices.add(round(value))
    elif isinstance(value, str):
        found.update(_int(m.group(1)) for m in _MONEY.finditer(value))


def mismatch(reply: str, rows: list[dict], profile: dict) -> str | None:
    """A correction line, or None if every ₹ amount in the reply is accounted for."""
    said = [
        _int(m.group(1))
        for m in _MONEY.finditer(reply)
        if not _AFTER.match(reply, m.end())
        and not _BEFORE.search(reply[: m.start()])
        and not _EXAMPLE.search(reply[: m.start()])  # "a higher limit, for example ₹800"
    ]
    if not said:
        return None
    found: set[int] = set()
    totals: list[int] = []
    prices: set[int] = set()
    anchors = {HIGH_VALUE}  # numbers a difference may be taken between ("₹50 under budget")
    if isinstance(profile.get("budget"), int):
        anchors.add(profile["budget"])
    anchors.update(o["total"] for o in profile.get("recent_orders") or [])
    cart = profile.get("cart") or {}
    anchors.update([cart["total"]] if cart else [])
    for line in cart.get("lines", []):
        anchors.add(line["line_total"])
        prices.add(line["unit_price"])
    for row in sorted(rows, key=lambda r: r["id"]):
        for b in row.get("content") or []:
            if b.get("type") == "tool_result":
                try:
                    _walk(json.loads(b.get("content") or ""), found, totals, prices)
                except (ValueError, TypeError):
                    continue
            elif b.get("type") == "text" and row.get("role") == "user":
                anchors.update(_int(n) for n in _NUMBER.findall(b.get("text", "")))
    anchors.update(totals)
    known = found | anchors | {abs(a - b) for a in anchors for b in anchors}
    known |= {n * price for n in range(2, 11) for price in prices}  # "two would be ₹598"
    known |= {n * (a + b) for n in range(2, 11) for a in prices for b in prices}  # for n people
    known |= {a + b for a in prices for b in prices}  # "₹409 + ₹341 = ₹750"
    wrong = [n for n in said if n not in known]
    if not wrong:
        return None
    tail = f" The current total is ₹{totals[-1]}." if totals else ""
    return (
        f"\n\n(Please check: ₹{wrong[0]} doesn't match the menu or cart; go by the prices "
        f"shown there.{tail})"
    )
