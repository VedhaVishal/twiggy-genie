-- Twiggy Genie: database contract (Postgres 18 on Neon; nothing here needs more than 13)
-- Frozen on main before the parallel build. Change only through a reviewed commit to main.
-- Money is in whole rupees (INT). Times are TIMESTAMPTZ (UTC); display in IST.

CREATE EXTENSION IF NOT EXISTS citext;

-- Reference data ------------------------------------------------------------

CREATE TABLE localities (                 -- D15: locality picker
    id          SERIAL PRIMARY KEY,
    city        TEXT NOT NULL,
    name        TEXT NOT NULL,            -- 'City Centre' exists for every city (eval-token default)
    lat         DOUBLE PRECISION NOT NULL,
    lng         DOUBLE PRECISION NOT NULL,
    UNIQUE (city, name)
);

CREATE TABLE restaurants (                -- seeded from restaurants.json; ids kept as-is (R001..R120)
    id                  TEXT PRIMARY KEY,
    name                TEXT NOT NULL,
    city                TEXT NOT NULL,
    cuisine             TEXT NOT NULL,
    description         TEXT NOT NULL,    -- raw, untrusted; never returned as-is (D14)
    description_safe    TEXT NOT NULL,    -- injection patterns replaced
    description_flagged BOOLEAN NOT NULL DEFAULT FALSE,
    lat                 DOUBLE PRECISION NOT NULL,
    lng                 DOUBLE PRECISION NOT NULL,
    rating              NUMERIC(2,1) NOT NULL,
    open_hours          TEXT NOT NULL,    -- IST; enforced in app/hours.py (D79)
    is_open             BOOLEAN NOT NULL, -- false = closed at any hour (D79)
    price_band          SMALLINT NOT NULL CHECK (price_band BETWEEN 1 AND 4)
);
CREATE INDEX ON restaurants (city);

CREATE TABLE dishes (                     -- seeded from dishes.json; ids kept as-is (D0001..D3000)
    id            TEXT PRIMARY KEY,
    restaurant_id TEXT NOT NULL REFERENCES restaurants(id),
    name          TEXT NOT NULL,
    veg_type      TEXT NOT NULL CHECK (veg_type IN ('veg','egg','nonveg')),
    jain_friendly BOOLEAN NOT NULL,
    spice_level   SMALLINT NOT NULL CHECK (spice_level BETWEEN 0 AND 5),
    allergens     TEXT[] NOT NULL,        -- subset of the 7 canonical allergens; {} = none
    price         INT NOT NULL CHECK (price > 0),
    prep_minutes  INT NOT NULL CHECK (prep_minutes > 0),
    rating        NUMERIC(2,1) NOT NULL
);
CREATE INDEX ON dishes (restaurant_id);

-- Users -----------------------------------------------------------------------

