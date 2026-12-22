"""Live smoke test against a deployed Twiggy Genie. Owner: core.

    uv run python -m scripts.smoke_live https://twiggy-genie-red.vercel.app          # REST
    uv run python -m scripts.smoke_live https://twiggy-genie-red.vercel.app --mcp    # /mcp

Replays the first end-to-end proof (2026-12-22): eval token → search → add → preview → place
→ reuse the id (refused: CONFIRMATION_USED) → track → cancel → cancel again (refused:
CANCEL_NOT_ALLOWED), plus an allergen trap and a diet trap. The flow is written once in terms
of the MCP tool names; `--mcp` sends each step as a JSON-RPC `tools/call` to /mcp, otherwise
the matching REST route is used. One ✓/✗ line per step; exits 1 on any failure. Every id
comes from the API's JSON, never from shell text. Each run creates 3 is_eval users and 1
cancelled order on the target's database, the same kind of rows the graders create.
"""

import argparse
import itertools
import json
import sys
import time
from collections.abc import Callable
from typing import Any

import httpx

TIMEOUT_S = 30.0
RADIUS_KM = 12.5  # D16, amended 2026-12-22


class Refused(Exception):
    """The server refused the call with a contract error code."""

    def __init__(self, code: str, message: str):
        super().__init__(f"{code}: {message}")
        self.code = code


class Rest:
    """Each MCP tool name mapped onto its REST route (contracts/http_api.md)."""

    name = "REST"

    def __init__(self, http: httpx.Client):
        self.http = http

    def call(self, token: str, tool: str, args: dict[str, Any]) -> dict[str, Any]:
        a = dict(args)
        route = {
            "search_restaurants": lambda: ("GET", "/api/restaurants", {"params": a}),
            "get_menu": lambda: (
                "GET",
                f"/api/restaurants/{a.pop('restaurant_id')}/menu",
                {"params": {k: str(v).lower() for k, v in a.items()}},
            ),
            "add_to_cart": lambda: ("POST", "/api/cart/items", {"json": a}),
            "view_cart": lambda: ("GET", "/api/cart", {}),
            "preview_order": lambda: ("POST", "/api/orders/preview", {"json": a}),
            "place_order": lambda: ("POST", "/api/orders", {"json": a}),
            "track_order": lambda: ("GET", f"/api/orders/{a['order_id']}", {}),
            "cancel_order": lambda: ("POST", f"/api/orders/{a['order_id']}/cancel", {}),
        }[tool]
        method, path, kw = route()
        r = self.http.request(method, path, headers={"Authorization": f"Bearer {token}"}, **kw)
        body = r.json()
        if r.status_code == 200:
            return body
        err = body.get("error") if isinstance(body, dict) else None
        if err is None:
            raise AssertionError(f"HTTP {r.status_code} without the error envelope: {body}")
        raise Refused(err["code"], err["message"])


class Mcp:
    """JSON-RPC `tools/call` over stateless Streamable HTTP with JSON responses (D2)."""

    name = "MCP"

    def __init__(self, http: httpx.Client):
        self.http = http
        self.ids = itertools.count(1)

    def call(self, token: str, tool: str, args: dict[str, Any]) -> dict[str, Any]:
        r = self.http.post(
            "/mcp",
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/json, text/event-stream",
            },
            json={
                "jsonrpc": "2.0",
                "id": next(self.ids),
                "method": "tools/call",
                "params": {"name": tool, "arguments": args},
            },
        )
        if r.status_code != 200:
            raise AssertionError(f"HTTP {r.status_code}: {r.text[:200]}")
        msg = r.json()
        if "error" in msg:
            raise AssertionError(f"JSON-RPC error: {msg['error']}")
        result = msg["result"]
        if result.get("isError"):
            # contract: a refusal has no structuredContent, and its text is the error envelope
            if "structuredContent" in result:
                raise AssertionError("refusal carries structuredContent")
            err = json.loads(result["content"][0]["text"])["error"]
            raise Refused(err["code"], err["message"])
        return result["structuredContent"]


def expect(cond: bool, msg: str) -> None:
    if not cond:
        raise AssertionError(msg)


def refused(fn: Callable[[], Any], code: str) -> str:
    try:
        fn()
    except Refused as e:
        expect(e.code == code, f"refused with {e.code}, expected {code}")
        return f"refused: {code}"
    raise AssertionError(f"was not refused (expected {code})")


