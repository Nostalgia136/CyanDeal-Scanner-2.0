import unittest
from page_diagnostics import diagnose_html


class PageDiagnosisTests(unittest.TestCase):
    def test_shopee_page_unavailable(self):
        html = '<div>Page Unavailable</div><div>Sorry, something went wrong.</div>'
        result = diagnose_html(html, 'https://shopee.vn/')
        self.assertEqual(result.status, 'blocked_or_unavailable')
        self.assertTrue(result.user_action_required)

    def test_traffic_verify_url(self):
        result = diagnose_html('<html><body>Home</body></html>', 'https://shopee.vn/verify/traffic/error')
        self.assertEqual(result.status, 'verification_or_traffic_block')

    def test_product_links(self):
        result = diagnose_html('<a href="https://www.lazada.vn/products/item.html">Item</a>')
        self.assertEqual(result.status, 'product_results')

    def test_generic_product_word_in_script_is_not_enough(self):
        result = diagnose_html('<script>var product = "yes";</script><div>Home</div>')
        self.assertEqual(result.status, 'unknown')


if __name__ == '__main__':
    unittest.main()
