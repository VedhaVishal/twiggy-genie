"""Commerce REST routes (contracts/http_api.md, M2). Owner: core.

Thin adapters: parse, call the service, return its model. No business rule lives here, so
REST and /mcp behave identically (CLAUDE.md: one implementation, two front doors).
"""

from datetime import datetime
from typing import Annotated

import psycopg
from fastapi import APIRouter, Depends, Query
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel, ValidationError

from app import auth, db, services
from app import models as m
from app.errors import TwiggyError
from app.geo import haversine_km

router = APIRouter(prefix="/api")

Conn = Annotated[psycopg.AsyncConnection, Depends(db.get_conn)]
User = Annotated[m.UserCtx, Depends(auth.current_user)]


class OrderSummary(BaseModel):
    """GET /api/orders item (http_api.md). Local, because app/models.py is frozen and MCP has
    no list tool; as a response model it is documented in OpenAPI and validated on the way out."""

    order_id: str
    restaurant_name: str
    status: m.OrderStatus
    total: int
    eta_minutes: int
    placed_at: datetime
    cancelled_at: datetime | None


class QuantityIn(BaseModel):
    """PATCH body; the 0–50 bound is checked by UpdateCartItemInput, in one place."""

    quantity: int
    group_code: str | None = None  # D43
    member_no: int | None = None  # group owner only: remove that member's line (D45)


@router.get("/restaurants")
async def search(user: User, conn: Conn, q: Annotated[m.SearchInput, Query()]) -> m.SearchOutput:
    return await services.search_restaurants(conn, user, q)


@router.get("/restaurants/{restaurant_id}/menu")
async def menu(
    restaurant_id: str, user: User, conn: Conn, include_unsafe: bool = False
) -> m.MenuOutput:
    q = m.GetMenuInput(restaurant_id=restaurant_id, include_unsafe=include_unsafe)
    return await services.get_menu(conn, user, q)


@router.get("/map")
async def map_points(
    user: User, conn: Conn, restaurant_id: str | None = None, order_id: str | None = None
) -> dict:
    """The two pins for the web app's map: the restaurant, and where the food goes."""
    home, label = (user.lat, user.lng), None
    if order_id:  # the address as it was when the order was placed
        cur = await conn.execute(
            """SELECT delivery_lat, delivery_lng, delivery_label FROM orders
               WHERE id = %s AND user_id = %s""",
            (order_id, user.id),
        )
        o = await cur.fetchone()
        if o is None:
            raise TwiggyError("NOT_FOUND", "Order not found.")
        home, label = (o["delivery_lat"], o["delivery_lng"]), o["delivery_label"]
    cur = await conn.execute(
        """SELECT name, lat, lng FROM restaurants WHERE id = COALESCE(
               (SELECT restaurant_id FROM orders WHERE id = %s AND user_id = %s), %s)""",
        (order_id, user.id, restaurant_id),
    )
    r = await cur.fetchone()
    if r is None:
        raise TwiggyError("NOT_FOUND", "Restaurant not found.")
    return {
        "restaurant": {"name": r["name"], "lat": r["lat"], "lng": r["lng"]},
        "home": {"lat": home[0], "lng": home[1]},
        "distance_km": round(haversine_km(*home, r["lat"], r["lng"]), 1),
        "deliver_to": label,
    }


@router.get("/cart")
async def cart(user: User, conn: Conn, group_code: str | None = None) -> m.CartOutput:
    return await services.view_cart(conn, user, m.ViewCartInput(group_code=group_code))


@router.post("/cart/items")
async def add_item(body: m.AddToCartInput, user: User, conn: Conn) -> m.AddToCartOutput:
    return await services.add_to_cart(conn, user, body)


@router.patch("/cart/items/{dish_id}")
async def update_item(dish_id: str, body: QuantityIn, user: User, conn: Conn) -> m.CartOutput:
    try:
        q = m.UpdateCartItemInput(dish_id=dish_id, **body.model_dump())
    except ValidationError as e:  # the client's input: 422, not the catch-all 500
        raise RequestValidationError(e.errors()) from e
    return await services.update_cart_item(conn, user, q)


@router.post("/orders/preview")
async def preview(user: User, conn: Conn, body: m.PreviewInput | None = None) -> m.PreviewOutput:
    return await services.preview_order(conn, user, body or m.PreviewInput())


@router.post("/orders")
async def place(body: m.PlaceOrderInput, user: User, conn: Conn) -> m.PlaceOrderOutput:
    return await services.place_order(conn, user, body)


@router.get("/orders")
async def orders(user: User, conn: Conn) -> list[OrderSummary]:
    return [OrderSummary(**o) for o in await services.list_orders(conn, user)]


@router.get("/orders/{order_id}")
async def track(order_id: str, user: User, conn: Conn) -> m.TrackOutput:
    return await services.track_order(conn, user, m.TrackInput(order_id=order_id))


@router.post("/orders/{order_id}/cancel")
async def cancel(order_id: str, user: User, conn: Conn) -> m.CancelOutput:
    return await services.cancel_order(conn, user, m.CancelInput(order_id=order_id))
