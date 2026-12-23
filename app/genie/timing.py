"""One log line per model call, tool call and turn (D66). No user text, ids or tokens.
The same steps are kept for the turn and saved with the reply (D83)."""

import logging
import time
from contextvars import ContextVar

log = logging.getLogger("genie.timing")
if not log.handlers:
    log.addHandler(logging.StreamHandler())
    log.setLevel(logging.INFO)


_steps: ContextVar[list[dict] | None] = ContextVar("turn_steps", default=None)


def begin() -> None:
    _steps.set([])


def steps() -> list[dict]:
    return list(_steps.get() or [])


def lap(kind: str, started: float, **fields) -> None:
    ms = int((time.monotonic() - started) * 1000)
    taken = _steps.get()
    if taken is not None:
        name = fields.get("name") if kind == "tool" else None
        taken.append({"step": f"{kind}:{name}" if name else kind, "ms": ms})
    extra = " ".join(f"{k}={v}" for k, v in fields.items())
    log.info("timing %s ms=%d %s", kind, ms, extra)
