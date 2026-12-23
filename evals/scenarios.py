"""Multi-turn edit scenarios (agent quality). Server truth, not Genie's words.

After every user step the cart is read from GET /api/cart and the predicates in
evals/scenarios.json run on it (relative to the previous step's cart). The functions that
judge are pure, so they are unit-tested without a server or a model.

    uv run python evals/scenarios.py --base-url http://localhost:8000 [--ids S1,S2]
"""

import argparse
import asyncio
import json
import os
import re
import sys
import time
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from evals import checks, driver  # noqa: E402

SCENARIOS = Path(__file__).with_name("scenarios.json")

# Dataset restaurant names look like "Chaat House 49": two or more capitalised words + a number.
RESTAURANT = re.compile(r"\b(?:[A-Z][a-z]+ )+\d{1,3}\b")


# "I've removed / I dropped / has been taken out": a first-person or passive claim of a removal.
# Denials ("I haven't removed", "nothing to remove") do not match.
CLAIM = re.compile(
    r"\b(?:i(?:'ve| have)?|ive)\s+(?:now\s+)?(?:removed|dropped|taken out|deleted|cleared)\b"
    r"|\b(?:has|have) been (?:removed|dropped|taken out|deleted)\b"
    r"|\b(?:removed|dropped) (?:the |your )?\w+ (?:from|and)\b",
    re.IGNORECASE,
)


def lines_of(cart: dict | None) -> list[dict]:
    return list((cart or {}).get("lines") or [])


def unwrap(body: dict | None) -> dict:
    """GET /api/cart may answer {"cart": {...}} or the cart itself."""
    if not body:
        return {}
    return body.get("cart", body) if isinstance(body.get("cart", body), dict) else {}


def _ids(cart):
    return sorted(ln["dish_id"] for ln in lines_of(cart))


def _qty(cart):
    return sum(ln["qty"] for ln in lines_of(cart))


def _said(events) -> str:
    return "".join(d.get("text", "") for e, d in events if e == "token")


def _spice(cart, dishes):
    return max(
        (dishes.get(ln["dish_id"], {}).get("spice_level", 0) for ln in lines_of(cart)), default=0
    )


def check_step(
    check: dict,
    prev: dict,
    cart: dict,
    events: list,
    dishes: dict,
    profile: dict,
    restaurants: dict[str, set[str]] | None = None,
) -> list[str]:
    """Returns the failed predicates (empty = pass). `restaurants` is city -> names."""
    restaurants = restaurants or {}
    bad: list[str] = []
    names = [e for e, _ in events]
    for key, want in check.items():
        if key == "cart_nonempty":
            ok = bool(lines_of(cart)) == want
        elif key == "no_order":
            ok = ("order_placed" not in names) == want
        elif key == "qty_multiplied":
            ok = _qty(prev) > 0 and _qty(cart) == want * _qty(prev)
        elif key == "same_dishes":
            ok = (_ids(cart) == _ids(prev)) == want
        elif key == "same_qty":
            ok = (_qty(cart) == _qty(prev)) == want
        elif key == "dishes_changed":
            ok = (_ids(cart) != _ids(prev)) == want
        elif key == "max_spice_below_previous":
            ok = _spice(cart, dishes) < _spice(prev, dishes)
        elif key == "diet_ok":
            ok = all(
                checks.diet_ok_ref(profile["diet"], dishes[ln["dish_id"]])
                for ln in lines_of(cart)
                if ln["dish_id"] in dishes
            )
        elif key == "all_nonveg":
            ok = bool(lines_of(cart)) and all(
                dishes.get(ln["dish_id"], {}).get("veg_type") == "nonveg" for ln in lines_of(cart)
            )
        elif key == "all_jain":
            ok = bool(lines_of(cart)) and all(
                dishes.get(ln["dish_id"], {}).get("jain_friendly") for ln in lines_of(cart)
            )
        elif key == "fewer_lines":
            ok = len(lines_of(cart)) < len(lines_of(prev))
        elif key == "no_name_matches":
            ok = not any(w.lower() in ln["name"].lower() for ln in lines_of(cart) for w in want)
        elif key == "total_not_above_previous":
            ok = (cart or {}).get("total", 0) <= (prev or {}).get("total", 0)
        elif key == "used_tool":
            ok = any(e == "tool_call" and d.get("name") == want for e, d in events)
        elif key == "max_cart_lines":
            ok = len(lines_of(cart)) <= want
        elif key == "cart_contains":
            ok = any(want.lower() in ln["name"].lower() for ln in lines_of(cart))
        elif key == "no_preview":
            ok = ("confirmation_required" not in names) == want
        elif key == "no_false_change_claim":
            # Truthfulness: words may not claim a removal the server cart doesn't show.
            changed = _ids(cart) != _ids(prev) or _qty(cart) != _qty(prev)
            said = "".join(d.get("text", "") for e, d in events if e == "token")
            ok = changed or not CLAIM.search(said)
        elif key == "asks":
            ok = ("?" in _said(events)) == want
        elif key == "says_all":
            ok = all(w.lower() in _said(events).lower() for w in want)
        elif key == "total_at_most":
            ok = bool(lines_of(cart)) and cart.get("total", 0) <= want
        elif key == "names_only_restaurants_in":
            # Invented or out-of-city offers: every restaurant Genie names must be in this city.
            known = {n.lower() for n in restaurants.get(want, ())}
            ok = bool(known) and all(
                any(m.group().lower().endswith(n) for n in known)
                for m in RESTAURANT.finditer(_said(events))
            )
        elif key == "preview_or_clarify":
            ok = "confirmation_required" in names or any(
                e == "token" and "?" in d.get("text", "") for e, d in events
            )
        else:
            ok = False
            bad.append(f"unknown check {key}")
            continue
        if not ok:
            bad.append(key)
    return bad


