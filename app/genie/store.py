"""Genie's SQL: conversation rows, spend and the chat rate limit (D22, D23, D38). Owner: genie.

Raw SQL over the request's psycopg connection, same style as app/services.py. The `messages`
table is the only state between turns (the server is stateless on Vercel).
"""

from typing import Any

import psycopg
from psycopg.types.json import Jsonb

from app.genie.settings import GenieSettings

Conn = psycopg.AsyncConnection


class SqlStore:
    def __init__(self, conn: Conn):
        self.conn = conn

    async def create_conversation(self, user_id: str) -> str:
        cur = await self.conn.execute(
            "INSERT INTO conversations (user_id) VALUES (%s::uuid) RETURNING id::text", (user_id,)
        )
        return (await cur.fetchone())["id"]

    async def owns(self, conversation_id: str, user_id: str) -> bool:
        """Another user's conversation is simply "not yours": callers answer NOT_FOUND (D35)."""
        cur = await self.conn.execute(
            "SELECT 1 FROM conversations WHERE id = %s::uuid AND user_id = %s::uuid",
            (conversation_id, user_id),
        )
        return await cur.fetchone() is not None

    async def load(self, conversation_id: str) -> list[dict[str, Any]]:
        cur = await self.conn.execute(
            "SELECT id, role, content, is_clarifying, pending_confirmation_id "
            "FROM messages WHERE conversation_id = %s::uuid ORDER BY id",
            (conversation_id,),
        )
        return await cur.fetchall()

    async def append(
        self,
        conversation_id: str,
        role: str,
        content: list[dict],
        *,
        is_clarifying: bool = False,
        pending_confirmation_id: str | None = None,
        usage: dict | None = None,
    ) -> dict[str, Any]:
        cur = await self.conn.execute(
            "INSERT INTO messages (conversation_id, role, content, is_clarifying, "
            "pending_confirmation_id, usage) VALUES (%s::uuid, %s, %s, %s, %s, %s) "
            "RETURNING id, role, content, is_clarifying, pending_confirmation_id",
            (
                conversation_id,
                role,
                Jsonb(content),
                is_clarifying,
                pending_confirmation_id,
                Jsonb(usage) if usage is not None else None,
            ),
        )
        return await cur.fetchone()

    async def history(self, conversation_id: str) -> list[dict[str, Any]]:
        """Rows for GET /api/conversations/{id}. Thinking blocks are internal, so left out."""
        cur = await self.conn.execute(
            "SELECT id, role, content, pending_confirmation_id, created_at "
            "FROM messages WHERE conversation_id = %s::uuid ORDER BY id",
            (conversation_id,),
        )
        rows = await cur.fetchall()
        for r in rows:
            r["content"] = [
                b
                for b in r["content"]
                if not (isinstance(b, dict) and b.get("type") in ("thinking", "redacted_thinking"))
            ]
        return rows

    async def chats_last_hour(self, user_id: str) -> int:
        """Human chat messages (not tool results) the user sent in the last hour (D38)."""
        cur = await self.conn.execute(
            "SELECT count(*) AS n FROM messages m JOIN conversations c ON c.id = m.conversation_id "
            "WHERE c.user_id = %s::uuid AND m.role = 'user' "
            "AND m.created_at > now() - interval '1 hour' "
            'AND NOT (m.content @> \'[{"type": "tool_result"}]\'::jsonb)',
            (user_id,),
        )
        return (await cur.fetchone())["n"]

    async def is_eval(self, user_id: str) -> bool:
        cur = await self.conn.execute("SELECT is_eval FROM users WHERE id = %s::uuid", (user_id,))
        row = await cur.fetchone()
        return bool(row and row["is_eval"])


class SqlSpend:
    """Daily spend in usage_daily (D22, D38). Scopes: 'global' (public link), 'eval' (eval
    tokens, own higher cap) and each user's id (for per-user cost reporting).

    The day is the UTC date: simple, and "today" only has to be consistent, not local.
    """

    def __init__(self, conn: Conn, cfg: GenieSettings):
        self.conn, self.cfg = conn, cfg

    async def allowed(self, user_id: str, is_eval: bool) -> bool:
        scope, cap = (
            ("eval", self.cfg.eval_daily_cap_usd) if is_eval else ("global", self.cfg.daily_cap_usd)
        )
        cur = await self.conn.execute(
            "SELECT cost_usd FROM usage_daily WHERE day = current_date AND scope = %s", (scope,)
        )
        row = await cur.fetchone()
        return row is None or float(row["cost_usd"]) < cap

    async def record(self, user_id: str, is_eval: bool, cost_usd: float) -> None:
        scope = "eval" if is_eval else "global"
        for s in (scope, user_id):
            await self.conn.execute(
                "INSERT INTO usage_daily (day, scope, llm_calls, cost_usd) "
                "VALUES (current_date, %s, 1, %s) "
                "ON CONFLICT (day, scope) DO UPDATE SET "
                "llm_calls = usage_daily.llm_calls + 1, "
                "cost_usd = usage_daily.cost_usd + EXCLUDED.cost_usd",
                (s, round(cost_usd, 4)),
            )
