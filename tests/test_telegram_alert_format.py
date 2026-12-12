import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from telegram_channel_watcher import ChannelPost, TelegramChannelWatcher


class TelegramAlertFormatTests(unittest.TestCase):
    def test_photo_caption_keeps_original_and_puts_classification_at_end(self):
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
            self.assertTrue(caption.endswith("\n\n🍀"))
            self.assertIn(original, caption)
            self.assertIn("https://t.me/dealchannel/123", caption)
            send.assert_not_called()
            self.assertNotIn("MUA NGAY", caption)
            self.assertNotIn("Xem thêm", caption)

    def test_text_only_post_keeps_original_and_puts_classification_at_end(self):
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
            self.assertTrue(message.endswith("\n\n🍀"))
            self.assertIn(original, message)
            self.assertIn("https://t.me/dealchannel/456", message)
            self.assertNotIn("MUA NGAY", message)
            self.assertNotIn("Xem thêm", message)



    def test_marker_priority_and_explicit_loi_gia_formatting(self):
        cases = (
            ("Tai nghe giảm 70%", "error", "💥"),
            ("Tai nghe có voucher giảm 35%", "voucher", "🎁"),
            ("Tai nghe giảm 35%", "deal", "🍀"),
            ("Tai nghe Sony - LỖI GIÁ chỉ còn 199K", "error", "💥💥💥💥💥"),
        )
        for text, kind, marker in cases:
            with self.subTest(text=text), tempfile.TemporaryDirectory() as folder:
                watcher = TelegramChannelWatcher(Path(folder) / "state.json", channels=())
                with patch("telegram_channel_watcher.send_message", return_value={"ok": True}) as send:
                    watcher._relay_post(
                        ChannelPost(post_id=789, text=text, channel_username="dealchannel"),
                        "TOKEN", "-1001", watcher=watcher, kind=kind,
                    )
                message = send.call_args.args[2]
                self.assertTrue(message.rstrip().endswith(marker))
                if "LỖI GIÁ" in text:
                    self.assertIn("<b>LỖI GIÁ</b>", message)

    def test_explicit_loi_gia_starts_three_alerts_in_both_groups_and_cooldown(self):
        with tempfile.TemporaryDirectory() as folder:
            watcher = TelegramChannelWatcher(Path(folder) / "state.json", channels=())
            with patch("telegram_channel_watcher.send_message", return_value={"ok": True}) as send:
                self.assertTrue(watcher._start_error_price_reminder(
                    "TOKEN", "normal-chat", "error-chat", now=1000
                ))
                self.assertEqual(
                    [call.args[1] for call in send.call_args_list],
                    ["normal-chat", "error-chat"],
                )
                self.assertFalse(watcher._start_error_price_reminder(
                    "TOKEN", "normal-chat", "error-chat", now=1100
                ))
                self.assertEqual(watcher._send_due_error_price_reminders(
                    "TOKEN", "normal-chat", "error-chat", now=1299
                ), 0)
                self.assertEqual(watcher._send_due_error_price_reminders(
                    "TOKEN", "normal-chat", "error-chat", now=1300
                ), 1)
                self.assertEqual(watcher._send_due_error_price_reminders(
                    "TOKEN", "normal-chat", "error-chat", now=1600
                ), 1)
                self.assertEqual(send.call_count, 6)
                self.assertFalse(watcher._start_error_price_reminder(
                    "TOKEN", "normal-chat", "error-chat", now=1899
                ))
                self.assertTrue(watcher._start_error_price_reminder(
                    "TOKEN", "normal-chat", "error-chat", now=1900
                ))
                self.assertEqual(send.call_count, 8)

if __name__ == "__main__":
    unittest.main()
