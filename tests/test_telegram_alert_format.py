import io
import json
import unittest
import urllib.parse
from unittest.mock import patch

from telegram_sender import send_photo, send_rich_alert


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
    def test_legacy_photo_sender_still_accepts_callback_buttons(self):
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

    def test_rich_alert_uses_native_html_details_disclosure(self):
        response = _Response(json.dumps({
            "ok": True, "result": {"message_id": 11}
        }).encode())
        with patch("telegram_sender.urllib.request.urlopen", return_value=response) as open_url:
            result = send_rich_alert(
                "TOKEN", "-100123", "Deal ngắn",
                "Mô tả đầy đủ\n🔗 Bài gốc: https://t.me/deal/123",
                photo_url="https://cdn.example/product.jpg",
                keyboard=[[{"text": "🛒 MUA NGAY", "url": "https://shop.example/item"}]],
            )
        self.assertTrue(result["ok"])
        payload = dict(
            part.split("=", 1)
            for part in open_url.call_args.args[0].data.decode().split("&")
        )
        rich = json.loads(urllib.parse.unquote_plus(payload["rich_message"]))
        self.assertIn("html", rich)
        self.assertNotIn("markdown", rich)
        self.assertIn("<details><summary>📖 Xem thêm</summary>", rich["html"])
        self.assertIn("<p>Mô tả đầy đủ<br>🔗 Bài gốc:", rich["html"])
        self.assertEqual(rich["media"][0]["media"]["type"], "photo")
        self.assertEqual(rich["media"][0]["media"]["media"], "https://cdn.example/product.jpg")
        self.assertNotIn("more:", urllib.parse.unquote_plus(payload["reply_markup"]))

    def test_alert_has_one_purchase_button_and_expanded_details(self):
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
            buy_buttons = [b for row in keyboard for b in row if b["text"] == "🛒 MUA NGAY"]
            more_buttons = [b for row in keyboard for b in row if b["text"] == "📖 Xem thêm"]
            self.assertEqual(len(buy_buttons), 1)
            self.assertTrue(buy_buttons[0]["callback_data"].startswith("buy:"))
            self.assertEqual(len(more_buttons), 1)
            self.assertTrue(more_buttons[0]["callback_data"].startswith("more:"))
            detail_key = buy_buttons[0]["callback_data"].split(":", 1)[1]
            expanded = watcher.get_expanded_notification(detail_key)
            self.assertIn("Tai nghe giảm sâu 50%", expanded)
            self.assertIn("🔗 Bài gốc: https://t.me/dealchannel/123", expanded)
            self.assertIn("1. https://www.lazada.vn/products/headphone-a-i123.html", expanded)
            self.assertIn("2. https://shopee.vn/headphone-b", expanded)
            self.assertEqual(
                watcher.get_purchase_links(detail_key),
                ["https://www.lazada.vn/products/headphone-a-i123.html", "https://shopee.vn/headphone-b"],
            )

    def test_compact_notification_places_original_link_under_description(self):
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
            with patch("telegram_channel_watcher.send_message", return_value={"ok": True}) as send:
                watcher._relay_post(post, "TOKEN", "-1001", watcher=watcher, kind="deal")
            summary = send.call_args.args[2]
            self.assertIn("Mô tả deal ngắn\n🔥 Deal công nghệ", summary)
            self.assertIn("🔗 Bài gốc: https://t.me/dealchannel/456", summary)
            self.assertLess(summary.index("Mô tả deal ngắn"), summary.index("🔗 Bài gốc:"))


if __name__ == "__main__":
    unittest.main()
