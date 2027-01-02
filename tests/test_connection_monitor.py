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
            self.assertIsNone(tracker.observe(True, now=220))

    def test_outage_survives_app_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "state.json"
            first = ConnectionOutageTracker(path, failure_threshold=1)
            self.assertEqual(first.observe(False, now=100)["event"], "disconnected")
            second = ConnectionOutageTracker(path, failure_threshold=1)
            up = second.observe(True, now=160)
            self.assertEqual(up["event"], "reconnected")
            self.assertEqual(up["duration_seconds"], 60)


if __name__ == "__main__":
    unittest.main()
