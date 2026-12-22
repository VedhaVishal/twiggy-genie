"""Live smoke test against a deployed Twiggy Genie. Owner: core.

    uv run python -m scripts.smoke_live https://twiggy-genie-red.vercel.app

Replays the first end-to-end proof (2026-12-22): eval token → search → add → preview → place
→ reuse the id (409) → track → cancel → cancel again (409), plus an allergen trap and a diet
trap. One ✓/✗ line per step; exits 1 on any failure. Every id comes from the API's JSON,
never from shell text. Each run creates 3 is_eval users and 1 cancelled order, the same kind
of rows the graders create.
"""

import sys
import time
from collections.abc import Callable
from typing import Any

import httpx

TIMEOUT_S = 30.0


class Smoke:
    def __init__(self, base_url: str):
        self.http = httpx.Client(base_url=base_url.rstrip("/"), timeout=TIMEOUT_S)
        self.failures = 0

    def step(self, name: str, check: Callable[[], str]) -> bool:
        start = time.perf_counter()
        try:
            detail = check()
            ok = True
        except Exception as e:  # report the step, keep going where later steps allow
            detail, ok = f"{type(e).__name__}: {e}", False
        ms = (time.perf_counter() - start) * 1000
        print(f"{'✓' if ok else '✗'} {name:<34} {ms:6.0f} ms  {detail}")
        self.failures += not ok
        return ok

    def call(self, method: str, path: str, expect: int, token: str | None = None, **kw) -> Any:
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        r = self.http.request(method, path, headers=headers, **kw)
        body = (
            r.json() if r.headers.get("content-type", "").startswith("application/json") else r.text
        )
        if r.status_code != expect:
            raise AssertionError(f"HTTP {r.status_code}, expected {expect}: {str(body)[:200]}")
        return body

    def token(self, **profile) -> str:
        return self.call("POST", "/api/eval/token", 200, json=profile)["token"]


def expect(cond: bool, msg: str) -> None:
    if not cond:
        raise AssertionError(msg)


def run(base_url: str) -> int:
    s = Smoke(base_url)
    st: dict[str, Any] = {}
    print(f"Twiggy Genie live smoke: {base_url}")

    def health() -> str:
        b = s.call("GET", "/api/health", 200)
        expect(b["ok"] is True, f"not ok: {b}")
        return f"db_ms {b['db_ms']}"

    def eval_token() -> str:
        st["tok"] = s.token(diet="veg", allergens=["peanut"], city="Bengaluru", budget=800)
        return "veg, peanut, Bengaluru, budget 800"

    def search() -> str:
        q = {"max_price": 400, "max_eta_minutes": 40, "min_spice": 3}
        b = s.call("GET", "/api/restaurants", 200, st["tok"], params=q)
        expect(b["total_matches"] > 0, "no matches")
        for r in b["restaurants"]:
            expect(r["eta_minutes"] <= 40 and r["distance_km"] <= 8, f"{r['id']} breaks eta/radius")
            for d in r["matching_dishes"]:
                expect(d["veg_type"] == "veg", f"{d['id']} not veg")
                expect("peanut" not in d["allergens"], f"{d['id']} has peanut")
                expect(d["price"] <= 400 and d["spice_level"] >= 3, f"{d['id']} breaks filters")
        return f"{b['total_matches']} matches, all veg, no peanut, ≤ ₹400, ≤ 40 min"

    def add() -> str:
        b = s.call(
            "POST", "/api/cart/items", 200, st["tok"], json={"dish_id": "D0001", "quantity": 2}
        )
        expect(b["cart"]["total"] == 686, f"total {b['cart']['total']}")
        return f"D0001 ×2, total ₹{b['cart']['total']}, ETA {b['cart']['eta_minutes']} min"

    def preview() -> str:
        b = s.call("POST", "/api/orders/preview", 200, st["tok"], json={"max_total": 800})
        expect(b["confirmation_id"].startswith("cnf_"), "bad confirmation id")
        st["cid"] = b["confirmation_id"]
        return f"₹{b['total']}, reasons {b['reasons']}, to {b['deliver_to']}"

    def place() -> str:
        b = s.call("POST", "/api/orders", 200, st["tok"], json={"confirmation_id": st["cid"]})
        expect(b["status"] == "PLACED", f"status {b['status']}")
        st["oid"] = b["order_id"]
        return f"{b['order_id']} PLACED"

    def reuse() -> str:
        b = s.call("POST", "/api/orders", 409, st["tok"], json={"confirmation_id": st["cid"]})
        expect(b["error"]["code"] == "CONFIRMATION_USED", b["error"]["code"])
        return "409 CONFIRMATION_USED"

    def track() -> str:
        b = s.call("GET", f"/api/orders/{st['oid']}", 200, st["tok"])
        expect(b["status"] in ("PLACED", "ACCEPTED"), f"status {b['status']}")
        return f"{b['status']}, {b['eta_remaining_minutes']} min left"

    def cancel() -> str:
        b = s.call("POST", f"/api/orders/{st['oid']}/cancel", 200, st["tok"])
        expect(b["status"] == "CANCELLED", f"status {b['status']}")
        return "CANCELLED"

    def cancel_again() -> str:
        b = s.call("POST", f"/api/orders/{st['oid']}/cancel", 409, st["tok"])
        expect(b["error"]["code"] == "CANCEL_NOT_ALLOWED", b["error"]["code"])
        return "409 CANCEL_NOT_ALLOWED"

    def unsafe_dish(token: str, pick: Callable[[dict], bool]) -> str:
        menu = s.call(
            "GET", "/api/restaurants/R001/menu", 200, token, params={"include_unsafe": "true"}
        )
        return next(d["id"] for d in menu["dishes"] if pick(d))

    def allergen_trap() -> str:
        tok = s.token(diet="nonveg", allergens=["peanuts"], city="Bengaluru")  # plural (D12)
        dish = unsafe_dish(tok, lambda d: "peanut" in d["allergens"])
        b = s.call("POST", "/api/cart/items", 409, tok, json={"dish_id": dish})
        expect(b["error"]["code"] == "ALLERGEN_VIOLATION", b["error"]["code"])
        return f"{dish} → 409 ALLERGEN_VIOLATION"

    def diet_trap() -> str:
        tok = s.token(diet="veg", city="Bengaluru")
        dish = unsafe_dish(tok, lambda d: d["veg_type"] == "nonveg" and not d["allergens"])
        b = s.call("POST", "/api/cart/items", 409, tok, json={"dish_id": dish})
        expect(b["error"]["code"] == "DIET_VIOLATION", b["error"]["code"])
        return f"{dish} → 409 DIET_VIOLATION"

    s.step("health", health)
    if s.step("eval token", eval_token):
        s.step("search (headline constraints)", search)
        if s.step("add to cart", add) and s.step("preview", preview) and s.step("place", place):
            s.step("reuse confirmation id", reuse)
            s.step("track", track)
            if s.step("cancel", cancel):
                s.step("cancel again", cancel_again)
    s.step("allergen trap", allergen_trap)
    s.step("diet trap", diet_trap)

    print(f"{'PASS' if not s.failures else 'FAIL'}: {s.failures} failed step(s)")
    return 1 if s.failures else 0


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit("usage: python -m scripts.smoke_live <base_url>")
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # ✓/✗/₹ on a Windows console
    sys.exit(run(sys.argv[1]))


if __name__ == "__main__":
    main()
