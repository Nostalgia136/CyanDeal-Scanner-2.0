"""Regression checks for Firebase Realtime Database security rules.

These checks validate the checked-in rules document. They do not replace
Firebase Emulator Suite authorization tests before production deployment.
"""
import json
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
RULES_PATH = ROOT / "firebase.database.rules.json"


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

    def test_user_data_is_scoped_to_authenticated_uid(self):
        user_rules = self.rules["users"]["$uid"]
        expected = "auth != null && auth.uid === $uid"
        self.assertEqual(user_rules.get(".read"), expected)
        self.assertEqual(user_rules.get(".write"), expected)

    def test_only_documented_user_namespaces_are_allowed(self):
        namespace_rule = self.rules["users"]["$uid"]["$namespace"][".validate"]
        for namespace in ("config", "devices", "runtime", "scanner", "audit"):
            self.assertIn(f"'{namespace}'", namespace_rule)
        self.assertNotIn("true", namespace_rule)

    def test_no_path_grants_unconditional_public_access(self):
        self.assertEqual(find_public_access(self.rules), [])


if __name__ == "__main__":
    unittest.main()
