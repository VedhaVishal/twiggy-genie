-- Reliability, audit, preferences and feedback (D56-D68). Additive and idempotent (D42).

-- One turn at a time per conversation: a lease, because Neon's pooler rules out advisory locks.
ALTER TABLE conversations ADD COLUMN IF NOT EXISTS busy_until TIMESTAMPTZ;

-- Haiku calls cost fractions of a cent; 4 decimals rounded them away.
ALTER TABLE usage_daily ALTER COLUMN cost_usd TYPE NUMERIC(12,6);

-- The hourly chat limit counts these, so deleting your chats can't reset it.
CREATE TABLE IF NOT EXISTS chat_log (
    user_id    UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS chat_log_user_time ON chat_log (user_id, created_at DESC);

CREATE TABLE IF NOT EXISTS order_audit (
    id         BIGSERIAL PRIMARY KEY,
    user_id    UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    action     TEXT NOT NULL,       -- preview_order | place_order | cancel_order
    ok         BOOLEAN NOT NULL,
    code       TEXT,                -- refusal code when not ok
    ref        TEXT,                -- confirmation id or order id
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS order_audit_user_time ON order_audit (user_id, created_at DESC);

CREATE TABLE IF NOT EXISTS user_preferences (
    user_id    UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    item       TEXT NOT NULL,
    sentiment  TEXT NOT NULL CHECK (sentiment IN ('like','dislike')),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (user_id, item)
);

CREATE TABLE IF NOT EXISTS feedback (
    message_id BIGINT PRIMARY KEY REFERENCES messages(id) ON DELETE CASCADE,
    rating     SMALLINT NOT NULL CHECK (rating IN (-1, 1)),
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
