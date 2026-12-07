import tempfile, unittest
from pathlib import Path
from price_engine import PriceEngine, PriceItem

class PriceEngineTests(unittest.TestCase):
    def test_three_observations_then_deep_sale(self):
        with tempfile.TemporaryDirectory() as td:
            e = PriceEngine(Path(td) / 'h.db')
            item = lambda p: PriceItem('shopee', 'p1', 'Test', 'https://example.com/p', p)
            self.assertIsNone(e.record(item(100000), min_drop_ratio=.6, error_ratio=.8))
            self.assertIsNone(e.record(item(110000), min_drop_ratio=.6, error_ratio=.8))
            self.assertIsNone(e.record(item(90000), min_drop_ratio=.6, error_ratio=.8))
            a = e.record(item(30000), min_drop_ratio=.6, error_ratio=.8)
            self.assertIsNotNone(a)
            self.assertEqual(a['alert_type'], 'deep_discount')
            self.assertEqual(a['drop_ratio'], .7)

    def test_cooldown_starts_only_after_alert_is_marked_sent(self):
        with tempfile.TemporaryDirectory() as td:
            e = PriceEngine(Path(td) / 'h.db')
            item = lambda p: PriceItem('lazada', 'retry', 'Test', 'https://example.com/p', p)
            for p in (100000, 100000, 100000):
                self.assertIsNone(e.record(item(p)))

            first = e.record(item(10000), mark_alert=False)
            self.assertIsNotNone(first)
            second = e.record(item(5000), mark_alert=False)
            self.assertIsNotNone(second)

            e.mark_alert_sent(second)
            # This still meets the drop threshold; only the active cooldown
            # should prevent another alert.
            self.assertIsNone(e.record(item(4000), mark_alert=False))

    def test_check_alerts_false_still_records_price(self):
        with tempfile.TemporaryDirectory() as td:
            e = PriceEngine(Path(td) / 'h.db')
            item = lambda p: PriceItem('lazada', 'budget', 'Test', 'https://example.com/p', p)
            for p in (100000, 100000, 100000):
                e.record(item(p))
            self.assertIsNone(e.record(item(10000), check_alerts=False))
            self.assertIsNotNone(e.record(item(10000), mark_alert=False))

    def test_extreme_drop_flagged_as_price_error_suspected(self):
        with tempfile.TemporaryDirectory() as td:
            e = PriceEngine(Path(td) / 'h.db')
            item = lambda p: PriceItem('lazada', 'p2', 'Test', 'https://example.com/p', p)
            for p in (100000, 100000, 100000): e.record(item(p))
            a = e.record(item(10000), min_drop_ratio=.6, error_ratio=.8)
            self.assertEqual(a['alert_type'], 'price_error_suspected')

if __name__ == '__main__': unittest.main()
