-- v4: schedules, triggers and message origin/occurrence metadata

ALTER TABLE messages ADD COLUMN origin TEXT NOT NULL DEFAULT 'owner';
ALTER TABLE messages ADD COLUMN origin_ref TEXT;
ALTER TABLE messages ADD COLUMN occurrence_key TEXT;
ALTER TABLE messages ADD COLUMN budget_cap_usd REAL;
CREATE UNIQUE INDEX IF NOT EXISTS idx_messages_occurrence ON messages(occurrence_key) WHERE occurrence_key IS NOT NULL;

CREATE TABLE IF NOT EXISTS schedules (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  agent_id TEXT NOT NULL REFERENCES agents(id),
  cron TEXT NOT NULL,
  timezone TEXT NOT NULL DEFAULT 'UTC',
  prompt TEXT NOT NULL,
  budget_usd REAL,
  enabled INTEGER NOT NULL DEFAULT 1,
  next_run_at TEXT NOT NULL,
  last_run_at TEXT,
  last_message_id TEXT,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_schedules_due ON schedules(enabled, next_run_at);

CREATE TABLE IF NOT EXISTS triggers (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  agent_id TEXT NOT NULL REFERENCES agents(id),
  kind TEXT NOT NULL CHECK (kind IN ('webhook', 'github_pull_request', 'github_workflow_run')),
  config TEXT NOT NULL DEFAULT '{}',
  secret TEXT NOT NULL,
  prompt_template TEXT NOT NULL,
  enabled INTEGER NOT NULL DEFAULT 1,
  one_shot INTEGER NOT NULL DEFAULT 0,
  state TEXT NOT NULL DEFAULT '{}',
  last_fired_at TEXT,
  fire_count INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_triggers_kind ON triggers(kind, enabled);
