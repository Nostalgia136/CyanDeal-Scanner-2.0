import unittest
from desktop_app import validate_start_mode


class StartupModeTests(unittest.TestCase):
    def test_telegram_only_mode_never_requires_feed_or_tinyfish(self):
        cfg = {"bot_token": "token", "chat_id": "123", "tinyfish_api_key": "legacy"}
        self.assertEqual(validate_start_mode(cfg), "telegram_only")

    def test_telegram_credentials_are_required(self):
        with self.assertRaisesRegex(ValueError, "Telegram"):
            validate_start_mode({"bot_token": "token"})

    def test_feed_and_tinyfish_settings_do_not_change_mode(self):
        cfg = {
            "bot_token": "token",
            "chat_id": "123",
            "tinyfish_api_key": "legacy",
            "feed_path": "old-feed.csv",
        }
        self.assertEqual(validate_start_mode(cfg), "telegram_only")


if __name__ == "__main__":
    unittest.main()
