import unittest

from error_price_test_scenarios import (
    ERROR_PRICE_ALERT_TEXT,
    ERROR_PRICE_PUSH_COUNT,
    ERROR_PRICE_PUSH_OFFSETS_SECONDS,
    filter_matrix,
    reminder_contract,
)
from telegram_channel_watcher import error_price_signal


class SyntheticErrorPriceScenarioTests(unittest.TestCase):
    def test_filter_matrix_matches_agreed_thresholds(self):
        results = filter_matrix(error_price_signal)
        self.assertEqual(len(results), 8)
        self.assertTrue(all(row["passed"] for row in results), results)

    def test_error_price_reminder_contract_is_five_pushes_one_minute_apart(self):
        self.assertEqual(ERROR_PRICE_PUSH_COUNT, 5)
        self.assertEqual(ERROR_PRICE_PUSH_OFFSETS_SECONDS, (0, 60, 120, 180, 240))
        self.assertEqual(reminder_contract(), {
            "offsets_seconds": [0, 60, 120, 180, 240],
            "push_count": 5,
            "window_seconds": 300,
            "duplicate_block_seconds": 300,
            "new_distinct_deal_immediate": True,
        })

    def test_error_price_message_uses_html_bold_and_exact_fifteen_blast_icons(self):
        lines = ERROR_PRICE_ALERT_TEXT.splitlines()
        self.assertEqual(
            lines[0],
            "<b>LỖI GIÁ, LỖI GIÁ, LỖI GIÁ, LỖI GIÁ, LỖI GIÁ</b>",
        )
        self.assertEqual(lines[1], "💥" * 15)
        self.assertEqual(lines[1].count("💥"), 15)


if __name__ == "__main__":
    unittest.main()
