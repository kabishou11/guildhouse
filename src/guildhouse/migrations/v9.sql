-- v9: gateway call log for per-key usage and spend accounting

CREATE TABLE IF NOT EXISTS gateway_calls (
  id TEXT PRIMARY KEY,
  key_id TEXT REFERENCES gateway_keys(id) ON DELETE SET NULL,
  key_name TEXT NOT NULL DEFAULT '',
  caller TEXT NOT NULL,
  agent_id TEXT NOT NULL REFERENCES agents(id) ON DELETE CASCADE,
  run_id TEXT NOT NULL,
  session_id TEXT NOT NULL,
  thread_key TEXT,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_gateway_calls_key ON gateway_calls(key_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_gateway_calls_created ON gateway_calls(created_at DESC);
