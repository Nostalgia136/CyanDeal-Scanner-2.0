-- Apply once to a D1 database created from the earlier issuer schema.
-- Fresh databases already include this column in schema.sql.
ALTER TABLE devices ADD COLUMN device_secret_hash TEXT NOT NULL DEFAULT '';

-- Enforce the three trusted-device slots for existing databases too.
-- Apply only after checking that there are no duplicate active roles:
-- SELECT uid, role, COUNT(*) FROM devices WHERE revoked_at IS NULL
-- GROUP BY uid, role HAVING COUNT(*) > 1;
CREATE UNIQUE INDEX IF NOT EXISTS idx_devices_one_active_preferred
 ON devices(uid) WHERE revoked_at IS NULL AND role='preferred';
CREATE UNIQUE INDEX IF NOT EXISTS idx_devices_one_active_standby
 ON devices(uid) WHERE revoked_at IS NULL AND role='standby';
CREATE UNIQUE INDEX IF NOT EXISTS idx_devices_one_active_temporary
 ON devices(uid) WHERE revoked_at IS NULL AND role='temporary';
