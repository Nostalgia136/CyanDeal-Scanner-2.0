"""Structural checks for the fail-closed Firebase device-claim rules.

These checks validate the checked-in policy shape only. They do not execute
Firebase's Rules Engine; Emulator Suite tests remain mandatory before use.
"""
import json
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
RULES_PATH = ROOT / "firebase.database.rules.json"


class FirebaseRulesDocumentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rules = json.loads(RULES_PATH.read_text(encoding="utf-8"))["rules"]
        cls.user = cls.rules["users"]["$uid"]

    def test_database_and_user_root_are_denied_by_default(self):
        self.assertIs(self.rules.get(".read"), False)
        self.assertIs(self.rules.get(".write"), False)
        self.assertIs(self.user.get(".read"), False)
        self.assertIs(self.user.get(".write"), False)

    def test_device_registry_is_read_only_to_claimed_active_devices(self):
        devices = self.user["devices"]
        self.assertIs(devices.get(".write"), False)
        expression = devices.get(".read", "")
        self.assertIn("auth.token.device_id", expression)
        self.assertIn("auth.uid === $uid", expression)
        self.assertIn(".child('revoked').val() !== true", expression)

    def test_shared_namespaces_require_a_registered_non_revoked_device_claim(self):
        for namespace in ("config", "scanner", "audit"):
            rules = self.user[namespace]
            for operation in (".read", ".write"):
                expression = rules.get(operation, "")
                self.assertIn("auth.uid === $uid", expression)
                self.assertIn("auth.token.device_id", expression)
                self.assertIn(".child('revoked').val() !== true", expression)

    def test_runtime_has_no_broad_parent_grant(self):
        runtime = self.user["runtime"]
        self.assertNotIn(".read", runtime)
        self.assertNotIn(".write", runtime)
        self.assertEqual(set(runtime), {"control", "active_lease", "handoff_request"})

    def test_lease_write_is_bound_to_claim_and_existing_owner_or_expiry(self):
        lease = self.user["runtime"]["active_lease"]
        self.assertIn("auth.token.device_id", lease[".write"])
        self.assertIn("data.child('device_id').val()", lease[".write"])
        self.assertIn("data.child('expires_at').val() * 1000 <= now", lease[".write"])
        self.assertIn("data.child('lease_id').val() === newData.child('lease_id').val()", lease[".write"])
        self.assertIn("newData.child('device_id').val() === auth.token.device_id", lease[".write"])
        self.assertIn("newData.child('expires_at').val() * 1000 <= now + 120000", lease[".write"])

    def test_handoff_request_is_bound_to_requesting_device(self):
        request = self.user["runtime"]["handoff_request"]
        self.assertIn("newData.child('requested_by').val() === auth.token.device_id", request[".write"])
        self.assertIn("data.child('requested_by').val() === auth.token.device_id", request[".write"])
        self.assertIn("data.child('expires_at').val() * 1000 <= now", request[".write"])

    def test_control_updates_are_versioned_and_claim_bound(self):
        control = self.user["runtime"]["control"]
        self.assertIn("newData.child('generation').val() > data.child('generation').val()", control[".write"])
        self.assertIn("newData.child('updated_by_device').val() === auth.token.device_id", control[".write"])

    def test_no_wildcard_namespace_grant_can_reopen_device_registry(self):
        self.assertNotIn("$namespace", self.user)
        self.assertNotIn("$other", self.user["runtime"])


if __name__ == "__main__":
    unittest.main()
