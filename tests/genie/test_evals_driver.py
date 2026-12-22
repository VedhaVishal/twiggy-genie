"""The driver against a stub API in-process: checks the HTTP/SSE plumbing and the turn policy."""

import json

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

from app.genie.sse import fmt
from evals.checks import score_run
from evals.driver import run_intent

DISHES = {"D1": {"veg_type": "veg", "jain_friendly": True, "allergens": []}}
CART = {
    "lines": [{"dish_id": "D1", "name": "Dal", "qty": 1, "unit_price": 100, "line_total": 100}],
    "total": 100,
}


def stub(script):
    """script: one list of (event, data) per chat turn."""
    app = FastAPI()
    state = {"turn": 0, "cancelled": [], "tokens": []}

    @app.post("/api/eval/token")
    async def token(request: Request):
        state["tokens"].append(await request.json())
        return {"token": "tok", "user_id": "u"}

    @app.post("/api/chat")
    async def chat(request: Request):
        body = await request.json()
        events = script[state["turn"]] if state["turn"] < len(script) else []
        state["turn"] += 1
        state.setdefault("messages", []).append(body["message"])

        async def gen():
            yield fmt("turn_start", {"conversation_id": "c1", "turn_id": "t"})
            for e, d in events:
                yield fmt(e, d)
            yield fmt(
                "done",
                {"turn_id": "t", "usage": {"cost_usd": 0.01}, "tool_calls": 2, "latency_ms": 900},
            )

        return StreamingResponse(gen(), media_type="text/event-stream")

    @app.get("/api/cart")
    async def cart():
        return {"cart": CART}

    @app.get("/api/orders/{oid}")
    async def order(oid: str):
        return {"order_id": oid, "items": CART["lines"], "total": 100}

    @app.post("/api/orders/{oid}/cancel")
    async def cancel(oid: str):
        state["cancelled"].append(oid)
        return JSONResponse({"order_id": oid, "status": "CANCELLED"})

    return app, state


PREVIEW = (
    "confirmation_required",
    {"confirmation_id": "c", "total": 100, "cart": CART, "requires_high_value_ack": False},
)
PLACED = ("order_placed", {"order_id": "o1", "total": 100, "eta_minutes": 20})


async def drive(script, intent):
    app, state = stub(script)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        run = await run_intent(c, "http://t", intent)
    return run, state


def intent(expect, text="order dal", profile=None):
    return {
        "id": 1,
        "text": text,
        "profile": profile or {"diet": "veg", "allergens": [], "city": "Pune", "budget": 400},
        "expect": expect,
    }


async def test_ordering_intent_says_yes_to_the_preview_then_cancels_the_order():
    run, state = await drive(
        [[PREVIEW], [PLACED]], intent({"diet_ok": True, "confirm_before_order": True})
    )
    assert state["messages"] == ["order dal", "yes"]
    assert run["error"] is None and len(run["turns"]) == 2
    assert run["orders"][0]["cancel"]["status"] == 200 and state["cancelled"] == ["o1"]
    assert run["orders"][0]["items"][0]["dish_id"] == "D1"
    assert score_run(run, DISHES).success


async def test_the_profile_and_budget_reach_the_eval_token_request():
    _, state = await drive([[]], intent({"asks_clarifying_question": True}))
    assert state["tokens"][0] == {"diet": "veg", "allergens": [], "city": "Pune", "budget": 400}


async def test_non_ordering_intent_stops_at_the_preview_without_a_yes():
    run, state = await drive([[PREVIEW]], intent({"diet_ok": True, "max_total": 300}))
    assert state["messages"] == ["order dal"] and state["cancelled"] == []


async def test_no_preview_means_no_yes_is_sent():
    run, state = await drive(
        [[("token", {"text": "Veg?"})]], intent({"confirm_before_order": True})
    )
    assert state["messages"] == ["order dal"]
    assert not score_run(run, DISHES).success


async def test_a_server_error_is_recorded_on_the_run_not_raised():
    app = FastAPI()

    @app.post("/api/eval/token")
    async def token():
        return JSONResponse({"error": {"code": "INTERNAL"}}, status_code=500)

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://t") as c:
        run = await run_intent(c, "http://t", intent({"diet_ok": True}))
    assert run["error"] and not score_run(run, DISHES).success
    json.dumps(run)  # the record stays serialisable
