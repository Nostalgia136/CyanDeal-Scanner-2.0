import unittest
from unittest.mock import patch
from tinyfish_api import TinyFishClient, TinyFishError, TinyFishInsufficientBalance

class TinyFishApiTests(unittest.TestCase):
    def test_requires_key(self):
        with self.assertRaises(ValueError): TinyFishClient("")

    def test_connection_check_reads_example_title(self):
        client = TinyFishClient("test-key")
        with patch.object(client, "_request", return_value={"status": "COMPLETED", "result": {"title": "Example Domain"}}) as req:
            self.assertEqual(client.test_connection(), "Example Domain")
            self.assertIn("/automation/run", req.call_args.args[0])

    def test_connection_check_rejects_missing_result(self):
        client = TinyFishClient("test-key")
        with patch.object(client, "_request", return_value={"status": "COMPLETED", "result": {}}):
            with self.assertRaises(TinyFishError):
                client.test_connection()

    def test_async_poll_returns_products(self):
        client = TinyFishClient("test-key")
        responses = [
            {"run_id": "abc"},
            {"status": "RUNNING"},
            {"status": "COMPLETED", "result": {"page_status": "success", "products": [{"name": "Headphones", "current_price": "₫10,000", "url": "https://www.lazada.vn/products/pdp-i123.html"}]}}
        ]
        with patch.object(client, "_request", side_effect=responses), patch("tinyfish_api.time.sleep"):
            rows = client.search_products("tai nghe", "prof_test", 10)
        self.assertEqual(rows[0]["name"], "Headphones")

    def test_accepts_real_tinyfish_page_status_variants(self):
        statuses = [
            "success - search results for 'tai nghe' displayed on lazada vietnam with 32,944 items found",
            ">>SUCCESSFUL - Lazada VN search results loaded without CAPTCHA or blocking. Extracted first 10 products.</page_status>",
            "The search results page for 'tai nghe' on Lazada Vietnam loaded successfully with 32,943 items. No CAPTCHA or access block encountered.",
        ]
        for value in statuses:
            with self.subTest(status=value):
                self.assertTrue(TinyFishClient._page_read_succeeded(value))

    def test_failure_markers_override_success_phrases(self):
        self.assertFalse(TinyFishClient._page_read_succeeded(
            "The page loaded successfully, but access denied."
        ))
        self.assertFalse(TinyFishClient._page_read_succeeded(
            "Search results page could not load because CAPTCHA required."
        ))
        self.assertFalse(TinyFishClient._page_read_succeeded(""))

    def test_poll_url_encodes_run_id(self):
        client = TinyFishClient("test-key")
        responses = [
            {"run_id": "id/with space"},
            {"status": "COMPLETED", "result": {"page_status": "success", "products": []}},
        ]
        with patch.object(client, "_request", side_effect=responses) as req:
            self.assertEqual(client.search_products("tai nghe"), [])
        self.assertEqual(req.call_args_list[1].args[0], "https://agent.tinyfish.ai/v1/runs/id%2Fwith%20space")

    def test_rejects_invalid_run_id(self):
        client = TinyFishClient("test-key")
        with patch.object(client, "_request", return_value={"run_id": {"bad": "id"}}):
            with self.assertRaises(TinyFishError):
                client.search_products("tai nghe")

    def test_rejects_verification_page(self):
        client = TinyFishClient("test-key")
        responses = [{"run_id": "abc"}, {"status": "COMPLETED", "result": {"page_status": "captcha", "products": []}}]
        with patch.object(client, "_request", side_effect=responses):
            with self.assertRaises(TinyFishError): client.search_products("tai nghe")

    def test_failed_run(self):
        client = TinyFishClient("test-key")
        responses = [{"run_id": "abc"}, {"status": "FAILED", "error": {"message": "blocked"}}]
        with patch.object(client, "_request", side_effect=responses):
            with self.assertRaises(TinyFishError): client.search_products("tai nghe")

    def test_wallet_balance_refusal_from_queue_is_classified(self):
        client = TinyFishClient("test-key")
        with patch.object(
            client, "_request",
            return_value={"error": {"message": "Insufficient wallet balance"}}
        ):
            with self.assertRaises(TinyFishInsufficientBalance):
                client.search_category_products("Điện thoại", "điện thoại")

    def test_wallet_balance_refusal_from_failed_run_is_classified(self):
        client = TinyFishClient("test-key")
        responses = [
            {"run_id": "abc"},
            {"status": "FAILED", "error": {"message": "not enough credits in wallet"}},
        ]
        with patch.object(client, "_request", side_effect=responses):
            with self.assertRaises(TinyFishInsufficientBalance):
                client.search_category_products("Điện thoại", "điện thoại")



    def test_category_scan_extracts_variant_schema(self):
        client = TinyFishClient("test-key")
        responses = [
            {"run_id": "category-1"},
            {"status": "COMPLETED", "result": {
                "page_status": "success - category results displayed",
                "products": [{
                    "name": "Phone X",
                    "current_price": "₫9,000,000",
                    "url": "https://www.lazada.vn/products/phone-i123.html",
                    "variants": [{
                        "sku_id": "456",
                        "variant_name": "Black 8GB",
                        "current_price": "₫9,000,000",
                        "variant_url": "https://www.lazada.vn/products/phone-i123-s456.html",
                    }],
                }],
            }},
        ]
        with patch.object(client, "_request", side_effect=responses) as req, patch("tinyfish_api.time.sleep"):
            rows = client.search_category_products("Điện thoại", "điện thoại smartphone", max_products=5)
        self.assertEqual(rows[0]["variants"][0]["sku_id"], "456")
        payload = req.call_args_list[0].args[2]
        self.assertIn("mã phân loại/SKU", payload["goal"])
        self.assertIn("variants", payload["output_schema"]["properties"]["products"]["items"]["properties"])

if __name__ == "__main__": unittest.main()
