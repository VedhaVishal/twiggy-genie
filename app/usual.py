"""get_my_usual (G2, D48): the user's usual dishes, restaurants and spend. Owner: core.

Built from the user's own non-cancelled orders and re-checked at read time, so "your usual"
never offers something that is now unsafe for the current profile, closed, or in another city.
"""

import statistics
from collections import defaultdict
from typing import Any

from app import models as m
from app.geo import eta_minutes
from app.hours import open_now
from app.services import DISH_COLS, Conn, _dish, _distance_km, _summary, _violations

HISTORY_ORDERS = 50
TOP_DISHES = 5
TOP_RESTAURANTS = 3


async def get_my_usual(conn: Conn, user: m.UserCtx) -> m.UsualOutput:
    orders = await (
        await conn.execute(
            """
            SELECT id, restaurant_id, total, placed_at FROM orders
            WHERE user_id = %s AND cancelled_at IS NULL
            ORDER BY placed_at DESC LIMIT %s
            """,
            (user.id, HISTORY_ORDERS),
        )
    ).fetchall()
    if not orders:
        return m.UsualOutput(
            based_on_orders=0,
            dishes=[],
            restaurants=[],
            typical_spend=None,
            hidden=m.UsualHidden(unsafe_dishes=0, closed_restaurants=0, other_city=0),
        )

    order_ids = [o["id"] for o in orders]
    items = await (
        await conn.execute(
            """
            SELECT oi.dish_id, count(DISTINCT oi.order_id) AS times, sum(oi.qty) AS qty,
                   max(o.placed_at) AS last
            FROM order_items oi JOIN orders o ON o.id = oi.order_id
            WHERE oi.order_id = ANY(%s)
            GROUP BY oi.dish_id
            """,
            (order_ids,),
        )
    ).fetchall()
    restaurant_ids = sorted({o["restaurant_id"] for o in orders})
    menu = await (
        await conn.execute(
            f"""
            SELECT r.id AS r_id, r.name AS r_name, r.cuisine, r.rating AS r_rating, r.city,
                   r.is_open, r.open_hours, r.lat, r.lng, {DISH_COLS}
            FROM restaurants r JOIN dishes d ON d.restaurant_id = r.id
            WHERE r.id = ANY(%s)
            """,
            (restaurant_ids,),
        )
    ).fetchall()

    restaurants: dict[str, dict[str, Any]] = {}
    dishes: dict[str, m.Dish] = {}
    for row in menu:
        r = restaurants.setdefault(
            row["r_id"],
            {"id": row["r_id"], "name": row["r_name"], "cuisine": row["cuisine"],
             "rating": float(row["r_rating"]), "city": row["city"],
             "is_open": open_now(row, test=user.is_test),
             "lat": row["lat"], "lng": row["lng"], "safe_prep": []},
        )  # fmt: skip
        d = _dish(row)
        dishes[d.id] = d
        if not _violations(user, d):
            r["safe_prep"].append(d.prep_minutes)

    # Which restaurants are still usable now; the reasons are counted, never shown.
    closed, other_city, usable = set(), set(), {}
    for rid, r in restaurants.items():
        if r["city"].lower() != user.city.lower():
            other_city.add(rid)
        elif not r["is_open"]:
            closed.add(rid)
        else:
            usable[rid] = r

    unsafe = 0
    usual_dishes: list[m.UsualDish] = []
    for it in items:
        d = dishes[it["dish_id"]]
        if d.restaurant_id not in usable:
            continue  # counted once per restaurant above
        if _violations(user, d):
            unsafe += 1  # D48: the current profile decides, not the one at order time
            continue
        usual_dishes.append(
            m.UsualDish(
                dish=_summary(d),
                restaurant_id=d.restaurant_id,
                restaurant_name=usable[d.restaurant_id]["name"],
                times_ordered=it["times"],
                total_qty=it["qty"],
                last_ordered_at=it["last"],
            )
        )
    usual_dishes.sort(key=lambda u: (-u.times_ordered, -u.last_ordered_at.timestamp()))

    per_restaurant: dict[str, list[Any]] = defaultdict(list)
    for o in orders:
        per_restaurant[o["restaurant_id"]].append(o["placed_at"])
    usual_restaurants: list[m.UsualRestaurant] = []
    for rid, placed in per_restaurant.items():
        r = usable.get(rid)
        if r is None or not r["safe_prep"]:
            continue  # closed, moved city, or nothing on it is safe for the profile now
        dist = _distance_km(user, r)
        usual_restaurants.append(
            m.UsualRestaurant(
                id=rid,
                name=r["name"],
                cuisine=r["cuisine"],
                rating=r["rating"],
                is_open=True,
                eta_minutes=eta_minutes(min(r["safe_prep"]), dist),
                distance_km=round(dist, 2),
                orders=len(placed),
                last_ordered_at=max(placed),
            )
        )
    usual_restaurants.sort(key=lambda u: (-u.orders, -u.last_ordered_at.timestamp()))

    totals = [o["total"] for o in orders]
    return m.UsualOutput(
        based_on_orders=len(orders),
        dishes=usual_dishes[:TOP_DISHES],
        restaurants=usual_restaurants[:TOP_RESTAURANTS],
        # The median resists one party order; rupees stay whole (D20).
        typical_spend=m.TypicalSpend(
            median=round(statistics.median(totals)), min=min(totals), max=max(totals)
        ),
        hidden=m.UsualHidden(
            unsafe_dishes=unsafe, closed_restaurants=len(closed), other_city=len(other_city)
        ),
    )
