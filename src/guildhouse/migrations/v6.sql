-- v6: gateway thread memory (persistent gateway-line subagent conversations)

CREATE TABLE IF NOT EXISTS gateway_threads (
  id TEXT PRIMARY KEY,
  agent_id TEXT NOT NULL REFERENCES agents(id) ON DELETE CASCADE,
  thread_key TEXT NOT NULL,
  turns TEXT NOT NULL DEFAULT '[]',
  pending TEXT NOT NULL DEFAULT '{}',
  turn_count INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  UNIQUE (agent_id, thread_key)
);
