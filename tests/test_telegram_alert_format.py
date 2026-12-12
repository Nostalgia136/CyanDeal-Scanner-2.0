import io
import json
import unittest
import urllib.parse
from unittest.mock import patch

from telegram_sender import send_photo


class _Response:
    def __init__(self, body):
        self.body = body
        self.headers = {"Content-Type": "application/json"}

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self, *_args):
        return self.body


class TelegramKeyboardTests(unittest.TestCase):
    def test_photo_accepts_multiple_product_buttons_and_expand_callback(self):
        response = _Response(json.dumps({
            "ok": True, "result": {"message_id": 10}
        }).encode())
        keyboard = [
            [{"text": "🛒 MUA NGAY", "url": "https://www.lazada.vn/item-one"}],
            [{"text": "🛒 MUA NGAY", "url": "https://shopee.vn/item-two"}],
            [{"text": "📖 Xem thêm", "callback_data": "more:abc123"}],
        ]
        with patch("telegram_sender.urllib.request.urlopen", return_value=response) as open_url:
            result = send_photo(
                "TOKEN", "-100123", "https://cdn.example/image.jpg",
                "Deal ngắn", keyboard=keyboard,
            )
        self.assertTrue(result["ok"])
        payload = dict(
            part.split("=", 1)
            for part in open_url.call_args.args[0].data.decode().split("&")
        )
        markup = json.loads(urllib.parse.unquote_plus(payload["reply_markup"]))
        self.assertEqual(len(markup["inline_keyboard"]), 3)
        self.assertEqual(markup["inline_keyboard"][2][0]["callback_data"], "more:abc123")

    def test_alert_has_each_product_button_and_expand_button(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from telegram_channel_watcher import ChannelPost, TelegramChannelWatcher

        with tempfile.TemporaryDirectory() as folder:
            watcher = TelegramChannelWatcher(Path(folder) / "state.json", channels=())
            post = ChannelPost(
                post_id=123,
                text="Tai nghe giảm sâu 50%\nGiá tốt trong hôm nay",
                photo_url="https://cdn.example/product.jpg",
                links=[
                    "https://www.lazada.vn/products/headphone-a-i123.html",
                    "https://shopee.vn/headphone-b",
                    "https://t.me/somechannel/123",
                ],
                channel_username="dealchannel",
                channel_label="Kênh Deal",
            )
            with patch("telegram_channel_watcher.send_photo", return_value={"ok": True}) as send:
                sent = watcher._relay_post(post, "TOKEN", "-1001", watcher=watcher, kind="deal")
            self.assertTrue(sent)
            keyboard = send.call_args.kwargs["keyboard"]
            self.assertEqual(len(keyboard), 3)
            self.assertEqual(keyboard[0][0]["text"], "🛒 MUA NGAY")
            self.assertEqual(keyboard[1][0]["text"], "🛒 MUA NGAY")
            self.assertEqual(keyboard[2][0]["text"], "📖 Xem thêm")
            detail_key = keyboard[2][0]["callback_data"].split(":", 1)[1]
            expanded = watcher.get_expanded_notification(detail_key)
            self.assertIn("Tai nghe giảm sâu 50%", expanded)
            self.assertIn("🔗 Bài gốc: https://t.me/dealchannel/123", expanded)
            self.assertIn("1. https://www.lazada.vn/products/headphone-a-i123.html", expanded)
            self.assertIn("2. https://shopee.vn/headphone-b", expanded)

    def test_compact_notification_keeps_title_first_and_classification_at_end(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from telegram_channel_watcher import ChannelPost, TelegramChannelWatcher

        with tempfile.TemporaryDirectory() as folder:
            watcher = TelegramChannelWatcher(Path(folder) / "state.json", channels=())
            post = ChannelPost(
                post_id=456, text="Mô tả deal ngắn", photo_url="https://cdn.example/p.jpg",
                links=[], channel_username="dealchannel", channel_label="Kênh Deal",
            )
            with patch("telegram_channel_watcher.send_photo", return_value={"ok": True}) as send:
                watcher._relay_post(post, "TOKEN", "-1001", watcher=watcher, kind="deal")
            caption = send.call_args.args[3]
            self.assertTrue(caption.startswith("Mô tả deal ngắn"))
            self.assertIn("🔗 Bài gốc: https://t.me/dealchannel/456", caption)
            self.assertTrue(caption.rstrip().endswith("🍀"))
            self.assertLess(caption.index("Mô tả deal ngắn"), caption.index("📂"))
            self.assertLess(caption.index("📂"), caption.index("🔗 Bài gốc:"))


if __name__ == "__main__":
    unittest.main()
