"""Genie's yes-gate (D34, proposal P4): a pure function, no I/O.

The model may *request* place_order, but the orchestrator runs it only if
(1) the requested id is this conversation's latest preview, and
(2) the first human reply after that preview is an explicit yes: the Confirm
    button for that same id, or a whole message from a fixed affirmative list, and
(3) that yes is the newest message the user sent (D89): a yes is spent once, so a
    later "something spicy" can't ride on it.

The gate reads the raw `messages` rows itself, so no caller can hand it a
wrong "latest preview" or mistake a tool_result row for the user (fail closed).
"""

import json
import re
from dataclasses import dataclass

AWAITING = "AWAITING_USER_CONFIRMATION"

# Whole-message match only, so "yes but remove the naan" is NOT a yes (it is an edit).
AFFIRMATIVES = frozenset(
    {
        "yes",
        "yeah",
        "yep",
        "yes please",
        "confirm order",
        "place order",
        "place the order",
        "confirm",
        "place it",
        "go ahead",
        "haan",
        "haan ji",
        "ji haan",
        "ha",
        "haa",
        "han",
        "theek hai",
        "kar do",
        "haan kar do",
        "order kar do",
        "haan order kar do",
        "place kar do",
        # Devanagari
        "हाँ",
        "हां",
        "हाँ जी",
        "हां जी",
        "कर दो",
        "ऑर्डर कर दो",
        "हाँ कर दो",
        "हां कर दो",
    }
)

# Whole-message match too. "nahi, 2 naan" is an edit, not a bare no, so it is NOT matched here.
NEGATIVES = frozenset(
    {
        "no",
        "nope",
        "cancel",
        "stop",
        "don't",
        "dont",
        "nahi",
        "nahin",
        "na",
        "ruko",
        "ruk jao",
        "mat karo",
        "abhi nahi",
        "rehne do",
        "रुको",
        "नहीं",
        "मत करो",
        "रहने दो",
    }
)

# Punctuation/emoji around the phrase. The Devanagari block is kept: its vowel signs and
# chandrabindu (the mark in हाँ) are not \w, and stripping them would turn हाँ into हा.
_EDGE = re.compile(r"^[^\wऀ-ॿ]+|[^\wऀ-ॿ]+$|^_+|_+$")


@dataclass(frozen=True)
class GateDecision:
    allowed: bool
    reason: str  # "ok" or why it was blocked (goes into the guardrail event)
    high_value_ack: bool = False  # True only when the user confirmed the amount (D40)
    needs_amount: int | None = None  # set when a yes was given but the amount is missing/wrong
    stale: bool = False  # the user says yes now, but answered this preview with something else

    @property
    def error_code(self) -> str | None:
        return None if self.allowed else AWAITING


def _normal(text: str) -> str:
    return " ".join(_EDGE.sub("", text.casefold()).split())


def is_affirmative(text: str) -> bool:
    return _normal(text) in AFFIRMATIVES


def is_negative(text: str) -> bool:
    """A bare no (English or Hinglish). It never places anything; the agent uses it to
    answer without a model call. A no with an edit ("nahi, 2 naan") is not a bare no."""
    return _normal(text) in NEGATIVES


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


_NUMBER = re.compile(r"(?:₹|rs\.?|inr)?\s*(\d[\d,]*(?:\.\d+)?)", re.IGNORECASE)


def _required_amount(rows_after_preview: list[dict], preview_id: str) -> int | None:
    """The total the user must repeat (D40): from the preview_order result stored right after
    the preview row, if that result says requires_high_value_ack. None = no amount needed.

    Not finding or parsing the result returns None, which is safe: the gate then never sets
    high_value_ack, and the server refuses with HIGH_VALUE_ACK_REQUIRED (D9).
    """
    for row in rows_after_preview:
        for b in _blocks(row):
            if b.get("type") != "tool_result" or not isinstance(b.get("content"), str):
                continue
            try:
                p = json.loads(b["content"])
            except ValueError:
                continue
            if (
                isinstance(p, dict)
                and p.get("confirmation_id") == preview_id
                and p.get("requires_high_value_ack")
                and isinstance(p.get("total"), int)
            ):
                return p["total"]
    return None


def _yes_with_amount(text: str, amount: int) -> bool:
    """ "yes ₹2450", "yes 2450", "2,450 yes": an affirmative plus exactly that one amount."""
    numbers = [float(m.group(1).replace(",", "")) for m in _NUMBER.finditer(text)]
    rest = _NUMBER.sub(" ", text)
    return numbers == [float(amount)] and is_affirmative(rest)


def _spent(replies: list[str]) -> GateDecision:
    """An earlier yes already answered this preview. A new "yes" now is stale: preview again."""
    again = is_affirmative(_NUMBER.sub(" ", replies[-1]))
    return GateDecision(False, "that yes was for an earlier message", stale=again)


def check_place_order(
    requested_id: str,
    messages: list[dict],
    button_confirmation_id: str | None = None,
    button_ack: bool = False,
) -> GateDecision:
    """May this place_order request run, and with which high_value_ack?

    messages: the conversation's rows in order, shaped like the messages table
        (id, role, content as a list of blocks, pending_confirmation_id).
    button_confirmation_id: the id carried by a Confirm click that is the user's
        reply to the latest preview (the button counts as the human reply).
    button_ack: the Confirm click's high_value_ack flag.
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
            return GateDecision(True, "ok", high_value_ack=bool(button_ack))
        return GateDecision(False, "Confirm button was for a different preview")
    after = ordered[idx + 1 :]
    amount = _required_amount(after, latest)
    # The first human reply after the preview decides; later ones don't rescue it. The one
    # exception: on a high-value order, a yes with a missing or wrong amount is an attempt, not
    # an answer, so the reply after it is judged.
    replies = [t for t in map(_human_text, after) if t is not None]
    asked_amount = False
    for n, text in enumerate(replies, 1):
        newest = n == len(replies)
        if amount is not None:
            if _yes_with_amount(text, amount):
                if newest:
                    return GateDecision(True, "ok", high_value_ack=True)
                return _spent(replies)
            if is_affirmative(_NUMBER.sub(" ", text)):
                asked_amount = True
                continue
        elif is_affirmative(text):
            if newest:
                return GateDecision(True, "ok")
            return _spent(replies)
        break
    else:
        if asked_amount:
            return GateDecision(
                False,
                f"this order needs the amount confirmed: yes plus ₹{amount}",
                needs_amount=amount,
            )
        return GateDecision(False, "user has not replied since the preview")
    return GateDecision(
        False,
        "user's reply is not an explicit yes",
        stale=is_affirmative(_NUMBER.sub(" ", replies[-1])),
    )
