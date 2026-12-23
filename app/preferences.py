"""Likes and dislikes the user has told us about (D67). Soft hints for the model only: diet
and allergens stay the enforced rules. Owner: core."""

import re

import psycopg

from app import models as m
from app.errors import TwiggyError

MAX_ITEMS = 20
# The item ends up in the model's system prompt, so only words get through.
_JUNK = re.compile(r"[^a-z0-9ऀ-ॿ &'-]+")


def clean_item(item: str) -> str:
    return " ".join(_JUNK.sub(" ", item.casefold()).split())[:40]


async def get_preferences(conn: psycopg.AsyncConnection, user_id: str) -> m.PreferenceOutput:
    cur = await conn.execute(
        "SELECT item, sentiment FROM user_preferences WHERE user_id = %s ORDER BY created_at, item",
        (user_id,),
    )
    rows = await cur.fetchall()
    return m.PreferenceOutput(
        likes=[r["item"] for r in rows if r["sentiment"] == "like"],
        dislikes=[r["item"] for r in rows if r["sentiment"] == "dislike"],
    )


async def save_preference(
    conn: psycopg.AsyncConnection, user: m.UserCtx, q: m.SavePreferenceInput
) -> m.PreferenceOutput:
    item = clean_item(q.item)
    if not item:
        raise TwiggyError("VALIDATION", "Name a food or ingredient.", {"field": "item"})
    if q.sentiment == "forget":
        await conn.execute(
            "DELETE FROM user_preferences WHERE user_id = %s AND item = %s", (user.id, item)
        )
    else:
        have = await get_preferences(conn, user.id)
        saved = have.likes + have.dislikes
        if item not in saved and len(saved) >= MAX_ITEMS:
            raise TwiggyError("VALIDATION", f"At most {MAX_ITEMS} likes and dislikes.")
        await conn.execute(
            "INSERT INTO user_preferences (user_id, item, sentiment) VALUES (%s, %s, %s) "
            "ON CONFLICT (user_id, item) DO UPDATE SET sentiment = EXCLUDED.sentiment",
            (user.id, item, q.sentiment),
        )
    return await get_preferences(conn, user.id)


async def recent_orders(conn: psycopg.AsyncConnection, user_id: str, limit: int = 5) -> list[dict]:
    """The last few orders that weren't cancelled, for the model's profile (D70)."""
    cur = await conn.execute(
        "SELECT o.placed_at::date::text AS date, r.name AS restaurant, o.total, "
        "array_agg(i.qty || ' x ' || i.name ORDER BY i.name) AS items "
        "FROM orders o JOIN restaurants r ON r.id = o.restaurant_id "
        "JOIN order_items i ON i.order_id = o.id "
        "WHERE o.user_id = %s AND o.cancelled_at IS NULL "
        "GROUP BY o.id, r.name ORDER BY o.placed_at DESC LIMIT %s",
        (user_id, limit),
    )
    return await cur.fetchall()
