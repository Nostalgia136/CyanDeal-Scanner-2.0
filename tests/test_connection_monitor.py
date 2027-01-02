import tempfile
import unittest
from pathlib import Path

from connection_monitor import ConnectionOutageTracker


class ConnectionOutageTrackerTests(unittest.TestCase):
    def test_ignores_single_transient_failure(self):
        with tempfile.TemporaryDirectory() as directory:
            tracker = ConnectionOutageTracker(Path(directory) / "state.json")
            self.assertIsNone(tracker.observe(False, now=100))
            self.assertIsNone(tracker.observe(True, now=101))

    def test_reports_sustained_disconnect_and_recovery_once(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "state.json"
            tracker = ConnectionOutageTracker(path, failure_threshold=2)
            self.assertIsNone(tracker.observe(False, now=100))
            down = tracker.observe(False, now=130)
            self.assertEqual(down["event"], "disconnected")
            pending = tracker.observe(False, now=160)
            self.assertEqual(pending["event"], "disconnected_pending")
            up = tracker.observe(True, now=190)
            self.assertEqual(up["event"], "reconnected")
            self.assertEqual(up["duration_seconds"], 60)
            pending = tracker.observe(True, now=220)
            self.assertEqual(pending["event"], "reconnected_pending")
            tracker.mark_recovery_notice_sent()
            self.assertIsNone(tracker.observe(True, now=250))


    def test_disconnect_notice_retries_after_app_restart_until_marked_sent(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "state.json"
            first = ConnectionOutageTracker(path, failure_threshold=1)
            self.assertEqual(first.observe(False, now=100)["event"], "disconnected")

            restarted = ConnectionOutageTracker(path, failure_threshold=1)
            pending = restarted.observe(False, now=130)
            self.assertEqual(pending["event"], "disconnected_pending")
            restarted.mark_disconnect_notice_sent()
            self.assertIsNone(restarted.observe(False, now=160))

    def test_sent_disconnect_notice_is_not_repeated_after_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "state.json"
            first = ConnectionOutageTracker(path, failure_threshold=1)
            first.observe(False, now=100)
            first.mark_disconnect_notice_sent()

            restarted = ConnectionOutageTracker(path, failure_threshold=1)
            self.assertIsNone(restarted.observe(False, now=130))

    def test_outage_survives_app_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "state.json"
            first = ConnectionOutageTracker(path, failure_threshold=1)
            self.assertEqual(first.observe(False, now=100)["event"], "disconnected")
            second = ConnectionOutageTracker(path, failure_threshold=1)
            up = second.observe(True, now=160)
            self.assertEqual(up["event"], "reconnected")
            self.assertEqual(up["duration_seconds"], 60)
            second.mark_recovery_notice_sent()
            self.assertIsNone(second.observe(True, now=190))

    def test_recovery_notice_remains_pending_until_marked_sent(self):
        with tempfile.TemporaryDirectory() as directory:
            tracker = ConnectionOutageTracker(Path(directory) / "state.json", failure_threshold=1)
            tracker.observe(False, now=100)
            tracker.mark_disconnect_notice_sent()
            tracker.observe(True, now=160)
            pending = tracker.observe(True, now=190)
            self.assertEqual(pending["event"], "reconnected_pending")
            self.assertEqual(pending["duration_seconds"], 60)
            tracker.mark_recovery_notice_sent()
            self.assertIsNone(tracker.observe(True, now=220))


if __name__ == "__main__":
    unittest.main()