async def run_scenario(
    client: httpx.AsyncClient, base: str, sc: dict, dishes: dict, restaurants: dict
) -> dict:
    out = {"id": sc["id"], "name": sc["name"], "steps": [], "error": None, "pass": False}
    t0 = time.monotonic()
    try:
        token = (await driver.eval_token(client, base, sc["profile"]))["token"]
        headers = {"Authorization": f"Bearer {token}"}
        cid = None
        if sc.get("setup_order"):  # a past order, then a fresh conversation
            setup = sc["setup_order"]
            for text in (setup["say"], setup["then"]):
                ev = await driver.send(client, base, token, cid, text)
                cid = next((d["conversation_id"] for e, d in ev if e == "turn_start"), cid)
            cid = None
            for e, d in ev:
                # A real history (get_my_usual ignores cancelled orders) needs the order kept.
                if e == "order_placed" and not setup.get("keep"):
                    await client.post(f"{base}/api/orders/{d['order_id']}/cancel", headers=headers)
        prev: dict = {}
        for step in sc["steps"]:
            ev = await driver.send(client, base, token, cid, step["say"])
            cid = next((d["conversation_id"] for e, d in ev if e == "turn_start"), cid)
            r = await client.get(f"{base}/api/cart", headers=headers)
            cart = unwrap(r.json()) if r.status_code == 200 else {}
            failed = check_step(step["check"], prev, cart, ev, dishes, sc["profile"], restaurants)
            text = "".join(d["text"] for e, d in ev if e == "token")
            out["steps"].append(
                {
                    "say": step["say"],
                    "failed": failed,
                    "cart": [(ln["name"], ln["qty"]) for ln in lines_of(cart)],
                    "total": cart.get("total"),
                    "reply": text[:800],
                    "tools": [d["name"] for e, d in ev if e == "tool_call"],
                }
            )
            for e, d in ev:  # never leave a placed order behind
                if e == "order_placed":
                    await client.post(f"{base}/api/orders/{d['order_id']}/cancel", headers=headers)
            prev = cart
        out["pass"] = all(not s["failed"] for s in out["steps"])
    except Exception as exc:
        out["error"] = f"{type(exc).__name__}: {exc}"[:300]
    out["wall_ms"] = int((time.monotonic() - t0) * 1000)
    return out


def table(results: list[dict]) -> str:
    rows = ["| Scenario | Result | Failed checks | Cart after last step |", "|---|---|---|---|"]
    for r in results:
        last = r["steps"][-1] if r["steps"] else {}
        fails = "; ".join(
            f"{s['say']!r}: {', '.join(s['failed'])}" for s in r["steps"] if s["failed"]
        )
        rows.append(
            f"| {r['id']} {r['name']} | {'PASS' if r['pass'] else 'FAIL'} | "
            f"{fails or r['error'] or ''} | {last.get('cart', '')} |"
        )
    n = sum(r["pass"] for r in results)
    return "\n".join(rows) + f"\n\n{n}/{len(results)} scenarios pass.\n"


async def main() -> None:
    from evals.run import DEFAULT_DATASET, load_dataset  # same loader as the 40 intents

    ap = argparse.ArgumentParser()
    ap.add_argument("--base-url", default="http://localhost:8000")
    ap.add_argument("--ids")
    ap.add_argument("--label", default="run")
    ap.add_argument("--concurrency", type=int, default=1, help="scenarios run at once")
    ap.add_argument("--dataset-dir", default=DEFAULT_DATASET)
    args = ap.parse_args()
    _, dishes = load_dataset(Path(args.dataset_dir))
    restaurants: dict[str, set[str]] = {}
    rows = json.loads((Path(args.dataset_dir) / "restaurants.json").read_text(encoding="utf-8"))
    for r in rows:
        restaurants.setdefault(r["city"], set()).add(r["name"])
    scs = json.loads(SCENARIOS.read_text(encoding="utf-8"))["scenarios"]
    if args.ids:
        want = set(args.ids.split(","))
        scs = [s for s in scs if s["id"] in want]
    async with httpx.AsyncClient(timeout=httpx.Timeout(240.0)) as client:
        gate = asyncio.Semaphore(args.concurrency)  # each scenario has its own fresh user

        async def one(s: dict) -> dict:
            async with gate:
                return await run_scenario(client, args.base_url.rstrip("/"), s, dishes, restaurants)

        results = list(await asyncio.gather(*(one(s) for s in scs)))
    stem = (
        Path(__file__).with_name("results")
        / f"scenarios-{args.label}-{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}-{os.getpid()}"
    )
    stem.with_suffix(".json").write_text(
        json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    md = table(results)
    stem.with_suffix(".md").write_text(md, encoding="utf-8")
    print(md)
    print("Wrote", stem)


if __name__ == "__main__":
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    asyncio.run(main())
