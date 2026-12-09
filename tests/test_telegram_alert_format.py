import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from telegram_channel_watcher import ChannelPost, TelegramChannelWatcher


class TelegramAlertFormatTests(unittest.TestCase):
    def test_alert_sends_complete_text_without_expansion_callback(self):
        with tempfile.TemporaryDirectory() as folder:
            watcher = TelegramChannelWatcher(Path(folder) / "state.json", channels=())
            post = ChannelPost(
                post_id=123,
                text="Tai nghe giảm sâu 50%\\nGiá tốt trong hôm nay và đủ điều kiện áp dụng.",
                photo_url="https://cdn.example/product.jpg",
                links=["https://www.lazada.vn/products/headphone-a-i123.html"],
                channel_username="dealchannel",
                channel_label="Kênh Deal",
            )
            with (
                patch("telegram_channel_watcher.send_photo") as send_photo,
                patch("telegram_channel_watcher.send_message", return_value={"ok": True}) as send,
            ):
                sent = watcher._relay_post(post, "TOKEN", "-1001", watcher=watcher, kind="deal")
            self.assertTrue(sent)
            send_photo.assert_not_called()
            message = send.call_args.args[2]
            self.assertIn("Tai nghe giảm sâu 50%", message)
            self.assertIn("🎟️ Deal giảm 50%", message)
            self.assertIn("Giá tốt trong hôm nay", message)
            keyboard = send.call_args.kwargs["keyboard"]
            self.assertEqual(keyboard, [[{
                "text": "🛒 MUA NGAY",
                "url": "https://www.lazada.vn/products/headphone-a-i123.html",
            }]])
            self.assertFalse(any(
                "callback_data" in button
                for row in keyboard for button in row
            ))

    def test_multiple_product_links_each_get_a_direct_purchase_button(self):
        with tempfile.TemporaryDirectory() as folder:
            watcher = TelegramChannelWatcher(Path(folder) / "state.json", channels=())
            post = ChannelPost(
                post_id=124,
                text="Combo phụ kiện công nghệ\\nGiảm 40% cho nhiều lựa chọn.",
                links=[
                    "https://www.lazada.vn/products/item-a",
                    "https://shopee.vn/item-b",
                    "https://t.me/somechannel/123",
                ],
                channel_username="dealchannel",
                channel_label="Kênh Deal",
            )
            with patch("telegram_channel_watcher.send_message", return_value={"ok": True}) as send:
                watcher._relay_post(post, "TOKEN", "-1001", watcher=watcher, kind="deal")
            buttons = [
                button for row in send.call_args.kwargs["keyboard"] for button in row
            ]
            self.assertEqual(len(buttons), 2)
            self.assertEqual(
                [button["url"] for button in buttons],
                ["https://www.lazada.vn/products/item-a", "https://shopee.vn/item-b"],
            )
            self.assertEqual([button["text"] for button in buttons], [
                "🛒 MUA NGAY 1", "🛒 MUA NGAY 2",
            ])

    def test_original_post_link_is_preserved_below_full_description(self):
        with tempfile.TemporaryDirectory() as folder:
            watcher = TelegramChannelWatcher(Path(folder) / "state.json", channels=())
            post = ChannelPost(
                post_id=456, text="Mô tả deal ngắn\\nGiảm 35%",
                links=[], channel_username="dealchannel", channel_label="Kênh Deal",
            )
            with patch("telegram_channel_watcher.send_message", return_value={"ok": True}) as send:
                watcher._relay_post(post, "TOKEN", "-1001", watcher=watcher, kind="deal")
            message = send.call_args.args[2]
            self.assertIn("Mô tả deal ngắn", message)
            self.assertIn("🎟️ Deal giảm 35%", message)
            self.assertIn("🔗 Bài gốc: https://t.me/dealchannel/456", message)
            self.assertLess(message.index("Mô tả deal ngắn"), message.index("🔗 Bài gốc:"))


if __name__ == "__main__":
    unittest.main()
