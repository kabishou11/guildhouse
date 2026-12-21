-- v8: per-key gateway rate limits and call counters

ALTER TABLE gateway_keys ADD COLUMN rate_limit_rpm INTEGER;
ALTER TABLE gateway_keys ADD COLUMN calls_total INTEGER NOT NULL DEFAULT 0;
