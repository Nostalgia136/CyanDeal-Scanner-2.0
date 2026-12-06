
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

    def record(
        self,
        item: PriceItem,
        *,
        min_drop_ratio: float = 0.6,
        error_ratio: float = 0.8,
        cooldown_hours: float = 6,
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

            # Require at least two previous observations for a more reliable baseline.
            if len(baseline_prices) < 2:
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
                "old_price": baseline,
                "price": item.price,
                "drop_ratio": drop,
                "alert_type": alert_type,
            }
