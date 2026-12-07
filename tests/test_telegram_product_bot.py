import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from telegram_product_bot import TelegramProductLinkBot


class TelegramProductBotTests(unittest.TestCase):
    def test_only_allowlisted_chat_can_trigger_product_analysis(self):
        with tempfile.TemporaryDirectory() as tmp:
            bot = TelegramProductLinkBot(Path(tmp) / "state.json", ["12345"])
            updates = [
                {
                    "update_id": 10,
                    "message": {
                        "chat": {"id": 99999},
                        "text": "https://shopee.vn/item-i.123456789",
                    },
                },
                {
                    "update_id": 11,
                    "message": {
                        "chat": {"id": 12345},
                        "text": "https://shopee.vn/item-i.123456789",
                    },
                },
            ]
            replies = []
            analyzed = []

            def fake_api(_token, method, _payload, timeout=15):
                self.assertEqual(method, "getUpdates")
                return {"ok": True, "result": updates}

            def fake_send(_token, chat_id, message, **_kwargs):
                replies.append((str(chat_id), message))
                return {"ok": True}

            with patch.object(TelegramProductLinkBot, "_api", side_effect=fake_api), patch(
                "telegram_product_bot.send_message", side_effect=fake_send
            ):
                count = bot.poll_once(
                    "fake-token",
                    lambda url: analyzed.append(url) or "Kết quả phân tích",
                )

            self.assertEqual(count, 2)
            self.assertEqual(analyzed, ["https://shopee.vn/item-i.123456789"])
            self.assertTrue(any("chưa được cấp quyền" in msg for _, msg in replies))
            self.assertTrue(Path(tmp, "state.json").exists())


if __name__ == "__main__":
    unittest.main()
