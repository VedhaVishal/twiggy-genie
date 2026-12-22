from app.genie.policy import clarifying_questions_asked, may_ask_clarifying_question


def user(i, text="something nice"):
    return {"id": i, "role": "user", "content": [{"type": "text", "text": text}]}


def ask(i):
    return {
        "id": i,
        "role": "assistant",
        "content": [{"type": "text", "text": "Veg or non-veg?"}],
        "is_clarifying": True,
    }


def acted(i):
    return {"id": i, "role": "assistant", "content": [{"type": "text", "text": "Here you go"}]}


def preview(i, cid="cnf_1"):
    return {"id": i, "role": "assistant", "content": [], "pending_confirmation_id": cid}


def test_empty_conversation_may_ask():
    assert may_ask_clarifying_question([])


def test_first_question_allowed_second_blocked():
    assert may_ask_clarifying_question([user(1)])
    assert not may_ask_clarifying_question([user(1), ask(2), user(3, "anything")])


def test_non_clarifying_assistant_turns_not_counted():
    assert clarifying_questions_asked([user(1), acted(2), user(3)]) == 0


def test_user_row_flag_not_counted():
    row = {**user(1), "is_clarifying": True}
    assert clarifying_questions_asked([row]) == 0


def test_conversation_without_a_preview_cannot_ask_a_second_time():
    # Known edge (D24): the window only resets at a preview, so a chat that never
    # reaches one stays capped. Acceptable: the fallback is acting, and acting
    # only produces a preview.
    msgs = [user(1), ask(2), user(3), acted(4), user(5, "something else"), acted(6)]
    assert clarifying_questions_asked(msgs) == 1
    assert not may_ask_clarifying_question(msgs)


def test_preview_starts_a_new_request():
    msgs = [user(1), ask(2), user(3), preview(4), user(5, "make it vegan")]
    assert clarifying_questions_asked(msgs) == 0
    assert may_ask_clarifying_question(msgs)


def test_question_after_preview_counts_only_in_new_request():
    msgs = [user(1), ask(2), preview(3), user(4), ask(5), user(6)]
    assert clarifying_questions_asked(msgs) == 1
    assert not may_ask_clarifying_question(msgs)


def test_uses_latest_preview_and_row_order_by_id():
    msgs = [ask(6), preview(1, "a"), user(2), preview(3, "b"), ask(4)]
    assert clarifying_questions_asked(msgs) == 2
