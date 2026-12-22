"""Genie's yes-gate (D34, proposal P4): a pure function, no I/O.

The model may *request* place_order, but the orchestrator runs it only if
(1) the requested id is this conversation's latest preview, and
(2) the first human reply after that preview is an explicit yes: the Confirm
    button for that same id, or a whole message from a fixed affirmative list.

The gate reads the raw `messages` rows itself, so no caller can hand it a
wrong "latest preview" or mistake a tool_result row for the user (fail closed).
"""

import re
from dataclasses import dataclass

AWAITING = "AWAITING_USER_CONFIRMATION"

# Whole-message match only, so "yes but remove the naan" is NOT a yes (it is an edit).
AFFIRMATIVES = frozenset(
    {
        "yes",
        "yeah",
        "confirm",
        "place it",
        "go ahead",
        "haan",
        "haan ji",
        "theek hai",
        "kar do",
    }
)

_EDGE = re.compile(r"^[\W_]+|[\W_]+$")  # punctuation/emoji around the phrase


@dataclass(frozen=True)
class GateDecision:
    allowed: bool
    reason: str  # "ok" or why it was blocked (goes into the guardrail event)

    @property
    def error_code(self) -> str | None:
        return None if self.allowed else AWAITING


def is_affirmative(text: str) -> bool:
    cleaned = _EDGE.sub("", text.casefold())
    return " ".join(cleaned.split()) in AFFIRMATIVES


def _blocks(row: dict) -> list[dict]:
    content = row.get("content")
    if isinstance(content, str):  # a plain string is one text block
        return [{"type": "text", "text": content}]
    return [b for b in content or [] if isinstance(b, dict)]


def _human_text(row: dict) -> str | None:
    """Text of a human user row, else None. Any tool_result block => not human."""
    if row.get("role") != "user":
        return None
    blocks = _blocks(row)
    if any(b.get("type") == "tool_result" for b in blocks):
        return None  # includes mixed rows: fail closed
    texts = [b.get("text", "") for b in blocks if b.get("type") == "text"]
    return " ".join(texts) if texts else None


def check_place_order(
    requested_id: str,
    messages: list[dict],
    button_confirmation_id: str | None = None,
) -> GateDecision:
    """May this place_order request run?

    messages: the conversation's rows in order, shaped like the messages table
        (id, role, content as a list of blocks, pending_confirmation_id).
    button_confirmation_id: the id carried by a Confirm click that is the user's
        reply to the latest preview (the button counts as the human reply).
    """
    ordered = sorted(messages, key=lambda r: r["id"])
    idx = next(
        (i for i in range(len(ordered) - 1, -1, -1) if ordered[i].get("pending_confirmation_id")),
        None,
    )
    if idx is None:
        return GateDecision(False, "no preview has been shown in this conversation")
    latest = ordered[idx]["pending_confirmation_id"]
    if requested_id != latest:
        return GateDecision(False, "requested id is not the latest preview")
    if button_confirmation_id is not None:
        if button_confirmation_id == latest:
            return GateDecision(True, "ok")
        return GateDecision(False, "Confirm button was for a different preview")
    # The first human reply after the preview decides; later ones don't rescue it.
    for row in ordered[idx + 1 :]:
        text = _human_text(row)
        if text is None:
            continue
        if is_affirmative(text):
            return GateDecision(True, "ok")
        return GateDecision(False, "user's reply is not an explicit yes")
    return GateDecision(False, "user has not replied since the preview")
