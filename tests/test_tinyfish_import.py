import unittest
from tinyfish_import import convert_result, parse_vnd

class TinyFishImportTests(unittest.TestCase):
    def test_parse_vnd_formats(self):
        self.assertEqual(parse_vnd('₫ 59,160'), 59160)
        self.assertEqual(parse_vnd('65.160đ'), 65160)
        self.assertEqual(parse_vnd(330000), 330000)

    def test_search_result_conversion(self):
        data = {"products": [
            {"name": "ESSAGER S320", "current_price": "₫ 59,160", "url": "https://www.lazada.vn/products/pdp-i1224132435.html"},
            {"name": "Redmi Buds", "current_price": "₫330.000", "url": "https://www.lazada.vn/products/pdp-i2906923599.html"},
        ]}
        result = convert_result(data)
        self.assertEqual(len(result["lazada"]), 2)
        self.assertEqual(result["lazada"][0]["product_id"], "1224132435")
        self.assertEqual(result["lazada"][0]["price"], 59160)

    def test_skip_bad_product_and_deduplicate(self):
        data = {"products": [
            {"name": "A", "current_price": "₫100", "url": "https://www.lazada.vn/products/pdp-i123.html"},
            {"name": "A duplicate", "current_price": "₫90", "url": "https://www.lazada.vn/products/pdp-i123.html"},
            {"name": "Missing price", "url": "https://www.lazada.vn/products/pdp-i456.html"},
        ]}
        result = convert_result(data)
        self.assertEqual(len(result["lazada"]), 1)
        self.assertEqual(len(result["_import_info"]["skipped"]), 1)


    def test_flattens_each_sku_with_independent_identity_and_verified_url(self):
        data = {"products": [{
            "name": "Phone X",
            "current_price": "₫9,000,000",
            "url": "https://www.lazada.vn/products/phone-i123.html",
            "image_url": "https://img.example/phone.jpg",
            "variants": [
                {
                    "sku_id": "456",
                    "variant_name": "Đen - 8GB/256GB",
                    "current_price": "₫9,000,000",
                    "variant_url": "https://www.lazada.vn/products/phone-i123-s456.html",
                    "image_url": "https://img.example/black.jpg",
                },
                {
                    "sku_id": "789",
                    "variant_name": "Trắng - 12GB/512GB",
                    "current_price": "₫10,000,000",
                    "variant_url": "https://www.lazada.vn/products/phone-i123.html",
                },
            ],
        }]}
        rows = convert_result(data)["lazada"]
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[0]["product_id"], "123:456")
        self.assertTrue(rows[0]["sku_url_verified"])
        self.assertEqual(rows[0]["url"], data["products"][0]["variants"][0]["variant_url"])
        self.assertFalse(rows[1]["sku_url_verified"])
        self.assertEqual(rows[1]["url"], data["products"][0]["url"])
        self.assertEqual(rows[1]["image_url"], "https://img.example/phone.jpg")

    def test_variants_without_sku_ids_still_have_distinct_rows(self):
        data = {"products": [{
            "name": "Keyboard",
            "current_price": "100000",
            "url": "https://www.lazada.vn/products/keyboard-i321.html",
            "variants": [
                {"variant_name": "Black", "current_price": "100000"},
                {"variant_name": "White", "current_price": "110000"},
            ],
        }]}
        rows = convert_result(data)["lazada"]
        self.assertEqual(len(rows), 2)
        self.assertNotEqual(rows[0]["product_id"], rows[1]["product_id"])

if __name__ == "__main__":
    unittest.main()
