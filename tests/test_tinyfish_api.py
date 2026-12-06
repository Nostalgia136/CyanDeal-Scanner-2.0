import unittest
from unittest.mock import patch
from tinyfish_api import TinyFishClient, TinyFishError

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

if __name__ == "__main__": unittest.main()
