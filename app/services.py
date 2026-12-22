"""Commerce services: the single implementation behind both REST and MCP. Owner: core.

Every function takes the connection and the token owner. Refusals raise TwiggyError.
Guardrails come from app.guardrails (owner: mcp); until that branch merges, its functions
raise NotImplementedError, so core tests stub them with monkeypatch.
"""

from datetime import datetime

import psycopg

from app import models as m

Conn = psycopg.AsyncConnection


# Catalogue --------------------------------------------------------------------------------


async def search_restaurants(conn: Conn, user: m.UserCtx, q: m.SearchInput) -> m.SearchOutput:
    raise NotImplementedError


async def get_menu(conn: Conn, user: m.UserCtx, q: m.GetMenuInput) -> m.MenuOutput:
    raise NotImplementedError


# Cart -------------------------------------------------------------------------------------


async def view_cart(conn: Conn, user: m.UserCtx) -> m.CartOutput:
    raise NotImplementedError


async def add_to_cart(conn: Conn, user: m.UserCtx, q: m.AddToCartInput) -> m.AddToCartOutput:
    raise NotImplementedError


async def update_cart_item(conn: Conn, user: m.UserCtx, q: m.UpdateCartItemInput) -> m.CartOutput:
    raise NotImplementedError


# Orders -----------------------------------------------------------------------------------


async def preview_order(conn: Conn, user: m.UserCtx, q: m.PreviewInput) -> m.PreviewOutput:
    raise NotImplementedError


async def redeem_confirmation(conn: Conn, user_id: str, confirmation_id: str) -> dict | None:
    # AUTHOR-WRITTEN (D6, D29): the atomic single-use redeem.
    # UPDATE confirmations SET used_at = now()
    #  WHERE id = %s AND user_id = %s AND used_at IS NULL AND expires_at > now()
    #  RETURNING *
    # Returns the row, or None if someone else got there first / it expired.
    raise NotImplementedError("author writes this")


async def place_order(conn: Conn, user: m.UserCtx, q: m.PlaceOrderInput) -> m.PlaceOrderOutput:
    """Check order from contracts/mcp_tools.md: read-only checks, then redeem, then insert."""
    raise NotImplementedError


def order_status(
    placed_at: datetime,
    now: datetime,
    prep_minutes: int,
    eta_minutes: int,
    sim_speed: float,
    cancelled_at: datetime | None,
) -> m.OrderStatus:
    # AUTHOR-WRITTEN (D17, D36, D29): pure function of time.
    # m = elapsed real minutes * sim_speed
    # CANCELLED if cancelled_at; PLACED m<2; ACCEPTED m<6; PREPARING m<max(6, prep+5);
    # OUT_FOR_DELIVERY m<eta; else DELIVERED.
    raise NotImplementedError("author writes this")


async def track_order(conn: Conn, user: m.UserCtx, q: m.TrackInput) -> m.TrackOutput:
    raise NotImplementedError


async def cancel_order(conn: Conn, user: m.UserCtx, q: m.CancelInput) -> m.CancelOutput:
    raise NotImplementedError
