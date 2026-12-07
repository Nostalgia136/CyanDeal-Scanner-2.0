"""Persistent fail-closed guard for metered TinyFish scans."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path


class TinyFishGuard:
    """Stops paid scanning after repeated empty/error runs or a billing refusal.

    The disabled flag is persisted so restarting the desktop app cannot silently
    resume paid scans. Re-enabling is an explicit user action after topping up.
    """

    EMPTY_LIMIT = 3
    ERROR_LIMIT = 2

    def __init__(self, state_path: str | Path):
        self.path = Path(state_path)
        self.state = {
            "disabled": False,
            "reason": "",
            "empty_streak": 0,
            "error_streak": 0,
            "disabled_at": "",
        }
        self._load()

    def _load(self) -> None:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                self.state.update(data)
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            pass

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_suffix(self.path.suffix + ".tmp")
        temp.write_text(
            json.dumps(self.state, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        temp.replace(self.path)

    @property
    def disabled(self) -> bool:
        return bool(self.state.get("disabled"))

    @property
    def reason(self) -> str:
        return str(self.state.get("reason") or "")

    def disable(self, reason: str) -> None:
        self.state.update({
            "disabled": True,
            "reason": str(reason or "TinyFish đã được tạm khóa để bảo vệ số dư."),
            "disabled_at": datetime.now(timezone.utc).isoformat(),
        })
        self._save()

    def record_success(self) -> None:
        if self.disabled:
            return
        self.state["empty_streak"] = 0
        self.state["error_streak"] = 0
        self._save()

    def record_empty(self) -> bool:
        if self.disabled:
            return True
        self.state["empty_streak"] = int(self.state.get("empty_streak", 0)) + 1
        self.state["error_streak"] = 0
        if self.state["empty_streak"] >= self.EMPTY_LIMIT:
            self.disable(
                f"{self.EMPTY_LIMIT} lượt TinyFish liên tiếp không tìm thấy sản phẩm."
            )
            return True
        self._save()
        return False

    def record_failure(self, reason: str = "") -> bool:
        if self.disabled:
            return True
        self.state["error_streak"] = int(self.state.get("error_streak", 0)) + 1
        self.state["empty_streak"] = 0
        if self.state["error_streak"] >= self.ERROR_LIMIT:
            self.disable(
                f"{self.ERROR_LIMIT} lượt TinyFish liên tiếp gặp lỗi. "
                "Tạm khóa để tránh tiếp tục phát sinh phí. "
                + str(reason or "")
            )
            return True
        self._save()
        return False

    def reenable(self) -> None:
        self.state = {
            "disabled": False,
            "reason": "",
            "empty_streak": 0,
            "error_streak": 0,
            "disabled_at": "",
        }
        self._save()

    def status_text(self) -> str:
        if self.disabled:
            return "TinyFish: ĐÃ TẠM KHÓA · " + (self.reason or "đã khóa")
        empty = int(self.state.get("empty_streak", 0))
        errors = int(self.state.get("error_streak", 0))
        return (
            "TinyFish: SẴN SÀNG · "
            f"không kết quả liên tiếp {empty}/{self.EMPTY_LIMIT} · "
            f"lỗi liên tiếp {errors}/{self.ERROR_LIMIT}"
        )
