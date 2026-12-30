-- Apply once to a D1 database created from the earlier issuer schema.
-- Fresh databases already include this column in schema.sql.
ALTER TABLE devices ADD COLUMN device_secret_hash TEXT NOT NULL DEFAULT '';
