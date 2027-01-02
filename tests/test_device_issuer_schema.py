import sqlite3
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCHEMA = ROOT / "services" / "device-issuer" / "schema.sql"
MIGRATION = ROOT / "services" / "device-issuer" / "migrations" / "0002_add_device_secret_hash.sql"


class DeviceIssuerSchemaTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.executescript(SCHEMA.read_text(encoding="utf-8"))

    def tearDown(self):
        self.db.close()

    def add_device(self, device_id, role, revoked_at=None, secret_hash="a" * 64):
        self.db.execute(
            """INSERT INTO devices
               (uid, device_id, label, role, created_at, last_seen_at,
                revoked_at, device_secret_hash)
               VALUES (?, ?, ?, ?, 1, 1, ?, ?)""",
            ("owner-1", device_id, device_id, role, revoked_at, secret_hash),
        )

    def test_all_three_active_roles_can_coexist(self):
        self.add_device("device-1", "preferred")
        self.add_device("device-2", "standby")
        self.add_device("device-3", "temporary")
        count = self.db.execute(
            "SELECT COUNT(*) FROM devices WHERE uid=? AND revoked_at IS NULL",
            ("owner-1",),
        ).fetchone()[0]
        self.assertEqual(count, 3)

    def test_duplicate_active_role_is_rejected_for_each_slot(self):
        for role in ("preferred", "standby", "temporary"):
            with self.subTest(role=role):
                db = sqlite3.connect(":memory:")
                try:
                    db.executescript(SCHEMA.read_text(encoding="utf-8"))
                    db.execute(
                        """INSERT INTO devices
                           (uid, device_id, label, role, created_at, last_seen_at,
                            revoked_at, device_secret_hash)
                           VALUES (?, ?, ?, ?, 1, 1, NULL, ?)""",
                        ("owner-1", "device-1", "device-1", role, "a" * 64),
                    )
                    with self.assertRaises(sqlite3.IntegrityError):
                        db.execute(
                            """INSERT INTO devices
                               (uid, device_id, label, role, created_at, last_seen_at,
                                revoked_at, device_secret_hash)
                               VALUES (?, ?, ?, ?, 1, 1, NULL, ?)""",
                            ("owner-1", "device-2", "device-2", role, "b" * 64),
                        )
                finally:
                    db.close()

    def test_revoked_role_can_be_reused(self):
        self.add_device("old-device", "standby", revoked_at=10)
        self.add_device("replacement", "standby")
        active = self.db.execute(
            "SELECT device_id FROM devices WHERE uid=? AND role=? AND revoked_at IS NULL",
            ("owner-1", "standby"),
        ).fetchone()[0]
        self.assertEqual(active, "replacement")

    def test_device_proof_hash_is_required(self):
        with self.assertRaises(sqlite3.IntegrityError):
            self.db.execute(
                """INSERT INTO devices
                   (uid, device_id, label, role, created_at, last_seen_at, device_secret_hash)
                   VALUES ('owner-2', 'device-x', 'device-x', 'preferred', 1, 1, NULL)"""
            )

    def test_existing_database_migration_adds_hash_and_role_guards(self):
        legacy = sqlite3.connect(":memory:")
        try:
            legacy.executescript("""
                CREATE TABLE devices (
                    uid TEXT NOT NULL, device_id TEXT NOT NULL, label TEXT NOT NULL,
                    role TEXT NOT NULL CHECK (role IN ('preferred','standby','temporary')),
                    created_at INTEGER NOT NULL, last_seen_at INTEGER NOT NULL,
                    revoked_at INTEGER, PRIMARY KEY (uid, device_id)
                );
                INSERT INTO devices VALUES
                    ('owner-1', 'old-device', 'old-device', 'preferred', 1, 1, NULL);
            """)
            legacy.executescript(MIGRATION.read_text(encoding="utf-8"))
            columns = {row[1] for row in legacy.execute("PRAGMA table_info(devices)")}
            self.assertIn("device_secret_hash", columns)
            # Schema migration cannot invent a secret known to the legacy client.
            # The empty value makes legacy rows fail closed until an explicit
            # recovery/re-enrollment workflow is implemented.
            legacy_hash = legacy.execute(
                "SELECT device_secret_hash FROM devices WHERE uid=? AND device_id=?",
                ("owner-1", "old-device"),
            ).fetchone()[0]
            self.assertEqual(legacy_hash, "")
            with self.assertRaises(sqlite3.IntegrityError):
                legacy.execute(
                    "INSERT INTO devices VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    ("owner-1", "second-device", "second-device", "preferred", 2, 2, None, "b" * 64),
                )
        finally:
            legacy.close()


if __name__ == "__main__":
    unittest.main()
