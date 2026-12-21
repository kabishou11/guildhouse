-- v2: reporting lines, collaboration groups, topics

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

ALTER TABLE messages ADD COLUMN topic_id TEXT;
