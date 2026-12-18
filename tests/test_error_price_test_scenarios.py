import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from error_price_test_scenarios import (
    ERROR_PRICE_ALERT_TEXT,
    ERROR_PRICE_PUSH_COUNT,
    ERROR_PRICE_PUSH_OFFSETS_SECONDS,
    filter_matrix,
    reminder_contract,
)
from telegram_channel_watcher import (
    ChannelPost,
    ERROR_PRICE_ALERT_OFFSETS_SECONDS as PRODUCTION_ALERT_OFFSETS,
    ERROR_PRICE_ALERT_TEXT as PRODUCTION_ALERT_TEXT,
    TelegramChannelWatcher,
    deal_marker,
    error_price_signal,
)


class SyntheticErrorPriceScenarioTests(unittest.TestCase):
    def test_filter_matrix_matches_agreed_thresholds(self):
        results = filter_matrix(error_price_signal)
        self.assertEqual(len(results), 12)
        self.assertTrue(all(row["passed"] for row in results), results)

    def test_alert_chain_has_five_pushes_inside_one_minute(self):
        self.assertEqual(ERROR_PRICE_PUSH_COUNT, 5)
        self.assertEqual(PRODUCTION_ALERT_OFFSETS, ERROR_PRICE_PUSH_OFFSETS_SECONDS)
        self.assertEqual(ERROR_PRICE_PUSH_OFFSETS_SECONDS, (0, 12, 24, 36, 48))
        self.assertEqual(reminder_contract(), {
            "offsets_seconds": [0, 12, 24, 36, 48],
            "push_count": 5,
            "window_seconds": 60,
            "first_phrase_only_starts_quiet_gate": True,
            "next_phrase_after_60_seconds_triggers": True,
        })

    def test_error_price_message_exactly_matches_approved_text(self):
        self.assertEqual(
            ERROR_PRICE_ALERT_TEXT,
            "<b>LỖI GIÁ, LỖI GIÁ, LỖI GIÁ, LỖI GIÁ, LỖI GIÁ</b>\n"
            "💥💥💥💥💥\n"
            "💥💥💥💥💥\n"
            "💥💥💥💥💥",
        )
        self.assertEqual(ERROR_PRICE_ALERT_TEXT.count("💥"), 15)
        self.assertEqual(PRODUCTION_ALERT_TEXT, ERROR_PRICE_ALERT_TEXT)

    def test_final_markers_follow_product_and_voucher_content(self):
        self.assertEqual(deal_marker("Tai nghe UGREEN giảm 40%", "deal"), "🍀")
        self.assertEqual(deal_marker("Mã giảm 100K toàn sàn", "deal"), "🎁")
        self.assertEqual(deal_marker("Tai nghe UGREEN có voucher giảm 100K", "deal"), "🍀🎁")
        self.assertEqual(deal_marker("Tai nghe UGREEN có voucher", "error"), "💥🎁")
        self.assertEqual(deal_marker("Tai nghe UGREEN", "error"), "💥")

    def test_first_literal_phrase_only_starts_quiet_gate_second_after_minute_triggers(self):
        with tempfile.TemporaryDirectory() as folder:
            watcher = TelegramChannelWatcher(Path(folder) / "watcher-state.json")
            with patch.object(watcher, "_send_error_price_signal") as send_alert:
                with patch.object(watcher, "_ensure_error_price_reminder_worker"):
                    with patch("telegram_channel_watcher.time.time", side_effect=[1000, 1030, 1061]):
                        self.assertFalse(watcher._start_error_price_reminder("token", "main", "error"))
                        self.assertFalse(watcher._start_error_price_reminder("token", "main", "error"))
                        self.assertTrue(watcher._start_error_price_reminder("token", "main", "error"))
                send_alert.assert_called_once()


    def test_relay_keeps_source_text_link_and_marker_at_end_without_inventing_error_phrase(self):
        post = ChannelPost(
            post_id=321,
            text="Tai nghe UGREEN giảm 75%",
            channel_username="gocsandeal",
            channel_label="Góc Săn Deal",
        )
        with patch("telegram_channel_watcher.send_message") as send:
            self.assertTrue(TelegramChannelWatcher._relay_post(
                post, "token", "main", kind="error", error_chat_id="error"
            ))
        message = send.call_args.args[2]
        self.assertTrue(message.startswith("Tai nghe UGREEN giảm 75%"))
        self.assertIn("https://t.me/gocsandeal/321", message)
        self.assertTrue(message.rstrip().endswith("💥"))
        self.assertNotIn("LỖI GIÁ", message)
        self.assertEqual(send.call_args.args[1], "error")

    def test_photo_is_sent_first_with_original_text_and_final_marker_in_caption(self):
        post = ChannelPost(
            post_id=324,
            text="Tai nghe UGREEN giảm 40%",
            photo_url="https://example.com/product.jpg",
            channel_username="gocsandeal",
            channel_label="Góc Săn Deal",
        )
        with patch("telegram_channel_watcher.send_photo") as send_photo:
            TelegramChannelWatcher._relay_post(
                post, "token", "main", kind="deal"
            )
        caption = send_photo.call_args.args[3]
        self.assertTrue(caption.startswith("Tai nghe UGREEN giảm 40%"))
        self.assertIn("https://t.me/gocsandeal/324", caption)
        self.assertTrue(caption.rstrip().endswith("🍀"))

    def test_relay_bolds_only_phrase_that_exists_in_original_post(self):
        post = ChannelPost(
            post_id=322,
            text="🚨 LỖI GIÁ! Tai nghe UGREEN",
            channel_username="gocsandeal",
            channel_label="Góc Săn Deal",
        )
        with patch("telegram_channel_watcher.send_message") as send:
            TelegramChannelWatcher._relay_post(
                post, "token", "main", kind="error", error_chat_id="error"
            )
        message = send.call_args.args[2]
        self.assertIn("<b>LỖI GIÁ</b>", message)
        self.assertTrue(message.rstrip().endswith("💥"))

    def test_error_group_send_failure_falls_back_to_normal_group(self):
        post = ChannelPost(
            post_id=323,
            text="Tai nghe UGREEN giảm 75%",
            channel_username="gocsandeal",
            channel_label="Góc Săn Deal",
        )
        with patch(
            "telegram_channel_watcher.send_message",
            side_effect=[RuntimeError("error group unavailable"), {"ok": True}],
        ) as send:
            self.assertTrue(TelegramChannelWatcher._relay_post(
                post, "token", "main", kind="error", error_chat_id="error"
            ))
        self.assertEqual(send.call_count, 2)
        self.assertEqual(send.call_args_list[0].args[1], "error")
        self.assertEqual(send.call_args_list[1].args[1], "main")

    def test_discount_percentage_alone_never_triggers_literal_phrase_gate(self):
        self.assertFalse(TelegramChannelWatcher._literal_loi_gia("Tai nghe giảm 90%"))
        self.assertFalse(TelegramChannelWatcher._literal_loi_gia("Có phải lỗi giá không?"))
        self.assertTrue(TelegramChannelWatcher._literal_loi_gia("🚨 LỖI GIÁ tai nghe UGREEN"))



    def test_usage_and_product_spec_percentages_are_not_discounts(self):
        from telegram_channel_watcher import voucher_discount_percent
        self.assertEqual(voucher_discount_percent("Giảm 50%, mã đã dùng 90%"), 50)
        self.assertEqual(voucher_discount_percent("Mã đã dùng 90%"), None)
        self.assertEqual(voucher_discount_percent("Đã sử dụng 80% voucher"), None)
        self.assertEqual(voucher_discount_percent("Pin còn 80%"), None)
        self.assertEqual(voucher_discount_percent("Dung lượng pin 90%"), None)
        self.assertEqual(voucher_discount_percent("Hoàn thành 75%"), None)

if __name__ == "__main__":
    unittest.main()
