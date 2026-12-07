
import tempfile
import unittest
from pathlib import Path

from config_store import load_config, save_config
from price_engine import PriceEngine, PriceItem
from marketplace_runner import run_marketplaces


class CoreTests(unittest.TestCase):
    def test_config_defaults_and_secret_not_in_example(self):
        with tempfile.TemporaryDirectory() as d:
            c = load_config(Path(d) / "missing.json")
            self.assertEqual(c["config_ver"], 5)
            self.assertEqual(c["bot_token"], "")
            self.assertEqual(c["interval_min"], 2)

    def test_config_never_writes_telegram_token_as_plaintext(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "config.json"
            save_config({**load_config(path), "bot_token": "telegram-secret"}, path)
            saved = path.read_text(encoding="utf-8")
            self.assertNotIn("telegram-secret", saved)
            self.assertNotIn('"bot_token"', saved)

    def test_config_never_writes_tinyfish_key_as_plaintext(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "config.json"
            save_config({**load_config(path), "tinyfish_api_key": "sample-secret"}, path)
            saved = path.read_text(encoding="utf-8")
            self.assertNotIn("sample-secret", saved)
            self.assertNotIn("tinyfish_api_key", saved)

    def test_price_alert_after_three_baseline_reads(self):
        with tempfile.TemporaryDirectory() as d:
            e = PriceEngine(Path(d) / "h.db")
            item = lambda p: PriceItem(
                "lazada", "x", "X", "https://example.test/x", p
            )
            self.assertIsNone(e.record(item(1000), min_drop_ratio=.4))
            self.assertIsNone(e.record(item(950), min_drop_ratio=.4))
            self.assertIsNone(e.record(item(900), min_drop_ratio=.4))
            a = e.record(item(500), min_drop_ratio=.4)
            self.assertIsNotNone(a)
            self.assertEqual(a["old_price"], 950)

    def test_market_failures_are_isolated(self):
        with tempfile.TemporaryDirectory() as d:
            e = PriceEngine(Path(d) / "h.db")

            def broken():
                raise RuntimeError("blocked")

            def good():
                return iter([
                    PriceItem("lazada", "1", "ok", "https://x", 100)
                ])

            results, _ = run_marketplaces(
                {"shopee": broken, "lazada": good},
                e,
                min_drop_ratio=.4,
                cooldown_hours=6,
                max_alerts=5,
            )
            self.assertEqual([r.status for r in results], ["error", "ok"])
            self.assertEqual(results[1].products_seen, 1)

    def test_duplicate_product_in_one_scan_counts_once(self):
        with tempfile.TemporaryDirectory() as d:
            e = PriceEngine(Path(d) / "h.db")
            item = PriceItem(
                "lazada", "same", "Item", "https://example.test", 100
            )
            results, _ = run_marketplaces(
                {"lazada": lambda: [item, item, item, item]},
                e,
                min_drop_ratio=.4,
                cooldown_hours=6,
                max_alerts=5,
            )
            self.assertEqual(results[0].products_seen, 1)

            with e._connection() as db:
                self.assertEqual(
                    db.execute("SELECT COUNT(*) FROM prices").fetchone()[0],
                    1,
                )

    def test_alert_limit_does_not_consume_cooldown_for_skipped_products(self):
        with tempfile.TemporaryDirectory() as d:
            e = PriceEngine(Path(d) / "h.db")
            def item(pid, price):
                return PriceItem("lazada", pid, pid, "https://example.test/" + pid, price)

            for pid in ("first", "second"):
                for price in (100000, 100000, 100000):
                    e.record(item(pid, price))

            _, alerts = run_marketplaces(
                {"lazada": lambda: [item("first", 10000), item("second", 10000)]},
                e,
                min_drop_ratio=.6,
                cooldown_hours=6,
                max_alerts=1,
            )
            self.assertEqual([a["product_id"] for a in alerts], ["first"])

            e.mark_alert_sent(alerts[0])
            _, next_alerts = run_marketplaces(
                {"lazada": lambda: [item("first", 10000), item("second", 10000)]},
                e,
                min_drop_ratio=.6,
                cooldown_hours=6,
                max_alerts=1,
            )
            self.assertEqual([a["product_id"] for a in next_alerts], ["second"])

    def test_alert_limit_and_min_price(self):
        with tempfile.TemporaryDirectory() as d:
            e = PriceEngine(Path(d) / "h.db")

            def rows(market, price):
                return lambda: [
                    PriceItem(
                        market, str(i), "Item", "https://example.test", price
                    )
                    for i in range(2)
                ]

            # Low-priced products are excluded before history is recorded.
            results, alerts = run_marketplaces(
                {"lazada": rows("lazada", 5000)},
                e,
                min_drop_ratio=.4,
                cooldown_hours=6,
                max_alerts=1,
                min_price=10000,
            )
            self.assertEqual(results[0].products_seen, 2)
            self.assertEqual(alerts, [])


if __name__ == "__main__":
    unittest.main()
