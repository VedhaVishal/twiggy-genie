import json

import pytest

from app.genie.gate import AWAITING, check_place_order, is_affirmative, is_negative

P = "cnf_1"


def assistant(i):
    return {"id": i, "role": "assistant", "content": [{"type": "text", "text": "ok"}]}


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
        "haan ji",
        "Haan!",
        "ji haan",
        "kar do",
        "order kar do",
        "haan order kar do",
        "हाँ",
        "हां जी",
        "कर दो",
    ],
)
def test_hinglish_affirmatives(text):
    assert is_affirmative(text)


@pytest.mark.parametrize(
    "text", ["nahi", "Nahi!", "ruko", "mat karo", "abhi nahi", "रुको", "नहीं", "no", "cancel"]
)
def test_negatives_are_negative_and_never_a_yes(text):
    assert is_negative(text) and not is_affirmative(text)


@pytest.mark.parametrize(
    "text",
    [
        "nahi, 2 naan kar do",
        "haan lekin naan hata do",
        "ruko, paneer badlo",
        "haan nahi",
        "kar do nahi",
    ],
)
def test_hinglish_edits_and_mixed_replies_are_neither(text):
    assert not is_affirmative(text) and not is_negative(text)


def test_haan_with_the_amount_passes_the_high_value_gate_but_plain_haan_does_not():
    rows = high_preview(1)
    ok = check_place_order(P, [*rows, user(3, "haan ₹2450")])
    assert ok.allowed and ok.high_value_ack
    ok2 = check_place_order(P, [*rows, user(3, "haan ji 2450")])
    assert ok2.allowed and ok2.high_value_ack
    plain = check_place_order(P, [*rows, user(3, "haan ji")])
    assert not plain.allowed and plain.needs_amount == 2450
    wrong = check_place_order(P, [*rows, user(3, "haan 2540")])
    assert not wrong.allowed and wrong.needs_amount == 2450
    no = check_place_order(P, [*rows, user(3, "nahi ₹2450")])
    assert not no.allowed and no.needs_amount is None


def test_nahi_ruko_mat_karo_never_place_an_order():
    for text in ("nahi", "ruko", "mat karo"):
        assert not check_place_order(P, [preview(1), user(2, text)]).allowed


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


def high_preview(i, cid=P, total=2450):
    """A preview row plus its stored preview_order result, as the agent writes them."""
    result = {"confirmation_id": cid, "total": total, "requires_high_value_ack": True}
    return [
        preview(i, cid),
        {
            "id": i + 1,
            "role": "user",
            "content": [{"type": "tool_result", "tool_use_id": "t", "content": json.dumps(result)}],
        },
    ]


@pytest.mark.parametrize(
    "reply", ["yes ₹2450", "yes 2450", "2,450 yes", "Yes, Rs. 2,450!", "haan ji 2450"]
)
def test_high_value_yes_with_the_amount_allows_and_sets_the_ack(reply):
    d = check_place_order(P, [*high_preview(1), user(3, reply)])
    assert d.allowed and d.high_value_ack


@pytest.mark.parametrize("reply", ["yes", "Yes!", "confirm"])
def test_high_value_plain_yes_is_blocked_and_asks_for_the_amount(reply):
    d = check_place_order(P, [*high_preview(1), user(3, reply)])
    assert not d.allowed and d.error_code == AWAITING and d.needs_amount == 2450


@pytest.mark.parametrize("reply", ["yes 2540", "yes 245"])
def test_high_value_yes_with_a_wrong_amount_asks_for_the_right_one(reply):
    d = check_place_order(P, [*high_preview(1), user(3, reply)])
    assert not d.allowed and d.needs_amount == 2450


@pytest.mark.parametrize("reply", ["make it 2", "no 2450", "add 3 naan"])
def test_high_value_edits_with_numbers_are_not_mistaken_for_a_yes(reply):
    d = check_place_order(P, [*high_preview(1), user(3, reply)])
    assert not d.allowed and d.needs_amount is None


@pytest.mark.parametrize("reply", ["yes 2540", "yes 245", "yes 2450 and 100", "2450", "no 2450"])
def test_high_value_wrong_amount_or_no_yes_is_blocked(reply):
    assert not check_place_order(P, [*high_preview(1), user(3, reply)]).allowed


def test_high_value_button_with_ack_allows():
    d = check_place_order(P, high_preview(1), button_confirmation_id=P, button_ack=True)
    assert d.allowed and d.high_value_ack


def test_plain_yes_never_sets_the_ack_on_a_normal_preview():
    d = check_place_order(P, [preview(1), user(2, "yes")])
    assert d.allowed and not d.high_value_ack


def test_amount_for_an_older_preview_does_not_count():
    msgs = [*high_preview(1, "cnf_old", 2450), preview(3, "cnf_new"), user(4, "yes 2450")]
    assert not check_place_order("cnf_new", msgs).allowed


def test_button_for_other_preview_blocked():
    d = check_place_order(P, [preview(1)], button_confirmation_id="cnf_old")
    assert not d.allowed and d.error_code == AWAITING


def test_no_preview_blocked():
    assert not check_place_order(P, [user(1, "yes")]).allowed


def test_stale_or_invented_id_blocked():
    assert not check_place_order("cnf_old", [preview(1), user(2, "yes")]).allowed


def test_high_value_yes_then_yes_with_the_amount_is_allowed():
    d = check_place_order(P, [*high_preview(1), user(3, "yes"), user(4, "yes 2450")])
    assert d.allowed and d.high_value_ack


def test_high_value_a_no_between_still_blocks():
    rows = [*high_preview(1), user(3, "yes"), user(4, "no"), user(5, "yes 2450")]
    assert not check_place_order(P, rows).allowed


def test_a_question_then_yes_is_blocked_but_marked_stale():
    d = check_place_order(P, [preview(1), user(2, "is it spicy?"), user(3, "yes")])
    assert not d.allowed and d.stale
    assert not check_place_order(P, [preview(1), user(2, "is it spicy?")]).stale


@pytest.mark.parametrize("text", ["yes please", "Yep", "place the order"])
def test_common_yes_phrases(text):
    assert is_affirmative(text)


@pytest.mark.parametrize("text", ["ok", "sure"])
def test_acknowledgements_are_not_a_yes(text):
    assert not is_affirmative(text)


# --- D89: a yes is spent once ---------------------------------------------------------------


@pytest.mark.parametrize("later", ["Something spicy", "Something under ₹250", "no", "what's on"])
def test_a_later_message_cannot_ride_on_an_old_yes(later):
    rows = [preview(1), user(2, "yes"), assistant(3), user(4, later)]
    assert not check_place_order(P, rows).allowed


def test_a_later_message_cannot_ride_on_an_old_yes_with_the_amount():
    rows = [*high_preview(1), user(3, "yes ₹2450"), assistant(4), user(5, "something spicy")]
    assert not check_place_order(P, rows).allowed


def test_a_second_yes_is_not_a_second_order_but_asks_for_a_new_preview():
    d = check_place_order(P, [preview(1), user(2, "yes"), assistant(3), user(4, "yes")])
    assert not d.allowed and d.stale
