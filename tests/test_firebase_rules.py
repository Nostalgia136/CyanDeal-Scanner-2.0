"""Structural regression checks for Firebase Realtime Database rules.

These tests do not execute the Firebase Rules Engine. Emulator authorization
tests are still mandatory before production cloud sync is enabled.
"""
import json
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
RULES_PATH = ROOT / "firebase.database.rules.json"
ALLOWED_NAMESPACES = ("config", "devices", "runtime", "scanner", "audit")


def find_public_access(node, path="$"):
    """Return paths where a read/write rule grants unconditional true."""
    findings = []
    if isinstance(node, dict):
        for key, value in node.items():
            current = f"{path}/{key}"
            if key in (".read", ".write") and value is True:
                findings.append(current)
            findings.extend(find_public_access(value, current))
    elif isinstance(node, list):
        for index, value in enumerate(node):
            findings.extend(find_public_access(value, f"{path}/{index}"))
    return findings


class FirebaseRulesDocumentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rules = json.loads(RULES_PATH.read_text(encoding="utf-8"))["rules"]

    def test_database_is_denied_by_default(self):
        self.assertIs(self.rules.get(".read"), False)
        self.assertIs(self.rules.get(".write"), False)

    def test_uid_scope_is_checked_at_each_namespace(self):
        user_rules = self.rules["users"]["$uid"]
        self.assertNotIn(".read", user_rules)
        self.assertNotIn(".write", user_rules)
        namespace_rules = user_rules["$namespace"]
        expected_prefix = "auth != null && auth.uid === $uid"
        for operation in (".read", ".write"):
            expression = namespace_rules.get(operation, "")
            self.assertIn(expected_prefix, expression)
            for namespace in ALLOWED_NAMESPACES:
                self.assertIn(f"$namespace === '{namespace}'", expression)

    def test_unknown_namespace_is_not_granted_access(self):
        namespace_rules = self.rules["users"]["$uid"]["$namespace"]
        for operation in (".read", ".write"):
            expression = namespace_rules[operation]
            self.assertIn("&&", expression)
            self.assertNotIn("$namespace === 'unknown'", expression)

    def test_no_path_grants_unconditional_public_access(self):
        self.assertEqual(find_public_access(self.rules), [])


if __name__ == "__main__":
    unittest.main()
