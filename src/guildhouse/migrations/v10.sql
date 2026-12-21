-- v10: cumulative spend ceiling per gateway key

ALTER TABLE gateway_keys ADD COLUMN max_spend_usd REAL;
