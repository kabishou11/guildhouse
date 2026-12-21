-- Guildhouse v0.2 schema. All timestamps are ISO-8601 UTC strings.
-- SQLite WAL + short single-writer transactions are the concurrency model.

CREATE TABLE IF NOT EXISTS kv (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS agents (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL UNIQUE,
  title TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'paused')),
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS charters (
  id TEXT PRIMARY KEY,
  agent_id TEXT NOT NULL REFERENCES agents(id) ON DELETE CASCADE,
  version INTEGER NOT NULL,
  identity TEXT NOT NULL,
  domain TEXT NOT NULL,
  scope TEXT NOT NULL,
  instructions TEXT NOT NULL DEFAULT '',
  model TEXT NOT NULL,
  tools TEXT NOT NULL,
  delegates TEXT NOT NULL,
  messaging TEXT NOT NULL,
  budget TEXT NOT NULL,
  created_at TEXT NOT NULL,
  UNIQUE (agent_id, version)
);
CREATE INDEX IF NOT EXISTS idx_charters_agent ON charters(agent_id, version DESC);

CREATE TABLE IF NOT EXISTS messages (
  id TEXT PRIMARY KEY,
  agent_id TEXT NOT NULL REFERENCES agents(id),
  sender_kind TEXT NOT NULL CHECK (sender_kind IN ('human', 'agent', 'system')),
  sender_agent_id TEXT,
  reply_to TEXT,
  subject TEXT NOT NULL DEFAULT '',
  body TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'queued' CHECK (status IN ('queued', 'running', 'answered', 'failed', 'cancelled')),
  run_id TEXT,
  topic_id TEXT,
  source_run_id TEXT,
  chain_id TEXT,
  chain_hop INTEGER NOT NULL DEFAULT 0,
  origin TEXT NOT NULL DEFAULT 'owner',
  origin_ref TEXT,
  occurrence_key TEXT,
  budget_cap_usd REAL,
  created_at TEXT NOT NULL,
  delivered_at TEXT,
  answered_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_messages_agent ON messages(agent_id, status, created_at);
CREATE INDEX IF NOT EXISTS idx_messages_queued ON messages(status, run_id);
CREATE INDEX IF NOT EXISTS idx_messages_chain ON messages(chain_id);
CREATE UNIQUE INDEX IF NOT EXISTS idx_messages_occurrence ON messages(occurrence_key) WHERE occurrence_key IS NOT NULL;

CREATE TABLE IF NOT EXISTS sessions (
  id TEXT PRIMARY KEY,
  title TEXT NOT NULL,
  root_agent_id TEXT NOT NULL REFERENCES agents(id),
  root_run_id TEXT,
  budget_cap_usd REAL NOT NULL,
  max_depth INTEGER NOT NULL DEFAULT 0,
  status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'completed', 'failed', 'cancelled')),
  next_seq INTEGER NOT NULL DEFAULT 1,
  chain_id TEXT,
  chain_hop INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS runs (
  id TEXT PRIMARY KEY,
  session_id TEXT NOT NULL REFERENCES sessions(id),
  agent_id TEXT NOT NULL REFERENCES agents(id),
  charter_id TEXT NOT NULL REFERENCES charters(id),
  parent_run_id TEXT REFERENCES runs(id),
  parent_tool_call_id TEXT,
  depth INTEGER NOT NULL DEFAULT 0,
  kind TEXT NOT NULL CHECK (kind IN ('root', 'delegation')),
  status TEXT NOT NULL CHECK (status IN ('queued', 'running', 'waiting_approval', 'waiting_children', 'completed', 'partial', 'failed', 'cancelled')),
  termination_reason TEXT,
  goal TEXT NOT NULL,
  brief TEXT NOT NULL DEFAULT '{}',
  scope_paths TEXT NOT NULL DEFAULT '["."]',
  tools TEXT NOT NULL DEFAULT '[]',
  checkpoint TEXT NOT NULL DEFAULT '{}',
  attempt INTEGER NOT NULL DEFAULT 0,
  summary TEXT,
  error TEXT,
  flags TEXT NOT NULL DEFAULT '[]',
  cost_usd REAL NOT NULL DEFAULT 0,
  reserved_usd REAL NOT NULL DEFAULT 0,
  turns INTEGER NOT NULL DEFAULT 0,
  active_ms INTEGER NOT NULL DEFAULT 0,
  message_id TEXT,
  reply_message_id TEXT,
  created_at TEXT NOT NULL,
  started_at TEXT,
  ended_at TEXT,
  updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_runs_child_unique ON runs(parent_run_id, parent_tool_call_id) WHERE parent_run_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_runs_session ON runs(session_id, created_at);
CREATE INDEX IF NOT EXISTS idx_runs_status ON runs(status);
CREATE INDEX IF NOT EXISTS idx_runs_parent ON runs(parent_run_id);
CREATE INDEX IF NOT EXISTS idx_runs_agent ON runs(agent_id, created_at DESC);

CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  session_id TEXT NOT NULL,
  session_seq INTEGER NOT NULL,
  run_id TEXT,
  run_seq INTEGER NOT NULL DEFAULT 0,
  type TEXT NOT NULL,
  payload TEXT NOT NULL DEFAULT '{}',
  ts TEXT NOT NULL,
  UNIQUE (session_id, session_seq),
  UNIQUE (run_id, run_seq)
);
CREATE INDEX IF NOT EXISTS idx_events_session ON events(session_id, session_seq);
CREATE INDEX IF NOT EXISTS idx_events_run ON events(run_id, run_seq);

