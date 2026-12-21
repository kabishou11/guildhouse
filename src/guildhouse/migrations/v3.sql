-- v3: message-chain accounting limits + async read-tool isolation support

ALTER TABLE messages ADD COLUMN source_run_id TEXT;
ALTER TABLE messages ADD COLUMN chain_id TEXT;
ALTER TABLE messages ADD COLUMN chain_hop INTEGER NOT NULL DEFAULT 0;
ALTER TABLE sessions ADD COLUMN chain_id TEXT;
ALTER TABLE sessions ADD COLUMN chain_hop INTEGER NOT NULL DEFAULT 0;
CREATE INDEX IF NOT EXISTS idx_messages_chain ON messages(chain_id);
