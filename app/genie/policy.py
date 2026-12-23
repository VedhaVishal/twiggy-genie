"""Genie's clarify cap (D24): a pure function, no I/O.

The LLM decides *whether* a request is ambiguous (semantic, so the model's job).
Code decides *how many* questions it may ask (mechanical): at most one per request.
After that, the agent must act on stated defaults and show a preview.

"Per request" = since the latest preview in the conversation, or the whole
conversation if none was shown yet. A preview ends a request: the user has
something concrete to react to, so a later "make it vegan" is a new request.
"""

import re

MAX_CLARIFYING_QUESTIONS = 1


def clarifying_questions_asked(messages: list[dict]) -> int:
    """Count assistant rows flagged is_clarifying in the current request."""
    ordered = sorted(messages, key=lambda r: r["id"])
    start = 0
    for i, row in enumerate(ordered):
        if row.get("pending_confirmation_id"):
            start = i + 1  # keep the last one: the request starts after it
    return sum(
        1 for row in ordered[start:] if row.get("role") == "assistant" and row.get("is_clarifying")
    )


def may_ask_clarifying_question(messages: list[dict]) -> bool:
    return clarifying_questions_asked(messages) < MAX_CLARIFYING_QUESTIONS


ROMAN_HINGLISH = (
    "The user spoke this and the browser wrote it in Devanagari. Reply in Hinglish using Roman "
    "letters, not Devanagari."
)
_DEVANAGARI = re.compile("[\u0900-\u097f]")


def script_note(message: str | None, voice: bool) -> str | None:
    """Speech recognition writes Hinglish in Devanagari; typed Devanagari stays Hindi (D75)."""
    return ROMAN_HINGLISH if voice and _DEVANAGARI.search(message or "") else None
