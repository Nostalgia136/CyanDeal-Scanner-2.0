import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from telegram_channel_watcher import ChannelPost, TelegramChannelWatcher


class TelegramAlertFormatTests(unittest.TestCase):
    def test_photo_caption_orders_classification_then_unchanged_original_and_source(self):
        with tempfile.TemporaryDirectory() as folder:
            watcher = TelegramChannelWatcher(Path(folder) / "state.json", channels=())
            original = "Tai nghe giảm sâu 50%\nGiá tốt trong hôm nay và đủ điều kiện áp dụng."
            post = ChannelPost(
                post_id=123, text=original,
                photo_url="https://cdn.example/product.jpg",
                links=["https://www.lazada.vn/products/headphone-a-i123.html"],
                channel_username="dealchannel", channel_label="Kênh Deal",
            )
            with (
                patch("telegram_channel_watcher.send_photo") as photo,
                patch("telegram_channel_watcher.send_message") as send,
            ):
                sent = watcher._relay_post(post, "TOKEN", "-1001", watcher=watcher, kind="deal")
            self.assertTrue(sent)
            photo.assert_called_once()
            caption = photo.call_args.args[3]
            self.assertTrue(caption.startswith("Tai nghe giảm sâu 50%"))
            self.assertIn("Tai nghe giảm sâu 50%", caption)
            self.assertIn("🍀", caption)
            self.assertIn("https://t.me/dealchannel/123", caption)
            send.assert_not_called()
            self.assertNotIn("MUA NGAY", caption)
            self.assertNotIn("Xem thêm", caption)

    def test_text_only_post_keeps_classification_then_original_and_source_link(self):
        with tempfile.TemporaryDirectory() as folder:
            watcher = TelegramChannelWatcher(Path(folder) / "state.json", channels=())
            original = "Mô tả deal ngắn\nGiảm 35%"
            post = ChannelPost(
                post_id=456, text=original, links=[],
                channel_username="dealchannel", channel_label="Kênh Deal",
            )
            with patch("telegram_channel_watcher.send_message", return_value={"ok": True}) as send:
                watcher._relay_post(post, "TOKEN", "-1001", kind="deal")
            message = send.call_args.args[2]
            self.assertTrue(message.startswith("Mô tả deal ngắn"))
            self.assertIn("Mô tả deal ngắn", message)
            self.assertIn("🍀", message)
            self.assertIn("https://t.me/dealchannel/456", message)
            self.assertNotIn("MUA NGAY", message)
            self.assertNotIn("Xem thêm", message)


if __name__ == "__main__":
    unittest.main()
