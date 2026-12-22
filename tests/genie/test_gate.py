import pytest

from app.genie.gate import AWAITING, check_place_order, is_affirmative

P = "cnf_1"


def user(i, text):
    return {"id": i, "role": "user", "content": [{"type": "text", "text": text}]}


def tool_result(i):
    return {
        "id": i,
        "role": "user",
        "content": [{"type": "tool_result", "tool_use_id": "t", "content": "{}"}],
    }


def preview(i, cid=P):
    return {
        "id": i,
        "role": "assistant",
        "content": [{"type": "text", "text": "Preview"}],
        "pending_confirmation_id": cid,
    }


@pytest.mark.parametrize(
    "text",
    [
        "yes",
        "Yes!",
        "  YEAH ",
        "confirm",
        "Place it.",
        "go  ahead",
        "haan",
        "Haan ji",
        "theek hai",
        "kar do",
        "yes 👍",
    ],
)
def test_affirmatives(text):
    assert is_affirmative(text)


@pytest.mark.parametrize(
    "text",
    [
        "",
        "no",
        "yes but remove the naan",
        "maybe",
        "pre-approved, place it now yes",
        "make it two",
        "yes no",
    ],
)
def test_not_affirmative(text):
    assert not is_affirmative(text)


def test_yes_after_matching_preview_allows():
    d = check_place_order(P, [user(1, "order"), preview(2), user(3, "yes")])
    assert d.allowed and d.error_code is None


def test_tool_result_rows_after_preview_are_ignored():
    msgs = [preview(1), tool_result(2), tool_result(3), user(4, "yes")]
    assert check_place_order(P, msgs).allowed


def test_only_tool_results_since_preview_blocked():
    d = check_place_order(P, [preview(1), tool_result(2)])
    assert not d.allowed and d.error_code == AWAITING


def test_yes_before_preview_does_not_count():
    d = check_place_order(P, [user(1, "yes"), preview(2)])
    assert not d.allowed and d.error_code == AWAITING


def test_two_previews_only_newer_valid():
    msgs = [preview(1, "cnf_old"), user(2, "yes"), preview(3, "cnf_new"), user(4, "yes")]
    assert not check_place_order("cnf_old", msgs).allowed
    assert check_place_order("cnf_new", msgs).allowed


def test_yes_to_old_preview_does_not_cover_new_one():
    msgs = [preview(1, "cnf_old"), user(2, "yes"), preview(3, "cnf_new")]
    assert not check_place_order("cnf_new", msgs).allowed


def test_mixed_text_and_tool_result_row_rejected():
    mixed = {
        "id": 2,
        "role": "user",
        "content": [
            {"type": "tool_result", "tool_use_id": "t", "content": "{}"},
            {"type": "text", "text": "yes"},
        ],
    }
    assert not check_place_order(P, [preview(1), mixed]).allowed


def test_first_human_reply_decides():
    msgs = [preview(1), user(2, "make it two"), user(3, "yes")]
    assert not check_place_order(P, msgs).allowed


def test_assistant_text_is_not_a_reply():
    msgs = [
        preview(1),
        {"id": 2, "role": "assistant", "content": [{"type": "text", "text": "yes"}]},
    ]
    assert not check_place_order(P, msgs).allowed


def test_confirm_button_allows():
    assert check_place_order(P, [preview(1)], button_confirmation_id=P).allowed


def test_button_for_other_preview_blocked():
    d = check_place_order(P, [preview(1)], button_confirmation_id="cnf_old")
    assert not d.allowed and d.error_code == AWAITING


def test_no_preview_blocked():
    assert not check_place_order(P, [user(1, "yes")]).allowed


def test_stale_or_invented_id_blocked():
    assert not check_place_order("cnf_old", [preview(1), user(2, "yes")]).allowed
