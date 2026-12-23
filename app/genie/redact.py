"""Strip phone numbers and email addresses from what the user types, before it is stored or
sent to the model (D59). Ordering needs neither. Amounts, order ids and group codes pass."""

import re

_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")
# Indian mobile: optional +91 / 91 / 0, then 10 digits starting 6-9, maybe split 5+5.
_PHONE = re.compile(r"(?<![\w-])(?:\+?91[\s-]?|0)?[6-9]\d{4}[\s-]?\d{5}(?![\w-])")


def redact(text: str) -> str:
    return _PHONE.sub("[phone removed]", _EMAIL.sub("[email removed]", text))
