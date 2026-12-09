import unittest

from test_lab import build_preview, rule_self_test


class TestLabProductionRendererTests(unittest.TestCase):
    def test_normal_deal_uses_production_renderer_without_error_badge(self):
        data = build_preview("deal")
        self.assertEqual(data["kind"], "deal")
        self.assertIn("Tai nghe Bluetooth Anker Soundcore", data["compact"])
        self.assertNotIn("Nhóm lỗi giá", data["compact"])
        self.assertEqual(data["buy_button_count"], 1)

    def test_error_price_badge_is_immediately_after_product_title(self):
        data = build_preview("error")
        self.assertEqual(data["kind"], "error")
        self.assertLess(
            data["expanded"].index(data["title"]),
            data["expanded"].index("🚨 Nhóm lỗi giá"),
        )
        title_line, badge_line = data["expanded"].splitlines()[1:3]
        self.assertEqual(title_line, data["title"])
        self.assertTrue(badge_line.startswith("🚨 Nhóm lỗi giá"))

    def test_multiple_products_have_one_purchase_button_and_all_links(self):
        data = build_preview("multi")
        self.assertEqual(data["buy_button_count"], 1)
        self.assertEqual(len(data["links"]), 3)
        self.assertTrue(data["buy_button"].get("callback_data", "").startswith("buy:"))
        for link in data["links"]:
            self.assertIn(link, data["expanded"])

    def test_long_content_reports_production_truncation_instead_of_hiding_it(self):
        data = build_preview("long")
        self.assertTrue(data["expanded_truncated"])
        self.assertEqual(len(data["expanded"]), 3900)

    def test_cash_discount_500k_is_classified_as_deal(self):
        data = build_preview("amount")
        self.assertEqual(data["kind"], "deal")
        self.assertIn("500.000đ", data["expanded"])

    def test_all_seven_configured_channels_are_included_in_lab_summary(self):
        self.assertEqual(build_preview("deal")["source_count"], 7)

    def test_actual_classifier_threshold_matrix_passes(self):
        results = rule_self_test()
        self.assertEqual(len(results), 8)
        self.assertTrue(all(item["passed"] for item in results), results)

    def test_unknown_scenario_is_rejected(self):
        with self.assertRaises(ValueError):
            build_preview("unknown")


if __name__ == "__main__":
    unittest.main()
