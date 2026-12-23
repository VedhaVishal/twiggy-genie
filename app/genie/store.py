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
        """Turns the user started in the last hour (D38). Its own table, so deleting chats
        doesn't reset the limit."""
        cur = await self.conn.execute(
            "SELECT count(*) AS n FROM chat_log "
            "WHERE user_id = %s::uuid AND created_at > now() - interval '1 hour'",
            (user_id,),
        )
        return (await cur.fetchone())["n"]

    async def log_chat(self, user_id: str) -> None:
        await self.conn.execute("INSERT INTO chat_log (user_id) VALUES (%s::uuid)", (user_id,))

    async def claim(self, conversation_id: str, seconds: float) -> bool:
        """Take the conversation's one-turn lease (D60). One UPDATE: check and claim."""
        cur = await self.conn.execute(
            "UPDATE conversations SET busy_until = now() + make_interval(secs => %s) "
            "WHERE id = %s::uuid AND (busy_until IS NULL OR busy_until < now()) RETURNING 1",
            (seconds, conversation_id),
        )
        return await cur.fetchone() is not None

    async def release(self, conversation_id: str) -> None:
        await self.conn.execute(
            "UPDATE conversations SET busy_until = NULL WHERE id = %s::uuid", (conversation_id,)
        )

    async def purge_old(self) -> None:
        """Chats idle for 30 days go, a few at a time, when someone starts a new one (D64).
        Orders, confirmations and the audit log are separate tables and stay."""
        await self.conn.execute(
            "DELETE FROM conversations WHERE id IN (SELECT c.id FROM conversations c "
            "WHERE c.created_at < now() - interval '30 days' AND NOT EXISTS (SELECT 1 FROM "
            "messages m WHERE m.conversation_id = c.id "
            "AND m.created_at > now() - interval '30 days') LIMIT 50)"
        )
        await self.conn.execute("DELETE FROM chat_log WHERE created_at < now() - interval '1 day'")

    async def delete_conversations(self, user_id: str) -> int:
        cur = await self.conn.execute(
            "DELETE FROM conversations WHERE user_id = %s::uuid", (user_id,)
        )
        return cur.rowcount

    async def add_feedback(self, user_id: str, message_id: int, rating: int) -> bool:
        """False if that message isn't an assistant reply in one of this user's chats (D35)."""
        cur = await self.conn.execute(
            "INSERT INTO feedback (message_id, rating) SELECT m.id, %s FROM messages m "
            "JOIN conversations c ON c.id = m.conversation_id "
            "WHERE m.id = %s AND m.role = 'assistant' AND c.user_id = %s::uuid "
            "ON CONFLICT (message_id) DO UPDATE SET rating = EXCLUDED.rating RETURNING 1",
            (rating, message_id, user_id),
        )
        return await cur.fetchone() is not None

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

    async def reserve(self, user_id: str, is_eval: bool, estimate: float) -> bool:
        """Book the estimated cost before the call (D63), so parallel turns see each other.
        One statement: the cap test and the increment can't be split."""
        scope, cap = (
            ("eval", self.cfg.eval_daily_cap_usd) if is_eval else ("global", self.cfg.daily_cap_usd)
        )
        if cap <= 0:
            return False
        cur = await self.conn.execute(
            "INSERT INTO usage_daily (day, scope, llm_calls, cost_usd) "
            "VALUES (current_date, %s, 1, %s) "
            "ON CONFLICT (day, scope) DO UPDATE SET "
            "llm_calls = usage_daily.llm_calls + 1, "
            "cost_usd = usage_daily.cost_usd + EXCLUDED.cost_usd "
            "WHERE usage_daily.cost_usd < %s RETURNING 1",
            (scope, round(estimate, 6), cap),
        )
        return await cur.fetchone() is not None

    async def settle(self, user_id: str, is_eval: bool, estimate: float, cost_usd: float) -> None:
        """Swap the estimate for the real cost, and count it against the user."""
        await self.conn.execute(
            "UPDATE usage_daily SET cost_usd = greatest(cost_usd + %s, 0) "
            "WHERE day = current_date AND scope = %s",
            (round(cost_usd - estimate, 6), "eval" if is_eval else "global"),
        )
        await self._add(user_id, cost_usd)

    async def _add(self, scope: str, cost_usd: float) -> None:
        await self.conn.execute(
            "INSERT INTO usage_daily (day, scope, llm_calls, cost_usd) "
            "VALUES (current_date, %s, 1, %s) "
            "ON CONFLICT (day, scope) DO UPDATE SET "
            "llm_calls = usage_daily.llm_calls + 1, "
            "cost_usd = usage_daily.cost_usd + EXCLUDED.cost_usd",
            (scope, round(cost_usd, 6)),
        )

    async def record(self, user_id: str, is_eval: bool, cost_usd: float) -> None:
        scope = "eval" if is_eval else "global"
        for s in (scope, user_id):
            await self._add(s, cost_usd)
