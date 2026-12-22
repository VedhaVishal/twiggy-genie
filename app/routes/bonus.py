"""REST for the bonus features (contracts/http_api.md, D42-D48). Owner: core.

Thin adapters over app/usual.py, app/suggest.py and app/groups.py, the same functions the
MCP tools call, so every guardrail behaves identically on both front doors.
"""

from typing import Annotated

import psycopg
from fastapi import APIRouter, Depends

from app import auth, db, usual
from app import models as m

router = APIRouter(prefix="/api")

Conn = Annotated[psycopg.AsyncConnection, Depends(db.get_conn)]
User = Annotated[m.UserCtx, Depends(auth.current_user)]


@router.get("/me/usual")
async def my_usual(user: User, conn: Conn) -> m.UsualOutput:
    return await usual.get_my_usual(conn, user)
