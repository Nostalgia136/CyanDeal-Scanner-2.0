import json
import tempfile
import unittest
from pathlib import Path

from tinyfish_guard import TinyFishGuard


class TinyFishGuardTests(unittest.TestCase):
    def test_locks_after_three_consecutive_empty_results_and_persists(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "guard.json"
            guard = TinyFishGuard(path)
            self.assertFalse(guard.record_empty())
            self.assertFalse(guard.record_empty())
            self.assertTrue(guard.record_empty())
            self.assertTrue(guard.disabled)
            self.assertIn("3 lượt", guard.reason)

            restarted = TinyFishGuard(path)
            self.assertTrue(restarted.disabled)
            self.assertIn("ĐÃ TẠM KHÓA", restarted.status_text())

    def test_locks_after_two_consecutive_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            guard = TinyFishGuard(Path(tmp) / "guard.json")
            self.assertFalse(guard.record_failure("timeout"))
            self.assertTrue(guard.record_failure("timeout"))
            self.assertTrue(guard.disabled)

    def test_success_resets_streaks(self):
        with tempfile.TemporaryDirectory() as tmp:
            guard = TinyFishGuard(Path(tmp) / "guard.json")
            guard.record_empty()
            guard.record_failure("temporary")
            guard.record_success()
            self.assertEqual(guard.state["empty_streak"], 0)
            self.assertEqual(guard.state["error_streak"], 0)
            self.assertFalse(guard.disabled)

    def test_reenable_clears_persistent_lock(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "guard.json"
            guard = TinyFishGuard(path)
            guard.disable("wallet empty")
            guard.reenable()
            self.assertFalse(TinyFishGuard(path).disabled)
            self.assertEqual(guard.reason, "")


if __name__ == "__main__":
    unittest.main()
