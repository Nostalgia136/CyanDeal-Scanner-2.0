
"""Validated local configuration; secrets are never written into sample files."""
from __future__ import annotations

import json
import re
from copy import deepcopy
from pathlib import Path
from typing import Any


CONFIG_VERSION = 7

DEFAULT_TELEGRAM_CHANNELS = [
    {"username": "cuongtruewireless", "label": "Cuồng True Wireless", "enabled": True},
    {"username": "ankervn", "label": "Cộng Đồng Sử Dụng Phụ Kiện Anker", "enabled": True},
    {"username": "congdongchoisacvn", "label": "Cộng Đồng Chơi Sạc VN", "enabled": True},
    {"username": "gocsandeal", "label": "Góc Săn Deal", "enabled": True},
    {"username": "stevendealcongnghe", "label": "Thông báo Deal công nghệ", "enabled": True},
    {"username": "hoisansalepc", "label": "Hội săn sale PC", "enabled": False},
    {"username": "sansalelinhkienpc1", "label": "Săn Sale Linh Kiện PC", "enabled": False},
]

DEFAULTS: dict[str, Any] = {
    "bot_token": "",
    "chat_id": "",
    "error_chat_id": "",
    "min_price": 10000,
    "deep_ratio": 0.6,
    "error_ratio": 0.8,
    "interval_min": 2,
    "cooldown_hours": 6,
    "max_alert_per_scan": 15,
    "headless": False,
    "use_browser": True,
    "list_alerts": False,
    "config_ver": CONFIG_VERSION,
    "marketplaces": ["shopee", "lazada"],
    "telegram_channels": DEFAULT_TELEGRAM_CHANNELS,
    "run_on_startup": True,
}


def load_config(path: str | Path = "config.json") -> dict[str, Any]:
    p = Path(path)
    data = deepcopy(DEFAULTS)

    if p.exists():
        try:
            incoming = json.loads(p.read_text(encoding="utf-8"))
            if not isinstance(incoming, dict):
                raise ValueError("config.json phải là một object JSON")
        except (json.JSONDecodeError, OSError) as exc:
            raise ValueError(f"Không đọc được cấu hình: {exc}") from exc

        old_version = incoming.get("config_ver", 0)
        data.update(incoming)

        # Migrate the old default interval, but preserve other custom values.
        if old_version < CONFIG_VERSION and data.get("interval_min") == 15:
            data["interval_min"] = 2

    _validate(data)
    data["telegram_channels"] = deepcopy(data["telegram_channels"])
    data["config_ver"] = CONFIG_VERSION
    return data


def save_config(
    config: dict[str, Any],
    path: str | Path = "config.json",
) -> None:
    _validate(config)
    safe = deepcopy(config)

    # Credentials belong in Windows DPAPI storage, never plain JSON.
    # Remove settings from retired marketplace/TinyFish/product-analysis modules.
    for retired_key in (
        "tinyfish_api_key", "tinyfish_profile_id", "product_chat_ids",
        "priority_keywords", "bot_token", "feed_path", "marketplaces",
        "deep_ratio", "error_ratio", "min_price", "interval_min",
        "cooldown_hours", "max_alert_per_scan", "headless", "use_browser",
        "list_alerts",
    ):
        safe.pop(retired_key, None)
    safe["config_ver"] = CONFIG_VERSION

    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(
        json.dumps(safe, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def _validate(c: dict[str, Any]) -> None:
    if not isinstance(c.get("run_on_startup", True), bool):
        raise ValueError("run_on_startup phải là true/false")
    for key in (
        "min_price",
        "interval_min",
        "cooldown_hours",
        "max_alert_per_scan",
    ):
        if (
            not isinstance(c.get(key), (int, float))
            or isinstance(c.get(key), bool)
            or c[key] < 0
        ):
            raise ValueError(f"Cấu hình {key} phải là số không âm")

    if c.get("interval_min", 0) < 1:
        raise ValueError("Chu kỳ quét tối thiểu là 1 phút")

    for key in ("deep_ratio", "error_ratio"):
        if (
            not isinstance(c.get(key), (int, float))
            or isinstance(c.get(key), bool)
            or not 0 <= c[key] <= 1
        ):
            raise ValueError(f"Cấu hình {key} phải nằm trong khoảng 0..1")

    markets = c.get("marketplaces", ["shopee", "lazada"])
    if not isinstance(markets, list) or not markets:
        raise ValueError("marketplaces phải là danh sách không rỗng")

    if any(
        not isinstance(m, str) or m not in ("shopee", "lazada")
        for m in markets
    ):
        raise ValueError("marketplaces chỉ nhận shopee và lazada")

    if len(markets) != len(set(markets)):
        raise ValueError("marketplaces không được chứa mục trùng")

    channels = c.get("telegram_channels", DEFAULT_TELEGRAM_CHANNELS)
    if not isinstance(channels, list):
        raise ValueError("Danh sách kênh Telegram không hợp lệ")
    seen = set()
    for item in channels:
        if not isinstance(item, dict):
            raise ValueError("Mỗi kênh Telegram phải là một object")
        username = item.get("username")
        label = item.get("label", username)
        enabled = item.get("enabled", True)
        if not isinstance(username, str) or not re.fullmatch(r"[A-Za-z0-9_]{5,32}", username):
            raise ValueError("Username kênh Telegram không hợp lệ")
        if username.casefold() in seen:
            raise ValueError(f"Kênh @{username} bị trùng")
        seen.add(username.casefold())
        if not isinstance(label, str) or not label.strip():
            raise ValueError("Tên hiển thị kênh không được để trống")
        if not isinstance(enabled, bool):
            raise ValueError("Trạng thái bật/tắt kênh phải là true/false")

    for key in ("bot_token", "chat_id", "error_chat_id"):
        if not isinstance(c.get(key, ""), (str, int)):
            raise ValueError(f"{key} phải là chuỗi")
