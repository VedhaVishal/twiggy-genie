from app.genie.sse import fmt, order_events


def test_fmt_is_one_frame_with_one_data_line():
    out = fmt("token", {"text": "line1\nline2 ₹5"})
    assert out == 'event: token\ndata: {"text": "line1\\nline2 ₹5"}\n\n'
    assert out.count("\n") == 3  # the data line holds no raw newline


def script(*statuses):
    items = list(statuses)

    async def track():
        s = items.pop(0) if len(items) > 1 else items[0]
        return {"order_id": "o1", "status": s, "eta_remaining_minutes": 5}

    return track


async def no_sleep(_):
    return None


async def test_emits_only_on_change_and_closes_at_terminal():
    track = script("PLACED", "PLACED", "ACCEPTED", "DELIVERED")
    ev = [e async for e in order_events(track, sleep=no_sleep)]
    assert [d["status"] for _, d in ev] == ["PLACED", "ACCEPTED", "DELIVERED"]
    assert all(n == "order_status" for n, _ in ev)


async def test_closes_after_the_time_limit_so_the_browser_reopens():
    ticks = iter(range(0, 1000, 10))
    track = script("PREPARING")
    ev = [e async for e in order_events(track, max_s=25, sleep=no_sleep, clock=lambda: next(ticks))]
    assert [d["status"] for _, d in ev] == ["PREPARING"]


async def test_cancelled_is_terminal():
    ev = [e async for e in order_events(script("CANCELLED"), sleep=no_sleep)]
    assert len(ev) == 1
