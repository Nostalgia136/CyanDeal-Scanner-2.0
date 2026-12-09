import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from telegram_channel_watcher import ChannelPost, TelegramChannelWatcher


class TelegramAlertFormatTests(unittest.TestCase):
    def test_photo_and_complete_original_text_are_relayed_with_source_link(self):
        with tempfile.TemporaryDirectory() as folder:
            watcher = TelegramChannelWatcher(Path(folder) / "state.json", channels=())
            original = "Tai nghe giảm sâu 50%\\nGiá tốt trong hôm nay và đủ điều kiện áp dụng."
            post = ChannelPost(
                post_id=123, text=original,
                photo_url="https://cdn.example/product.jpg",
                links=["https://www.lazada.vn/products/headphone-a-i123.html"],
                channel_username="dealchannel", channel_label="Kênh Deal",
            )
            with (
                patch("telegram_channel_watcher.send_photo") as photo,
                patch("telegram_channel_watcher.send_message", return_value={"ok": True}) as send,
            ):
                sent = watcher._relay_post(post, "TOKEN", "-1001", watcher=watcher, kind="deal")
            self.assertTrue(sent)
            photo.assert_called_once_with(
                "TOKEN", "-1001", "https://cdn.example/product.jpg", "🎟️ Deal giảm 50%\\n📣 Kênh Deal"
            )
            message = send.call_args.args[2]
            self.assertIn(original, message)
            self.assertIn("🔗 Xem bài gốc tại kênh: https://t.me/dealchannel/123", message)
            self.assertNotIn("MUA NGAY", message)
            self.assertIsNone(send.call_args.kwargs.get("keyboard"))

    def test_multiple_product_links_do_not_create_purchase_buttons(self):
        with tempfile.TemporaryDirectory() as folder:
            watcher = TelegramChannelWatcher(Path(folder) / "state.json", channels=())
            post = ChannelPost(
                post_id=124, text="Combo phụ kiện công nghệ\\nGiảm 40%.",
                photo_url="https://cdn.example/combo.jpg",
                links=["https://www.lazada.vn/products/item-a", "https://shopee.vn/item-b"],
                channel_username="dealchannel", channel_label="Kênh Deal",
            )
            with (
                patch("telegram_channel_watcher.send_photo") as photo,
                patch("telegram_channel_watcher.send_message", return_value={"ok": True}) as send,
            ):
                watcher._relay_post(post, "TOKEN", "-1001", kind="deal")
            photo.assert_called_once()
            self.assertIn("Combo phụ kiện công nghệ", send.call_args.args[2])
            self.assertIsNone(send.call_args.kwargs.get("keyboard"))

    def test_text_only_post_keeps_complete_content_and_original_post_link(self):
        with tempfile.TemporaryDirectory() as folder:
            watcher = TelegramChannelWatcher(Path(folder) / "state.json", channels=())
            original = "Mô tả deal ngắn\\nGiảm 35%"
            post = ChannelPost(
                post_id=456, text=original, links=[],
                channel_username="dealchannel", channel_label="Kênh Deal",
            )
            with patch("telegram_channel_watcher.send_message", return_value={"ok": True}) as send:
                watcher._relay_post(post, "TOKEN", "-1001", kind="deal")
            message = send.call_args.args[2]
            self.assertIn(original, message)
            self.assertIn("🔗 Xem bài gốc tại kênh: https://t.me/dealchannel/456", message)
            self.assertIsNone(send.call_args.kwargs.get("keyboard"))


if __name__ == "__main__":
    unittest.main()
