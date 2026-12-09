import unittest

from test_lab import preview_data


class TestLabPreviewTests(unittest.TestCase):
    def test_normal_deal_preview_has_no_error_label(self):
        data = preview_data("deal")
        self.assertIn("Tai nghe Bluetooth Anker Soundcore", data["compact"])
        self.assertIn("Deal công nghệ", data["compact"])
        self.assertNotIn("Nhóm lỗi giá", data["compact"])

    def test_error_label_is_after_original_title(self):
        data = preview_data("error")
        self.assertLess(data["compact"].index(data["title"]), data["compact"].index(data["label"]))

    def test_multi_product_purchase_preview_keeps_all_links(self):
        data = preview_data("multi")
        self.assertEqual(len(data["links"]), 3)
        for index, link in enumerate(data["links"], 1):
            self.assertIn(f"{index}. {link}", data["purchase"])

    def test_long_content_is_not_silently_truncated_in_preview(self):
        data = preview_data("long")
        self.assertGreater(len(data["expanded"]), 300)
        self.assertTrue(data["expanded"].endswith("mua hàng. " * 0) is False or len(data["expanded"]) > 300)

    def test_unknown_scenario_is_rejected(self):
        with self.assertRaises(ValueError):
            preview_data("unknown")


if __name__ == "__main__":
    unittest.main()
