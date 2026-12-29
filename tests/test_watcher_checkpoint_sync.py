import tempfile
import unittest
from pathlib import Path

from telegram_channel_watcher import TelegramChannelWatcher


class WatcherCheckpointTests(unittest.TestCase):
    def test_synchronize_state_merges_cloud_checkpoint_without_dropping_local_metadata(self):
        with tempfile.TemporaryDirectory() as folder:
            watcher = TelegramChannelWatcher(Path(folder) / "watcher.json")
            watcher._write_state({
                "channels": {"local": {"last_seen_id": 12}},
                "literal_error_gate_started_at": 100,
                "local_only_setting": "keep-me",
            })

            class FakeSynchronizer:
                def initialize(self, local_state, *, allow_initialize):
                    self.assert_allowed = allow_initialize
                    return {
                        **local_state,
                        "channels": {
                            **local_state.get("channels", {}),
                            "remote": {"last_seen_id": 99},
                        },
                        "sent_fingerprints": {"fingerprint": 123},
                    }

            merged = watcher.synchronize_state(FakeSynchronizer())
            self.assertEqual(merged["channels"]["local"]["last_seen_id"], 12)
            self.assertEqual(merged["channels"]["remote"]["last_seen_id"], 99)
            self.assertEqual(merged["sent_fingerprints"]["fingerprint"], 123)
            self.assertEqual(merged["local_only_setting"], "keep-me")
            self.assertEqual(watcher.export_state()["literal_error_gate_started_at"], 100)


if __name__ == "__main__":
    unittest.main()
