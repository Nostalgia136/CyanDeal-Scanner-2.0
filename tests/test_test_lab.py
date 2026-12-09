import unittest

from test_lab import build_preview, rule_self_test


class TestLabProductionRendererTests(unittest.TestCase):
    def test_normal_deal_title_is_first_and_discount_is_second(self):
        data = build_preview("deal")
        self.assertEqual(data["kind"], "deal")
        self.assertTrue(data["caption"].startswith("🎟️ Deal giảm 35%\\n"))
        self.assertEqual(data["original_text"], "Tai nghe Bluetooth Anker Soundcore\\nGiảm 35% hôm nay.\\nChống ồn chủ động, pin lâu, phù hợp nghe nhạc và làm việc.")
        self.assertEqual(data["buy_button_count"], 0)

    def test_error_price_title_is_first_and_error_badge_is_second(self):
        data = build_preview("error")
        self.assertEqual(data["kind"], "error")
        self.assertTrue(data["caption"].startswith("🚨 Nhóm lỗi giá\\n"))
        self.assertEqual(data["original_text"], "Bàn phím cơ Hi98\\nGiá giảm 75% so với giá niêm yết.\\nCần kiểm tra kỹ giá và tình trạng hàng trước khi mua.")
        self.assertEqual(data["buy_button_count"], 0)

    def test_no_category_or_deal_heading_precedes_product_title(self):
        for scenario in ("deal", "error"):
            data = build_preview(scenario)
            self.assertTrue(data["compact"].startswith(("🎟️ Deal giảm 35%\\n", "🚨 Nhóm lỗi giá\\n")))
            self.assertEqual(data["original_text"].splitlines()[0], data["title"])

    def test_photo_posts_keep_the_source_image_and_full_text(self):
        data = build_preview("multi")
        self.assertEqual(len(data["photos"]), 1)
        self.assertTrue(data["photos"][0]["photo_url"].startswith("https://"))
        self.assertEqual(data["buy_button_count"], 0)
        self.assertIn("🧪 Tin giả lập nội bộ", data["full_message"])

    def test_long_content_is_kept_in_full_message(self):
        data = build_preview("long")
        self.assertGreater(len(data["full_message"]), 1000)
        self.assertIn("Điều kiện áp dụng", data["full_message"])
        self.assertFalse(data["message_truncated"])

    def test_cash_discount_500k_is_classified_as_deal(self):
        data = build_preview("amount")
        self.assertEqual(data["kind"], "deal")
        self.assertIn("500.000đ", data["full_message"])

    def test_preview_does_not_claim_a_fixed_number_of_active_channels(self):
        data = build_preview("deal")
        self.assertNotIn("source_count", data)
        self.assertNotIn("active_channel_count", data)

    def test_actual_classifier_threshold_matrix_passes(self):
        results = rule_self_test()
        self.assertEqual(len(results), 8)
        self.assertTrue(all(item["passed"] for item in results), results)

    def test_unknown_scenario_is_rejected(self):
        with self.assertRaises(ValueError):
            build_preview("unknown")


if __name__ == "__main__":
    unittest.main()
