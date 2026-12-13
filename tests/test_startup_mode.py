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

    def test_multi_device_without_coordinator_cannot_fall_back_to_local_scan(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from desktop_app import CyanDealApp

        app = object.__new__(CyanDealApp)
        app.sync_service = SimpleNamespace(sync_enabled=True)
        app.sync_coordinator = None
        with patch("desktop_app.messagebox.showwarning") as warning:
            with patch.object(app, "_start_local_scan") as local_start:
                app.start()
                local_start.assert_not_called()
            warning.assert_called_once()
    def test_single_device_without_sync_still_starts_locally(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        from desktop_app import CyanDealApp

        app = object.__new__(CyanDealApp)
        app.sync_service = SimpleNamespace(sync_enabled=False)
        app.sync_coordinator = None
        with patch.object(app, "_start_local_scan") as local_start:
            app.start()
        local_start.assert_called_once()


if __name__ == "__main__":
    unittest.main()
