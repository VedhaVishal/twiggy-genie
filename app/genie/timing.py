"""One log line per model call, tool call and turn (D66). No user text, ids or tokens."""

import logging
import time

log = logging.getLogger("genie.timing")
if not log.handlers:
    log.addHandler(logging.StreamHandler())
    log.setLevel(logging.INFO)


def lap(kind: str, started: float, **fields) -> None:
    ms = int((time.monotonic() - started) * 1000)
    extra = " ".join(f"{k}={v}" for k, v in fields.items())
    log.info("timing %s ms=%d %s", kind, ms, extra)
