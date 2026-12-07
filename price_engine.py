
"""SQLite-backed price history with median-baseline sale/error alerts."""
from __future__ import annotations

import sqlite3
import time
import statistics
from contextlib import contextmanager
from pathlib import Path
from dataclasses import dataclass


@dataclass(frozen=True)
class PriceItem:
    marketplace: str
    product_id: str
    title: str
    url: str
    price: int
    sku_id: str = ""
    variant_name: str = ""
    image_url: str = ""
    sku_url_verified: bool = False


class PriceEngine:
    def __init__(self, db_path: str | Path = "history.db"):
        self.db_path = str(db_path)

        with self._connection() as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS prices "
                "(market TEXT, pid TEXT, title TEXT, url TEXT, "
                "price INTEGER, seen REAL, PRIMARY KEY(market,pid,seen))"
            )
            db.execute(
                "CREATE INDEX IF NOT EXISTS idx_prices_lookup "
                "ON prices(market,pid,seen)"
            )
            db.execute(
                "CREATE TABLE IF NOT EXISTS alerts "
                "(market TEXT, pid TEXT, alerted REAL, PRIMARY KEY(market,pid))"
            )

    def _db(self):
        return sqlite3.connect(self.db_path)

    @contextmanager
    def _connection(self):
        """Commit/rollback a SQLite transaction and always close its handle."""
        db = self._db()
        try:
            with db:
                yield db
        finally:
            db.close()

    def get_reference(
        self,
        marketplace: str,
        product_id: str,
        limit: int = 10,
    ) -> int | None:
        """
        Return the median of up to the latest 10 recorded prices.

        At least two historical observations are required.
        This method only reads history and never records a new price.
        """
        if not marketplace or not product_id:
            return None

        limit = max(2, min(int(limit), 50))

        with self._connection() as db:
            rows = db.execute(
                "SELECT price FROM prices "
                "WHERE market=? AND pid=? "
                "ORDER BY seen DESC LIMIT ?",
                (marketplace, product_id, limit),
            ).fetchall()

        prices = [
            int(row[0])
            for row in rows
            if row[0] is not None and int(row[0]) > 0
        ]

        if len(prices) < 2:
            return None

        return int(statistics.median(prices))

    def record(
        self,
        item: PriceItem,
        *,
        min_drop_ratio: float = 0.6,
        error_ratio: float = 0.8,
        cooldown_hours: float = 6,
        mark_alert: bool = True,
        check_alerts: bool = True,
    ) -> dict | None:
        if item.price <= 0 or not item.product_id.strip():
            return None

        now = time.time()

        with self._connection() as db:
            previous = db.execute(
                "SELECT price FROM prices WHERE market=? AND pid=? "
                "ORDER BY seen DESC LIMIT 10",
                (item.marketplace, item.product_id),
            ).fetchall()

            baseline_prices = [int(row[0]) for row in previous]

            db.execute(
                "INSERT INTO prices VALUES (?,?,?,?,?,?)",
                (
                    item.marketplace,
                    item.product_id,
                    item.title,
                    item.url,
                    item.price,
                    now,
                ),
            )

            # Always record the observation. Only evaluate alerts when the
            # caller still has capacity in this scan.
            if not check_alerts or len(baseline_prices) < 2:
                return None

            baseline = int(statistics.median(baseline_prices))

            if baseline <= 0 or item.price >= baseline:
                return None

            drop = (baseline - item.price) / baseline

            if drop < min_drop_ratio:
                return None

            last = db.execute(
                "SELECT alerted FROM alerts WHERE market=? AND pid=?",
                (item.marketplace, item.product_id),
            ).fetchone()

            if last and now - last[0] < cooldown_hours * 3600:
                return None

            if mark_alert:
                db.execute(
                    "INSERT INTO alerts VALUES (?,?,?) "
                    "ON CONFLICT(market,pid) "
                    "DO UPDATE SET alerted=excluded.alerted",
                    (item.marketplace, item.product_id, now),
                )

            alert_type = (
                "price_error_suspected"
                if drop >= error_ratio
                else "deep_discount"
            )

            return {
                "marketplace": item.marketplace,
                "product_id": item.product_id,
                "title": item.title,
                "url": item.url,
                "sku_id": item.sku_id,
                "variant_name": item.variant_name,
                "image_url": item.image_url,
                "sku_url_verified": item.sku_url_verified,
                "old_price": baseline,
                "price": item.price,
                "drop_ratio": drop,
                "alert_type": alert_type,
            }


    def mark_alert_sent(self, alert: dict) -> None:
        """Start the cooldown only after the notification was delivered."""
        marketplace = str(alert.get("marketplace", "")).strip()
        product_id = str(alert.get("product_id", "")).strip()
        if not marketplace or not product_id:
            raise ValueError("Cảnh báo thiếu marketplace hoặc product_id")

        now = time.time()
        with self._connection() as db:
            db.execute(
                "INSERT INTO alerts VALUES (?,?,?) "
                "ON CONFLICT(market,pid) "
                "DO UPDATE SET alerted=excluded.alerted",
                (marketplace, product_id, now),
            )
