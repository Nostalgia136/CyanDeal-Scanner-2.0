import tempfile
import unittest
from pathlib import Path

from product_intelligence import (
    ProductIntelligence,
    classify_category,
    detect_marketplace,
    normalize_product_url,
    parse_price,
)


class ProductIntelligenceTests(unittest.TestCase):
    def test_detect_marketplace_and_normalize_tracking(self):
        self.assertEqual(detect_marketplace("https://shopee.vn/item-i.123456789"), "shopee")
        self.assertEqual(detect_marketplace("https://www.lazada.vn/products/test-i123456789.html"), "lazada")
        normalized = normalize_product_url("https://shopee.vn/item-i.123456789?utm_source=x&variation=2")
        self.assertIn("variation=2", normalized)
        self.assertNotIn("utm_source", normalized)

    def test_reject_unknown_marketplace(self):
        with self.assertRaises(ValueError):
            normalize_product_url("https://example.com/item")

    def test_category_and_price_parsing(self):
        self.assertEqual(classify_category("Tai nghe Bluetooth UGREEN")[0], "Điện tử")
        self.assertEqual(classify_category("Tai nghe Bluetooth UGREEN")[1], "Âm thanh")
        self.assertEqual(parse_price("1.299.000đ"), 1299000)
        self.assertIsNone(parse_price("đang cập nhật"))

    def test_history_starts_from_observed_snapshots(self):
        with tempfile.TemporaryDirectory() as tmp:
            service = ProductIntelligence(Path(tmp) / "history.db")
            first = service.merge_agent_result(
                "https://shopee.vn/item-i.123456789",
                {"title": "Tai nghe Bluetooth", "current_price": "1.000.000", "page_status": "success"},
            )
            second = service.merge_agent_result(
                "https://shopee.vn/item-i.123456789",
                {"title": "Tai nghe Bluetooth", "current_price": "800.000", "page_status": "success"},
            )
            self.assertEqual(first.lowest_seen_price, 1000000)
            self.assertEqual(second.lowest_seen_price, 800000)
            self.assertEqual(second.highest_seen_price, 1000000)
            self.assertGreaterEqual(second.history_count, 2)

    def test_voucher_links_remain_unverified_until_checkout_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            service = ProductIntelligence(Path(tmp) / "history.db")
            result = service.merge_agent_result(
                "https://lazada.vn/products/item-i123456789.html",
                {
                    "title": "Sạc nhanh",
                    "current_price": "250000",
                    "vouchers": [{
                        "code": "TEST100",
                        "title": "Giảm 100K",
                        "save_url": "https://www.lazada.vn/voucher",
                    }],
                },
            )
            self.assertEqual(len(result.vouchers), 1)
            self.assertEqual(result.vouchers[0].status, "unverified")
            self.assertEqual(result.vouchers[0].save_url, "https://www.lazada.vn/voucher")


if __name__ == "__main__":
    unittest.main()
