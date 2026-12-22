-- Bonus features: group orders (D43-D45). Additive and idempotent: safe to re-run (D42).
-- Applied by scripts/apply_schema.py after schema.sql, in file-name order.
-- get_my_usual (D48) and suggest_for_now (D46, D47) need no schema.

CREATE TABLE IF NOT EXISTS group_carts (
    id            TEXT PRIMARY KEY,            -- 'grp_' + random; internal id
    code          TEXT NOT NULL UNIQUE,        -- join code: token_urlsafe(16), 128-bit (D44)
    owner_id      UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    restaurant_id TEXT REFERENCES restaurants(id),   -- fixed by the first line; NULL while empty
    status        TEXT NOT NULL DEFAULT 'OPEN' CHECK (status IN ('OPEN','PLACED','CLOSED')),
    order_id      TEXT UNIQUE REFERENCES orders(id), -- set when placed (placing closes the group)
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at    TIMESTAMPTZ NOT NULL,        -- created_at + 2 h; an OPEN group past it reads as EXPIRED
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT now()  -- bumped on every change; drives the SSE stream
);
CREATE UNIQUE INDEX IF NOT EXISTS group_carts_one_open_per_owner
    ON group_carts (owner_id) WHERE status = 'OPEN';

CREATE TABLE IF NOT EXISTS group_members (
    group_id  TEXT NOT NULL REFERENCES group_carts(id) ON DELETE CASCADE,
    user_id   UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    member_no SMALLINT NOT NULL,               -- 1 = owner, then join order; shown instead of user ids
    joined_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (group_id, user_id),
    UNIQUE (group_id, member_no)
);

CREATE TABLE IF NOT EXISTS group_cart_items (
    group_id   TEXT NOT NULL,
    adder_id   UUID NOT NULL,
    dish_id    TEXT NOT NULL REFERENCES dishes(id),
    qty        INT NOT NULL CHECK (qty BETWEEN 1 AND 50),
    unit_price INT NOT NULL,                   -- one price per dish per group; part of the group hash
    PRIMARY KEY (group_id, adder_id, dish_id), -- two members may add the same dish
    FOREIGN KEY (group_id, adder_id) REFERENCES group_members(group_id, user_id) ON DELETE CASCADE
);
-- Kept after placing: the per-member record of who added what (order_items merges per dish).

ALTER TABLE confirmations ADD COLUMN IF NOT EXISTS group_id TEXT REFERENCES group_carts(id);
ALTER TABLE orders        ADD COLUMN IF NOT EXISTS group_id TEXT REFERENCES group_carts(id);
