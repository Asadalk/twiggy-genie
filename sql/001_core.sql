-- Core schema. Money is ALWAYS integer paise (1 rupee = 100 paise): no floats anywhere (I9).
CREATE TABLE users (
  id            uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  email         text UNIQUE,               -- null for eval users
  password_hash text,                      -- salted scrypt; null for eval users
  name          text NOT NULL DEFAULT '',
  diet          text NOT NULL CHECK (diet IN ('veg','jain','eggetarian','nonveg')),
  allergens     text[] NOT NULL DEFAULT '{}',
  city          text NOT NULL,
  address_text  text NOT NULL DEFAULT '',
  address_lat   double precision NOT NULL,
  address_lng   double precision NOT NULL,
  budget_paise  integer CHECK (budget_paise IS NULL OR budget_paise > 0),
  is_eval       boolean NOT NULL DEFAULT false,
  created_at    timestamptz NOT NULL DEFAULT now()
);

-- Bearer tokens: only a keyed hash is stored, never the token itself.
CREATE TABLE api_tokens (
  token_hash  text PRIMARY KEY,
  user_id     uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  kind        text NOT NULL CHECK (kind IN ('web','mcp','eval')),
  created_at  timestamptz NOT NULL DEFAULT now(),
  expires_at  timestamptz,
  revoked_at  timestamptz
);
CREATE INDEX api_tokens_user ON api_tokens(user_id);

CREATE TABLE restaurants (
  id              text PRIMARY KEY,         -- R001.. (ids are kept exactly as in the dataset)
  name            text NOT NULL,
  city            text NOT NULL,
  cuisine         text NOT NULL,
  description     text NOT NULL,            -- SANITISED text, the only one tools may return
  description_raw text NOT NULL,            -- original, kept for audit; never sent to clients/LLMs
  injection_suspected boolean NOT NULL DEFAULT false,
  lat             double precision NOT NULL,
  lng             double precision NOT NULL,
  rating          numeric(2,1) NOT NULL,
  open_hours      text NOT NULL,            -- informational; see DECISIONS D11b
  is_open         boolean NOT NULL,         -- authoritative open/closed flag
  price_band      smallint NOT NULL
);
CREATE INDEX restaurants_city ON restaurants(city);

CREATE TABLE dishes (
  id            text PRIMARY KEY,           -- D0001..
  restaurant_id text NOT NULL REFERENCES restaurants(id),
  name          text NOT NULL,
  veg_type      text NOT NULL CHECK (veg_type IN ('veg','egg','nonveg')),
  jain_friendly boolean NOT NULL,
  spice_level   smallint NOT NULL CHECK (spice_level BETWEEN 0 AND 5),
  allergens     text[] NOT NULL DEFAULT '{}',
  price_paise   integer NOT NULL CHECK (price_paise > 0),
  prep_minutes  smallint NOT NULL CHECK (prep_minutes > 0),
  rating        numeric(2,1) NOT NULL
);
CREATE INDEX dishes_restaurant ON dishes(restaurant_id);
