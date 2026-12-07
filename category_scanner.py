"""Rotating Lazada technology/electronics categories."""
from __future__ import annotations

import json
from pathlib import Path

CATEGORIES = (
    ("Điện thoại", "điện thoại smartphone"),
    ("Laptop và máy tính", "laptop máy tính để bàn"),
    ("Máy tính bảng", "máy tính bảng tablet"),
    ("Tai nghe và âm thanh", "tai nghe loa bluetooth thiết bị âm thanh"),
    ("Màn hình và phụ kiện", "màn hình máy tính bàn phím chuột"),
    ("Linh kiện máy tính", "linh kiện máy tính card màn hình RAM SSD"),
    ("Thiết bị mạng và thông minh", "router wifi camera thiết bị nhà thông minh"),
    ("Điện tử gia dụng", "thiết bị điện tử gia dụng máy chiếu TV"),
)


class CategoryScanner:
    """Persists a round-robin category cursor so scans cover categories over time."""

    def __init__(self, state_path: str | Path):
        self.path = Path(state_path)
        self.index = 0
        self._load()

    def _load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            value = int(data.get("index", 0)) if isinstance(data, dict) else 0
            self.index = value % len(CATEGORIES)
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            self.index = 0

    def current(self) -> tuple[str, str]:
        return CATEGORIES[self.index]

    def advance(self) -> tuple[str, str]:
        completed = self.current()
        self.index = (self.index + 1) % len(CATEGORIES)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(
            json.dumps({"index": self.index}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return completed
