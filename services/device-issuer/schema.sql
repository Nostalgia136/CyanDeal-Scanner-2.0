PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS devices (
 uid TEXT NOT NULL, device_id TEXT NOT NULL, label TEXT NOT NULL,
 role TEXT NOT NULL CHECK (role IN ('preferred','standby','temporary')),
 created_at INTEGER NOT NULL, last_seen_at INTEGER NOT NULL, revoked_at INTEGER,
 device_secret_hash TEXT NOT NULL,
 PRIMARY KEY (uid, device_id)
);
CREATE INDEX IF NOT EXISTS idx_devices_owner_active ON devices(uid, revoked_at);
CREATE TABLE IF NOT EXISTS pairing_codes (
 uid TEXT NOT NULL, code_hash TEXT NOT NULL, created_by_device TEXT NOT NULL,
 created_at INTEGER NOT NULL, expires_at INTEGER NOT NULL, consumed_at INTEGER,
 PRIMARY KEY (uid, code_hash)
);
CREATE INDEX IF NOT EXISTS idx_pairing_owner_expiry ON pairing_codes(uid, expires_at, consumed_at);

CREATE TABLE IF NOT EXISTS pairing_attempts (
  uid TEXT PRIMARY KEY,
  window_started_at INTEGER NOT NULL,
  attempts INTEGER NOT NULL
);
-- Enforce one active device per role. This also makes the first-device bootstrap
-- race fail closed and prevents concurrent pairings from exceeding three devices.
CREATE UNIQUE INDEX IF NOT EXISTS idx_devices_one_active_preferred
 ON devices(uid) WHERE revoked_at IS NULL AND role='preferred';
CREATE UNIQUE INDEX IF NOT EXISTS idx_devices_one_active_standby
 ON devices(uid) WHERE revoked_at IS NULL AND role='standby';
CREATE UNIQUE INDEX IF NOT EXISTS idx_devices_one_active_temporary
 ON devices(uid) WHERE revoked_at IS NULL AND role='temporary';
