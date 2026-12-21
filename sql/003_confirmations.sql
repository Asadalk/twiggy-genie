-- D5: a confirmation binds (user, exact cart contents+prices, total) and is single-use + expiring.
CREATE TABLE confirmations (
  id            text PRIMARY KEY,              -- 128-bit random, URL-safe
  user_id       uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  cart_hash     text NOT NULL,                 -- sha256 over restaurant + sorted (dish, qty, unit price)
  total_paise   integer NOT NULL,
  requires_extra boolean NOT NULL,             -- total > Rs 2000 or over profile budget
  created_at    timestamptz NOT NULL DEFAULT now(),
  expires_at    timestamptz NOT NULL,
  used_at       timestamptz,
  order_id      uuid REFERENCES orders(id)
);
CREATE INDEX confirmations_user ON confirmations(user_id);
