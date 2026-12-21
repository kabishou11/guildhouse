-- v5: governed external channels (connections, memberships, inbox/outbox)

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