CREATE TABLE IF NOT EXISTS llm_calls (
  id TEXT PRIMARY KEY,
  run_id TEXT NOT NULL REFERENCES runs(id),
  call_index INTEGER NOT NULL,
  attempt INTEGER NOT NULL,
  provider TEXT NOT NULL,
  model TEXT NOT NULL,
  request_hash TEXT NOT NULL,
  request_json TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('prepared', 'completed', 'failed', 'outcome_unknown')),
  response_json TEXT,
  prompt_tokens INTEGER NOT NULL DEFAULT 0,
  completion_tokens INTEGER NOT NULL DEFAULT 0,
  cache_read_tokens INTEGER NOT NULL DEFAULT 0,
  cost_usd REAL NOT NULL DEFAULT 0,
  reserved_usd REAL NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  completed_at TEXT,
  UNIQUE (run_id, call_index)
);

CREATE TABLE IF NOT EXISTS approvals (
  id TEXT PRIMARY KEY,
  session_id TEXT NOT NULL,
  run_id TEXT NOT NULL REFERENCES runs(id),
  root_run_id TEXT NOT NULL,
  tool_call_id TEXT NOT NULL,
  tool_name TEXT NOT NULL,
  args_hash TEXT NOT NULL,
  request TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'approved', 'denied', 'expired', 'cancelled')),
  decision_reason TEXT,
  decided_by TEXT,
  created_at TEXT NOT NULL,
  decided_at TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_approvals_pending ON approvals(run_id, tool_call_id, args_hash) WHERE status = 'pending';
CREATE INDEX IF NOT EXISTS idx_approvals_status ON approvals(status, created_at);
CREATE INDEX IF NOT EXISTS idx_approvals_session ON approvals(session_id);

CREATE TABLE IF NOT EXISTS artifacts (
  id TEXT PRIMARY KEY,
  session_id TEXT NOT NULL,
  run_id TEXT NOT NULL,
  agent_id TEXT NOT NULL,
  tool_call_id TEXT,
  name TEXT NOT NULL,
  mime TEXT NOT NULL,
  sha256 TEXT NOT NULL,
  size_bytes INTEGER NOT NULL,
  content BLOB NOT NULL,
  created_at TEXT NOT NULL,
  UNIQUE (run_id, tool_call_id)
);
CREATE INDEX IF NOT EXISTS idx_artifacts_session ON artifacts(session_id);
CREATE INDEX IF NOT EXISTS idx_artifacts_run ON artifacts(run_id);

