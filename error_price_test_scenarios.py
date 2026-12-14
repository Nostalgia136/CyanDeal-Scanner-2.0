"""Synthetic test cases for the production Telegram deal filter and alert renderer."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class FilterCase:
    key: str
    label: str
    text: str
    expected: str


FILTER_CASES = (
    FilterCase("below_threshold", "Giảm 34% — không nhận", "Tai nghe giảm 34%", "none"),
    FilterCase("deal_35", "Giảm 35% — deal thường", "Tai nghe giảm 35%", "deal"),
    FilterCase("deal_49", "Giảm 49% — deal thường", "Sạc Anker giảm 49%", "deal"),
    FilterCase("error_50", "Giảm 50% — nhóm lỗi giá, không tự kích hoạt spam", "Tai nghe giảm 50%", "error"),
    FilterCase("error_75", "Giảm 75% — nhóm lỗi giá, không tự kích hoạt spam", "Bàn phím giảm 75%", "error"),
    FilterCase("cash_500k", "Tiết kiệm 500.000đ — deal thường", "Sạc Anker giảm tối đa 500.000đ", "deal"),
    FilterCase("price_500k", "Giá sản phẩm 500K — không nhầm thành giảm 500K", "Giá sản phẩm 500K", "none"),
    FilterCase("used_90", "Mã đã dùng 90% — không nhầm là giảm 90%", "Mã đã dùng 90%", "none"),
    FilterCase("explicit_phrase", "Bài gốc có chữ lỗi giá", "LỖI GIÁ: Tai nghe UGREEN", "error"),
)

# Five total messages inside the first minute: immediate, then +12/+24/+36/+48s.
ERROR_PRICE_PUSH_OFFSETS_SECONDS = (0, 12, 24, 36, 48)
ERROR_PRICE_PUSH_COUNT = len(ERROR_PRICE_PUSH_OFFSETS_SECONDS)
ERROR_PRICE_PUSH_WINDOW_SECONDS = 60
ERROR_PRICE_ALERT_TEXT = (
    "<b>LỖI GIÁ, LỖI GIÁ, LỖI GIÁ, LỖI GIÁ, LỖI GIÁ</b>\n"
    "💥💥💥💥💥\n"
    "💥💥💥💥💥\n"
    "💥💥💥💥💥"
)


def filter_matrix(classifier) -> list[dict]:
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
    return {
        "offsets_seconds": list(ERROR_PRICE_PUSH_OFFSETS_SECONDS),
        "push_count": ERROR_PRICE_PUSH_COUNT,
        "window_seconds": ERROR_PRICE_PUSH_WINDOW_SECONDS,
        "first_phrase_only_starts_quiet_gate": True,
        "next_phrase_after_60_seconds_triggers": True,
    }
