-- Tool-call audit trail (powers Genie's trace + debugging). Never stores tokens.
CREATE TABLE tool_audit (
  id         bigserial PRIMARY KEY,
  user_id    uuid REFERENCES users(id) ON DELETE SET NULL,
  tool       text NOT NULL,
  args       jsonb NOT NULL DEFAULT '{}',
  ok         boolean NOT NULL,
  error_code text,
  ms         integer NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX tool_audit_user ON tool_audit(user_id, id DESC);

-- Abuse control for the public /api/eval/token endpoint.
CREATE TABLE eval_token_events (
  id         bigserial PRIMARY KEY,
  ip_hash    text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX eval_token_events_ip ON eval_token_events(ip_hash, created_at DESC);