CREATE TABLE IF NOT EXISTS evidence (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  run_id TEXT NOT NULL,
  session_id TEXT NOT NULL,
  path TEXT NOT NULL,
  line_start INTEGER,
  line_end INTEGER,
  excerpt TEXT NOT NULL,
  excerpt_sha256 TEXT NOT NULL,
  source_tool TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_evidence_run ON evidence(run_id, id);
CREATE INDEX IF NOT EXISTS idx_evidence_session ON evidence(session_id);

CREATE TABLE IF NOT EXISTS budget_trees (
  session_id TEXT PRIMARY KEY REFERENCES sessions(id),
  cap_usd REAL NOT NULL,
  spent_usd REAL NOT NULL DEFAULT 0,
  reserved_usd REAL NOT NULL DEFAULT 0,
  stop_flag INTEGER NOT NULL DEFAULT 0,
  stop_reason TEXT,
  warn_sent INTEGER NOT NULL DEFAULT 0,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS usage_ledger (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  session_id TEXT NOT NULL,
  run_id TEXT NOT NULL,
  agent_id TEXT NOT NULL,
  llm_call_id TEXT NOT NULL UNIQUE,
  provider TEXT NOT NULL,
  model TEXT NOT NULL,
  prompt_tokens INTEGER NOT NULL DEFAULT 0,
  completion_tokens INTEGER NOT NULL DEFAULT 0,
  cache_read_tokens INTEGER NOT NULL DEFAULT 0,
  cost_usd REAL NOT NULL DEFAULT 0,
  source TEXT NOT NULL DEFAULT 'actual',
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_usage_session ON usage_ledger(session_id);
CREATE INDEX IF NOT EXISTS idx_usage_agent ON usage_ledger(agent_id);

CREATE TABLE IF NOT EXISTS audit_log (
  seq INTEGER PRIMARY KEY,
  ts TEXT NOT NULL,
  actor TEXT NOT NULL,
  action TEXT NOT NULL,
  subject_type TEXT NOT NULL DEFAULT '',
  subject_id TEXT NOT NULL DEFAULT '',
  session_id TEXT,
  data TEXT NOT NULL DEFAULT '{}',
  prev_hash TEXT NOT NULL,
  hash TEXT NOT NULL
);
CREATE TRIGGER IF NOT EXISTS audit_log_no_update
BEFORE UPDATE ON audit_log
BEGIN
  SELECT RAISE(ABORT, 'audit_log is append-only');
END;
CREATE TRIGGER IF NOT EXISTS audit_log_no_delete
BEFORE DELETE ON audit_log
BEGIN
  SELECT RAISE(ABORT, 'audit_log is append-only');
END;


CREATE TABLE IF NOT EXISTS org_relations (
  id TEXT PRIMARY KEY,
  parent_agent_id TEXT NOT NULL REFERENCES agents(id) ON DELETE CASCADE,
  child_agent_id TEXT NOT NULL REFERENCES agents(id) ON DELETE CASCADE,
  created_at TEXT NOT NULL,
  UNIQUE (parent_agent_id, child_agent_id),
  CHECK (parent_agent_id != child_agent_id)
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_org_relations_child ON org_relations(child_agent_id);

CREATE TABLE IF NOT EXISTS collaboration_groups (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL UNIQUE,
  purpose TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS group_members (
  group_id TEXT NOT NULL REFERENCES collaboration_groups(id) ON DELETE CASCADE,
  agent_id TEXT NOT NULL REFERENCES agents(id) ON DELETE CASCADE,
  responsibility TEXT NOT NULL DEFAULT '',
  added_at TEXT NOT NULL,
  PRIMARY KEY (group_id, agent_id)
);

CREATE TABLE IF NOT EXISTS topics (
  id TEXT PRIMARY KEY,
  title TEXT NOT NULL,
  purpose TEXT NOT NULL,
  completion_boundary TEXT NOT NULL,
  responsible_agent_id TEXT NOT NULL REFERENCES agents(id),
  status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'waiting', 'resolved', 'archived')),
  brief_summary TEXT NOT NULL DEFAULT '',
  brief_facts TEXT NOT NULL DEFAULT '',
  brief_next TEXT NOT NULL DEFAULT '',
  brief_limitations TEXT NOT NULL DEFAULT '',
  brief_version INTEGER NOT NULL DEFAULT 1,
  brief_updated_by TEXT,
  waiting_on TEXT NOT NULL DEFAULT '',
  result_ready_version INTEGER,
  created_by TEXT NOT NULL DEFAULT 'owner',
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  closed_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_topics_status ON topics(status, updated_at DESC);

CREATE TABLE IF NOT EXISTS topic_participants (
  topic_id TEXT NOT NULL REFERENCES topics(id) ON DELETE CASCADE,
  agent_id TEXT NOT NULL REFERENCES agents(id) ON DELETE CASCADE,
  responsibility TEXT NOT NULL DEFAULT '',
  added_at TEXT NOT NULL,
  PRIMARY KEY (topic_id, agent_id)
);

CREATE TABLE IF NOT EXISTS topic_links (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  topic_id TEXT NOT NULL REFERENCES topics(id) ON DELETE CASCADE,
  kind TEXT NOT NULL,
  ref TEXT NOT NULL,
  label TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS topic_activity (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  topic_id TEXT NOT NULL REFERENCES topics(id) ON DELETE CASCADE,
  seq INTEGER NOT NULL,
  actor TEXT NOT NULL,
  type TEXT NOT NULL,
  payload TEXT NOT NULL DEFAULT '{}',
  ts TEXT NOT NULL,
  UNIQUE (topic_id, seq)
);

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

CREATE TABLE IF NOT EXISTS channels (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL UNIQUE,
  provider TEXT NOT NULL CHECK (provider IN ('mock', 'slack', 'feishu', 'webhook')),
  config TEXT NOT NULL DEFAULT '{}',
  status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'disabled')),
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS channel_addresses (
  id TEXT PRIMARY KEY,
  channel_id TEXT NOT NULL REFERENCES channels(id) ON DELETE CASCADE,
  agent_id TEXT NOT NULL REFERENCES agents(id) ON DELETE CASCADE,
  external_id TEXT NOT NULL,
  display_name TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL,
  UNIQUE (channel_id, agent_id)
);

CREATE TABLE IF NOT EXISTS channel_candidates (
  id TEXT PRIMARY KEY,
  channel_id TEXT NOT NULL REFERENCES channels(id) ON DELETE CASCADE,
  external_conversation_id TEXT NOT NULL,
  display_name TEXT NOT NULL DEFAULT '',
  conversation_kind TEXT NOT NULL DEFAULT 'group',
  discovered_at TEXT NOT NULL,
  UNIQUE (channel_id, external_conversation_id)
);

CREATE TABLE IF NOT EXISTS memberships (
  id TEXT PRIMARY KEY,
  channel_id TEXT NOT NULL REFERENCES channels(id) ON DELETE CASCADE,
  external_conversation_id TEXT NOT NULL,
  display_name TEXT NOT NULL DEFAULT '',
  conversation_kind TEXT NOT NULL DEFAULT 'group',
  agent_id TEXT NOT NULL REFERENCES agents(id),
  purpose TEXT NOT NULL DEFAULT '',
  role TEXT NOT NULL DEFAULT '',
  guidance TEXT NOT NULL DEFAULT '',
  trigger_policy TEXT NOT NULL DEFAULT 'mention' CHECK (trigger_policy IN ('mention', 'all', 'none')),
  reply_policy TEXT NOT NULL DEFAULT 'final_only' CHECK (reply_policy IN ('final_only', 'none')),
  outbound_policy TEXT NOT NULL DEFAULT 'reply_only' CHECK (outbound_policy IN ('reply_only', 'proactive', 'none')),
  trust_domain TEXT NOT NULL DEFAULT 'external',
  status TEXT NOT NULL DEFAULT 'paused' CHECK (status IN ('paused', 'active')),
  version INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  UNIQUE (channel_id, external_conversation_id)
);

CREATE TABLE IF NOT EXISTS inbox_messages (
  id TEXT PRIMARY KEY,
  channel_id TEXT NOT NULL,
  membership_id TEXT,
  external_message_id TEXT NOT NULL,
  external_conversation_id TEXT NOT NULL,
  sender_id TEXT NOT NULL DEFAULT '',
  sender_name TEXT NOT NULL DEFAULT '',
  body TEXT NOT NULL,
  thread_id TEXT,
  mentions TEXT NOT NULL DEFAULT '[]',
  status TEXT NOT NULL DEFAULT 'received' CHECK (status IN ('received', 'queued', 'ignored', 'failed', 'replied', 'done')),
  message_id TEXT,
  run_id TEXT,
  outbox_id TEXT,
  payload TEXT NOT NULL DEFAULT '{}',
  received_at TEXT NOT NULL,
  UNIQUE (channel_id, external_message_id)
);
CREATE INDEX IF NOT EXISTS idx_inbox_channel ON inbox_messages(channel_id, received_at DESC);

CREATE TABLE IF NOT EXISTS outbox_messages (
  id TEXT PRIMARY KEY,
  channel_id TEXT NOT NULL,
  membership_id TEXT,
  external_conversation_id TEXT NOT NULL,
  agent_id TEXT NOT NULL,
  run_id TEXT,
  inbox_message_id TEXT,
  thread_id TEXT,
  reply_to_external_id TEXT,
  body TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'queued' CHECK (status IN ('queued', 'sending', 'sent', 'failed')),
  attempts INTEGER NOT NULL DEFAULT 0,
  lease_owner TEXT,
  lease_expires_at TEXT,
  next_attempt_at TEXT,
  last_error TEXT,
  external_message_id TEXT,
  created_at TEXT NOT NULL,
  sent_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_outbox_due ON outbox_messages(status, next_attempt_at);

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

CREATE TABLE IF NOT EXISTS gateway_keys (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL UNIQUE,
  key_hash TEXT NOT NULL UNIQUE,
  key_prefix TEXT NOT NULL,
  allowed_agents TEXT NOT NULL DEFAULT '[]',
  max_budget_usd REAL,
  max_spend_usd REAL,
  max_wait_s REAL,
  rate_limit_rpm INTEGER,
  calls_total INTEGER NOT NULL DEFAULT 0,
  enabled INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  last_used_at TEXT
);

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

CREATE VIRTUAL TABLE IF NOT EXISTS search_fts USING fts5(
  kind UNINDEXED,
  ref_id UNINDEXED,
  agent_id UNINDEXED,
  session_id UNINDEXED,
  title,
  body,
  tokenize = 'trigram'
);
