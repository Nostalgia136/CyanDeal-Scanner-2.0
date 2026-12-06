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

if __name__ == "__main__":
    unittest.main()
