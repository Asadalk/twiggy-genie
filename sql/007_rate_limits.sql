-- Fixed-window counters for /api/chat, login, signup and LLM calls. Never used for /mcp.
CREATE TABLE usage_counters (
  bucket       text NOT NULL,              -- e.g. 'chat:ip:<hash>', 'llm:all'
  window_start timestamptz NOT NULL,
  n            integer NOT NULL,
  PRIMARY KEY (bucket, window_start)
);
