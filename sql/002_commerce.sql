-- One active cart per user (single restaurant, see DECISIONS D13).
CREATE TABLE carts (
  user_id       uuid PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
  restaurant_id text REFERENCES restaurants(id),
  version       integer NOT NULL DEFAULT 0,   -- bumped on every change; confirmations bind to it
  updated_at    timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE cart_items (
  user_id uuid NOT NULL REFERENCES carts(user_id) ON DELETE CASCADE,
  dish_id text NOT NULL REFERENCES dishes(id),
  qty     smallint NOT NULL CHECK (qty BETWEEN 1 AND 20),
  PRIMARY KEY (user_id, dish_id)
);

CREATE TABLE orders (
  id               uuid PRIMARY KEY DEFAULT gen_random_uuid(),
  user_id          uuid NOT NULL REFERENCES users(id),
  restaurant_id    text NOT NULL REFERENCES restaurants(id),
  status           text NOT NULL CHECK (status IN
                     ('PLACED','ACCEPTED','PREPARING','OUT_FOR_DELIVERY','DELIVERED','CANCELLED')),
  subtotal_paise   integer NOT NULL,
  fees_paise       integer NOT NULL,
  total_paise      integer NOT NULL,
  eta_minutes      integer NOT NULL,
  address_text     text NOT NULL,
  address_lat      double precision NOT NULL,
  address_lng      double precision NOT NULL,
  placed_at        timestamptz NOT NULL DEFAULT now(),
  cancelled_at     timestamptz,
  confirmation_id  text UNIQUE          -- one order per confirmation: replay-proof (I1/I8)
);
CREATE INDEX orders_user ON orders(user_id, placed_at DESC);
CREATE TABLE order_items (
  order_id    uuid NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
  dish_id     text NOT NULL REFERENCES dishes(id),
  name        text NOT NULL,             -- snapshot at order time
  unit_paise  integer NOT NULL,          -- snapshot: what was charged
  qty         smallint NOT NULL,
  PRIMARY KEY (order_id, dish_id)
);
-- Order status is DERIVED lazily from placed_at + elapsed time (no timers; serverless-safe).
-- Only CANCELLED is stored explicitly.
