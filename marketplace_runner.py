"""Independent marketplace execution with bounded alert delivery."""
from __future__ import annotations
from dataclasses import dataclass
from typing import Callable, Iterable
from price_engine import PriceEngine, PriceItem

@dataclass
class MarketResult:
    marketplace: str
    status: str
    products_seen: int = 0
    alerts: int = 0
    error: str = ""

def run_marketplaces(
    collectors: dict[str, Callable[[], Iterable[PriceItem]]],
    engine: PriceEngine,
    *, min_drop_ratio: float,
    cooldown_hours: float,
    max_alerts: int,
    min_price: int = 0,
    error_ratio: float = 0.8,
) -> tuple[list[MarketResult], list[dict]]:
    """Run each source independently; malformed rows fail only their own source."""
    results: list[MarketResult] = []
    alerts: list[dict] = []
    for market, collector in collectors.items():
        seen = 0
        market_alerts = 0
        try:
            seen_ids: set[str] = set()
            for item in collector():
                # One product must contribute at most one observation per scan.
                if item.product_id in seen_ids:
                    continue
                seen_ids.add(item.product_id)
                seen += 1
                if item.price < min_price:
                    continue
                alert = engine.record(
                    item,
                    min_drop_ratio=min_drop_ratio,
                    error_ratio=error_ratio,
                    cooldown_hours=cooldown_hours,
                    mark_alert=False,
                    check_alerts=len(alerts) < max(0, max_alerts),
                )
                if alert and len(alerts) < max(0, max_alerts):
                    alerts.append(alert)
                    market_alerts += 1
            results.append(MarketResult(market, "ok" if seen else "empty", seen, market_alerts))
        except Exception as exc:
            results.append(MarketResult(market, "error", seen, market_alerts, str(exc)))
    return results, alerts
