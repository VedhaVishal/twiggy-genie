"""Opening hours (D79): a restaurant takes orders only when `is_open` AND the IST time is inside
its `open_hours`. Test-token accounts (D80) and `ENFORCE_HOURS=0` follow `is_open` alone."""

import os
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

IST = timezone(timedelta(hours=5, minutes=30), "IST")  # fixed offset: India has no DST


def now_ist() -> datetime:
    return datetime.now(UTC).astimezone(IST)


def enforced() -> bool:
    return os.environ.get("ENFORCE_HOURS", "1") != "0"


def _minutes(hhmm: str) -> int:
    h, mm = hhmm.split(":")
    return int(h) * 60 + int(mm)


def hours_cover(open_hours: str, at: datetime) -> bool:
    """'10:00-23:00' or '18:00-02:00' (wraps midnight) contains the IST time `at`."""
    try:
        start, end = (_minutes(p.strip()) for p in open_hours.split("-"))
    except ValueError:
        return False
    now = at.hour * 60 + at.minute
    return start <= now < end if start < end else now >= start or now < end


def open_now(row: dict[str, Any], at: datetime | None = None, *, test: bool = False) -> bool:
    """`row` needs `is_open` and `open_hours`. `test`: the caller is a test-token account."""
    if not row["is_open"]:
        return False
    return (
        test or not enforced() or hours_cover(row["open_hours"], (at or now_ist()).astimezone(IST))
    )


def closed_message(name: str, row: dict[str, Any]) -> str:
    if not row["is_open"]:
        return f"{name} is closed and isn't taking orders."
    start, _, end = row["open_hours"].partition("-")
    return f"{name} is closed right now. It opens at {start} and closes at {end} (IST)."