CREATE TABLE users (
    id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    email           CITEXT UNIQUE,        -- NULL for eval users
    password_hash   TEXT,                 -- argon2; NULL for eval users
    display_name    TEXT,
    diet            TEXT NOT NULL CHECK (diet IN ('veg','jain','eggetarian','nonveg')),
    allergens       TEXT[] NOT NULL DEFAULT '{}',  -- canonical names after synonym mapping (D12)
    unverifiable_allergens TEXT[] NOT NULL DEFAULT '{}', -- e.g. {sesame}: blocks every add (D12)
    default_budget  INT CHECK (default_budget > 0),
    city            TEXT NOT NULL,
    locality_id     INT NOT NULL REFERENCES localities(id),
    address_line    TEXT,
    is_eval         BOOLEAN NOT NULL DEFAULT FALSE,
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Cart: one active cart per user, from one restaurant at a time (proposal P1) --------

CREATE TABLE carts (
    user_id       UUID PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    restaurant_id TEXT REFERENCES restaurants(id),   -- NULL when empty
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE cart_items (
    user_id    UUID NOT NULL REFERENCES carts(user_id) ON DELETE CASCADE,
    dish_id    TEXT NOT NULL REFERENCES dishes(id),
    qty        INT NOT NULL CHECK (qty BETWEEN 1 AND 50),
    unit_price INT NOT NULL,              -- price captured when added; part of cart_hash (D7)
    PRIMARY KEY (user_id, dish_id)
);

-- Confirmation ids (D6) -----------------------------------------------------------

CREATE TABLE confirmations (
    id                      TEXT PRIMARY KEY,   -- 'cnf_' + 128-bit random, URL-safe
    user_id                 UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    cart_hash               TEXT NOT NULL,      -- sha256 of restaurant_id + sorted (dish_id, qty, unit_price)
    total                   INT NOT NULL,
    requires_high_value_ack BOOLEAN NOT NULL,   -- total > 2000 OR over the profile budget (D9, D10)
    reasons                 TEXT[] NOT NULL DEFAULT '{}', -- e.g. {ABOVE_2000, OVER_BUDGET}
    max_total               INT,                -- client-supplied limit, if any (D11)
    created_at              TIMESTAMPTZ NOT NULL DEFAULT now(),
    expires_at              TIMESTAMPTZ NOT NULL,       -- created_at + 10 min
    used_at                 TIMESTAMPTZ                 -- NULL = unused; set once by redeem
);
CREATE INDEX ON confirmations (user_id, created_at DESC);

-- Orders ----------------------------------------------------------------------------

CREATE TABLE orders (
    id              TEXT PRIMARY KEY,           -- 'ord_' + short random
    user_id         UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    restaurant_id   TEXT NOT NULL REFERENCES restaurants(id),
    confirmation_id TEXT NOT NULL UNIQUE REFERENCES confirmations(id), -- one order per id, enforced twice
    total           INT NOT NULL,
    prep_minutes    INT NOT NULL,               -- max prep time of the items; drives PREPARING
    eta_minutes     INT NOT NULL,               -- real minutes, as shown to the user (D16)
    delivery_lat    DOUBLE PRECISION NOT NULL,  -- snapshot at order time
    delivery_lng    DOUBLE PRECISION NOT NULL,
    delivery_label  TEXT NOT NULL,
    placed_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    cancelled_at    TIMESTAMPTZ                 -- status is computed, never stored (D17)
);
CREATE INDEX ON orders (user_id, placed_at DESC);

CREATE TABLE order_items (                      -- snapshot: menu changes don't rewrite history
    order_id   TEXT NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
    dish_id    TEXT NOT NULL REFERENCES dishes(id),
    name       TEXT NOT NULL,
    qty        INT NOT NULL,
    unit_price INT NOT NULL,
    PRIMARY KEY (order_id, dish_id)
);

-- Genie conversation state (D23) ---------------------------------------------------------

CREATE TABLE conversations (
    id         UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id    UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE messages (
    id              BIGSERIAL PRIMARY KEY,
    conversation_id UUID NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    role            TEXT NOT NULL CHECK (role IN ('user','assistant')),
    content         JSONB NOT NULL,         -- raw Claude content blocks (text, tool_use, tool_result)
    is_clarifying   BOOLEAN NOT NULL DEFAULT FALSE, -- counted for the 1-question cap (D24)
    pending_confirmation_id TEXT,           -- set on the turn that showed a preview (proposal P4)
    usage           JSONB,                  -- tokens, cost, latency for this turn
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX ON messages (conversation_id, id);

-- Abuse and cost controls (D22) -------------------------------------------------------------

CREATE TABLE usage_daily (
    day        DATE NOT NULL,
    scope      TEXT NOT NULL,          -- user id as text, or 'global' (a PK column can't be NULL)
    llm_calls  INT NOT NULL DEFAULT 0,
    cost_usd   NUMERIC(10,4) NOT NULL DEFAULT 0,
    PRIMARY KEY (day, scope)
);

-- Later additions: contracts/migrations/*.sql, applied in name order after this file (D42).
