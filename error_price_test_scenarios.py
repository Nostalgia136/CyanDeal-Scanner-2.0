"""Deterministic sample cases for CyanDeal's error-price alert test pack.

These fixtures are synthetic. They never poll public channels or send Telegram messages.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class FilterCase:
    key: str
    label: str
    text: str
    expected: str


FILTER_CASES = (
    FilterCase("below_threshold", "Giảm 34% — không báo", "Tai nghe giảm 34%", "none"),
    FilterCase("deal_35", "Giảm 35% — deal", "Tai nghe giảm 35%", "deal"),
    FilterCase("deal_49", "Giảm 49% — deal", "Tai nghe giảm 49%", "deal"),
    FilterCase("error_50", "Giảm 50% — lỗi giá", "Tai nghe giảm 50%", "error"),
    FilterCase("error_75", "Giảm 75% — lỗi giá", "Bàn phím giảm 75%", "error"),
    FilterCase("cash_500k", "Tiết kiệm 500.000đ — deal", "Sạc Anker tiết kiệm 500.000đ", "deal"),
    FilterCase("price_500k", "Giá sản phẩm 500K — không nhầm thành giảm 500K", "Giá sản phẩm 500K", "none"),
    FilterCase("used_90", "Mã đã dùng 90% — không nhầm là giảm 90%", "Mã đã dùng 90%", "none"),
)

# Five total pushes for one error-price event: initial alert, then minute 1-4.
ERROR_PRICE_PUSH_OFFSETS_SECONDS = (0, 60, 120, 180, 240)
ERROR_PRICE_PUSH_COUNT = len(ERROR_PRICE_PUSH_OFFSETS_SECONDS)
ERROR_PRICE_PUSH_WINDOW_SECONDS = 300

ERROR_PRICE_ALERT_TEXT = (
    "<b>LỖI GIÁ, LỖI GIÁ, LỖI GIÁ, LỖI GIÁ, LỖI GIÁ</b>\n"
    "💥💥💥💥💥💥💥💥💥💥💥💥💥💥💥"
)


def filter_matrix(classifier) -> list[dict]:
    """Run every synthetic text through the production error_price_signal function."""
    rows = []
    for case in FILTER_CASES:
        actual, evidence = classifier(case.text)
        rows.append({
            "key": case.key,
            "label": case.label,
            "expected": case.expected,
            "actual": actual,
            "evidence": evidence,
            "passed": actual == case.expected,
        })
    return rows


def reminder_contract() -> dict:
    """Return the agreed timing contract, independent of wall-clock time."""
    return {
        "offsets_seconds": list(ERROR_PRICE_PUSH_OFFSETS_SECONDS),
        "push_count": ERROR_PRICE_PUSH_COUNT,
        "window_seconds": ERROR_PRICE_PUSH_WINDOW_SECONDS,
        "duplicate_block_seconds": ERROR_PRICE_PUSH_WINDOW_SECONDS,
        "new_distinct_deal_immediate": True,
    }