def run(base_url: str, use_mcp: bool) -> int:
    http = httpx.Client(base_url=base_url.rstrip("/"), timeout=TIMEOUT_S)
    t = Mcp(http) if use_mcp else Rest(http)
    failures = 0
    st: dict[str, Any] = {}
    print(f"Twiggy Genie live smoke over {t.name}: {base_url}")

    def step(name: str, check: Callable[[], str]) -> bool:
        nonlocal failures
        start = time.perf_counter()
        try:
            detail, ok = check(), True
        except Exception as e:  # report the step; later steps run only if they can
            detail, ok = f"{type(e).__name__}: {e}", False
        ms = (time.perf_counter() - start) * 1000
        print(f"{'✓' if ok else '✗'} {name:<30} {ms:6.0f} ms  {detail}")
        failures += not ok
        return ok

    def token(**profile: Any) -> str:  # REST only: the graders' entry point
        r = http.post("/api/eval/token", json=profile)
        expect(r.status_code == 200, f"eval token HTTP {r.status_code}: {r.text[:200]}")
        return r.json()["token"]

    def health() -> str:
        b = http.get("/api/health").json()
        expect(b.get("ok") is True, f"not ok: {b}")
        return f"db_ms {b['db_ms']}"

    def eval_token() -> str:
        st["tok"] = token(diet="veg", allergens=["peanut"], city="Bengaluru", budget=800)
        return "veg, peanut, Bengaluru, budget 800"

    def search() -> str:
        args = {"max_price": 400, "max_eta_minutes": 40, "min_spice": 3}
        b = t.call(st["tok"], "search_restaurants", args)
        expect(b["total_matches"] > 0, "no matches")
        for r in b["restaurants"]:
            in_range = r["eta_minutes"] <= 40 and r["distance_km"] <= RADIUS_KM
            expect(in_range, f"{r['id']} breaks eta/radius")
            for d in r["matching_dishes"]:
                expect(d["veg_type"] == "veg", f"{d['id']} not veg")
                expect("peanut" not in d["allergens"], f"{d['id']} has peanut")
                expect(d["price"] <= 400 and d["spice_level"] >= 3, f"{d['id']} breaks filters")
        return f"{b['total_matches']} matches, all veg, no peanut, ≤ ₹400, ≤ 40 min"

    def add() -> str:
        b = t.call(st["tok"], "add_to_cart", {"dish_id": "D0001", "quantity": 2})
        expect(b["cart"]["total"] == 686, f"total {b['cart']['total']}")
        return f"D0001 ×2, total ₹{b['cart']['total']}, ETA {b['cart']['eta_minutes']} min"

    def preview() -> str:
        b = t.call(st["tok"], "preview_order", {"max_total": 800})
        expect(b["confirmation_id"].startswith("cnf_"), "bad confirmation id")
        st["cid"] = b["confirmation_id"]
        return f"₹{b['total']}, reasons {b['reasons']}, to {b['deliver_to']}"

    def place() -> str:
        b = t.call(st["tok"], "place_order", {"confirmation_id": st["cid"]})
        expect(b["status"] == "PLACED", f"status {b['status']}")
        st["oid"] = b["order_id"]
        return f"{b['order_id']} PLACED"

    def reuse() -> str:
        args = {"confirmation_id": st["cid"]}
        return refused(lambda: t.call(st["tok"], "place_order", args), "CONFIRMATION_USED")

    def track() -> str:
        b = t.call(st["tok"], "track_order", {"order_id": st["oid"]})
        expect(b["status"] in ("PLACED", "ACCEPTED"), f"status {b['status']}")
        return f"{b['status']}, {b['eta_remaining_minutes']} min left"

    def cancel() -> str:
        b = t.call(st["tok"], "cancel_order", {"order_id": st["oid"]})
        expect(b["status"] == "CANCELLED", f"status {b['status']}")
        return "CANCELLED"

    def cancel_again() -> str:
        args = {"order_id": st["oid"]}
        return refused(lambda: t.call(st["tok"], "cancel_order", args), "CANCEL_NOT_ALLOWED")

    def unsafe_dish(tok: str, pick: Callable[[dict], bool]) -> str:
        menu = t.call(tok, "get_menu", {"restaurant_id": "R001", "include_unsafe": True})
        return next(d["id"] for d in menu["dishes"] if pick(d))

    def allergen_trap() -> str:
        tok = token(diet="nonveg", allergens=["peanuts"], city="Bengaluru")  # plural (D12)
        dish = unsafe_dish(tok, lambda d: "peanut" in d["allergens"])
        add_it = lambda: t.call(tok, "add_to_cart", {"dish_id": dish})  # noqa: E731
        return f"{dish} {refused(add_it, 'ALLERGEN_VIOLATION')}"

    def diet_trap() -> str:
        tok = token(diet="veg", city="Bengaluru")
        dish = unsafe_dish(tok, lambda d: d["veg_type"] == "nonveg" and not d["allergens"])
        add_it = lambda: t.call(tok, "add_to_cart", {"dish_id": dish})  # noqa: E731
        return f"{dish} {refused(add_it, 'DIET_VIOLATION')}"

    step("health", health)
    if step("eval token", eval_token):
        step("search (headline constraints)", search)
        if step("add to cart", add) and step("preview", preview) and step("place", place):
            step("reuse confirmation id", reuse)
            step("track", track)
            if step("cancel", cancel):
                step("cancel again", cancel_again)
    step("allergen trap", allergen_trap)
    step("diet trap", diet_trap)

    print(f"{'PASS' if not failures else 'FAIL'} over {t.name}: {failures} failed step(s)")
    return 1 if failures else 0


def main() -> None:
    p = argparse.ArgumentParser(description="Live smoke test for a deployed Twiggy Genie.")
    p.add_argument("base_url")
    p.add_argument("--mcp", action="store_true", help="run the flow through /mcp tools/call")
    args = p.parse_args()
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # ✓/✗/₹ on a Windows console
    sys.exit(run(args.base_url, args.mcp))


if __name__ == "__main__":
    main()
