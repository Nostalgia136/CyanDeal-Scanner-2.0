import tempfile
import unittest
from pathlib import Path
from desktop_app import validate_start_mode

class StartupModeTests(unittest.TestCase):
    def test_live_tinyfish_does_not_require_existing_feed(self):
        cfg = {"bot_token": "token", "chat_id": "123", "tinyfish_api_key": "key"}
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(validate_start_mode(cfg, Path(folder) / "not-created-yet.csv"), "tinyfish")

    def test_feed_mode_requires_valid_feed(self):
        cfg = {"bot_token": "token", "chat_id": "123"}
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "feed.json"
            path.write_text('{"lazada": []}', encoding="utf-8")
            self.assertEqual(validate_start_mode(cfg, path), "feed")

    def test_telegram_only_mode_does_not_require_feed(self):
        cfg = {"bot_token": "token", "chat_id": "123", "tinyfish_api_key": "key"}
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(
                validate_start_mode(
                    cfg, Path(folder) / "missing.csv", tinyfish_disabled=True
                ),
                "telegram_only",
            )

    def test_telegram_required_for_both_modes(self):
        cfg = {"tinyfish_api_key": "key"}
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaisesRegex(ValueError, "Telegram"):
                validate_start_mode(cfg, Path(folder) / "unused.csv")

if __name__ == "__main__":
    unittest.main()
