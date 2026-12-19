"""Persistent Telegram deal-hunting reminders using the machine's local timezone."""
from __future__ import annotations

import json
import re
import threading
import uuid
from datetime import datetime, timedelta
from pathlib import Path


def _parse_clock(hour_text: str, minute_text: str | None = None) -> tuple[int, int]:
    """Accept H, H:MM, H:M, Hh, HhM and HhMM; return validated hour/minute."""
    hour = int(hour_text)
    minute = int(minute_text or 0)
    if not 0 <= hour <= 23 or not 0 <= minute <= 59:
        raise ValueError("Giờ không hợp lệ. Giờ phải từ 0–23 và phút từ 0–59.")
    return hour, minute


def _parse_clock_token(value: str) -> tuple[int, int]:
    match = re.fullmatch(r"(\d{1,2})(?:(?::(\d{1,2})|h(\d{0,2})p?)?)", value, re.IGNORECASE)
    if not match:
        raise ValueError("Giờ không đúng định dạng. Ví dụ: 9, 9h, 9:1, 9:01 hoặc 9h30.")
    hour_text, colon_minute, h_minute = match.groups()
    return _parse_clock(hour_text, colon_minute if colon_minute is not None else h_minute)


def parse_schedule_message(raw: str, now: datetime | None = None) -> tuple[str, str, int]:
    """Parse D/M plus flexible 24-hour time: 9, 9h, 9:1, 9:01 or 9h30."""
    value = " ".join(str(raw or "").split()).strip()
    match = re.match(r"^(\d{1,2})/(\d{1,2})\s+(\S+)\s+(.+)$", value)
    if not match:
        raise ValueError(
            "Cú pháp: ngày/tháng giờ nội dung. "
            "Ví dụ: 19/12 9h Săn deal 100%"
        )
    day, month = map(int, match.groups()[:2])
    hour, minute = _parse_clock_token(match.group(3))
    title = match.group(4).strip()
    reminder = 15
    reminder_match = re.search(r",\s*(\d+)\s*p$", title, re.IGNORECASE)
    if reminder_match:
        reminder = 15
        title = title[:reminder_match.start()].strip()
    current = (now or datetime.now().astimezone()).astimezone()
    try:
        due = datetime(current.year, month, day, hour, minute)
    except ValueError as exc:
        raise ValueError("Ngày hoặc giờ không hợp lệ. Hãy kiểm tra lại ngày/tháng và giờ 24 tiếng.") from exc
    if not title:
        raise ValueError("Anh cần nhập nội dung deal muốn săn.")
    return due.strftime("%Y-%m-%d %H:%M"), title, reminder


class DealScheduleStore:
    """Small atomic JSON store for one-shot Telegram reminders."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self._lock = threading.RLock()
        self._items: list[dict] = []
        self._load()

    def _load(self):
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return
        except (OSError, json.JSONDecodeError) as exc:
            raise RuntimeError("Không đọc được dữ liệu Lịch săn deal.") from exc
        if not isinstance(data, dict) or not isinstance(data.get("items", []), list):
            raise RuntimeError("Dữ liệu Lịch săn deal không đúng định dạng.")
        for item in data.get("items", []):
            if not isinstance(item, dict):
                continue
            try:
                due = datetime.fromisoformat(str(item["due_at"]))
                if due.tzinfo is None:
                    continue
                reminder = int(item.get("reminder_minutes", 15))
                if not 0 <= reminder <= 1440:
                    continue
                self._items.append({
                    "id": str(item["id"])[:12],
                    "user_id": str(item["user_id"]),
                    "chat_id": str(item["chat_id"]),
                    "title": str(item["title"])[:300],
                    "due_at": due.isoformat(),
                    "reminder_minutes": reminder,
                    "active": bool(item.get("active", True)),
                    "sent": self._migrate_sent(item.get("sent", []), reminder),
                })
            except (KeyError, TypeError, ValueError):
                continue

    def _save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_suffix(self.path.suffix + ".tmp")
        temp.write_text(json.dumps({"items": self._items}, ensure_ascii=False, indent=2), encoding="utf-8")
        temp.replace(self.path)

    @staticmethod
    def parse_local_datetime(value: str) -> datetime:
        """Parse a wall-clock time and attach the Windows machine's current local timezone."""
        match = re.fullmatch(r"(\d{4}-\d{2}-\d{2})\s+(\S+)", value.strip())
        if not match:
            raise ValueError("Thời gian phải theo dạng YYYY-MM-DD giờ, ví dụ 2026-12-19 9h hoặc 2026-12-19 09:01.")
        try:
            date_part = datetime.strptime(match.group(1), "%Y-%m-%d")
            hour, minute = _parse_clock_token(match.group(2))
            naive = date_part.replace(hour=hour, minute=minute)
        except ValueError as exc:
            raise ValueError("Ngày hoặc giờ không hợp lệ. Ví dụ: 2026-12-19 9h, 2026-12-19 9:1.") from exc
        return naive.astimezone()

    def add(self, user_id: str, chat_id: str, due_text: str, title: str,
            reminder_minutes: int = 15, now: datetime | None = None) -> dict:
        due = self.parse_local_datetime(due_text)
        current = (now or datetime.now().astimezone()).astimezone()
        if due <= current:
            raise ValueError("Thời gian săn deal phải nằm trong tương lai.")
        title = " ".join(str(title).split()).strip()
        if not title:
            raise ValueError("Anh cần nhập nội dung deal muốn săn.")
        if len(title) > 300:
            raise ValueError("Mô tả lịch tối đa 300 ký tự.")
        reminder_minutes = int(reminder_minutes)
        if not 0 <= reminder_minutes <= 1440:
            raise ValueError("Nhắc trước phải từ 0 đến 1.440 phút.")
        with self._lock:
            owned = [x for x in self._items if x["user_id"] == str(user_id) and x["chat_id"] == str(chat_id) and x["active"]]
            if len(owned) >= 50:
                raise ValueError("Mỗi tài khoản chỉ được có tối đa 50 lịch đang bật.")
            item = {
                "id": uuid.uuid4().hex[:8],
                "user_id": str(user_id),
                "chat_id": str(chat_id),
                "title": title,
                "due_at": due.isoformat(),
                "reminder_minutes": reminder_minutes,
                "active": True,
                "sent": [],
            }
            self._items.append(item)
            self._save()
            return dict(item)

    def list_for_user(self, user_id: str, chat_id: str) -> list[dict]:
        """List only this user's schedules created in this exact Telegram chat."""
        with self._lock:
            return [
                dict(x) for x in self._items
                if x["user_id"] == str(user_id) and x["chat_id"] == str(chat_id)
            ]

    def update(self, user_id: str, chat_id: str, schedule_id: str, due_text: str, title: str,
               reminder_minutes: int = 15, now: datetime | None = None) -> dict:
        due = self.parse_local_datetime(due_text)
        current = (now or datetime.now().astimezone()).astimezone()
        if due <= current:
            raise ValueError("Thời gian săn deal phải nằm trong tương lai.")
        title = " ".join(str(title).split()).strip()
        if not title:
            raise ValueError("Anh cần nhập nội dung deal muốn săn.")
        if len(title) > 300:
            raise ValueError("Mô tả lịch tối đa 300 ký tự.")
        reminder_minutes = int(reminder_minutes)
        if not 0 <= reminder_minutes <= 1440:
            raise ValueError("Nhắc trước phải từ 0 đến 1.440 phút.")
        with self._lock:
            item = self._owned(user_id, chat_id, schedule_id)
            if "due" in item["sent"]:
                raise ValueError("Lịch này đã hoàn thành, hãy tạo lịch mới nếu muốn săn lại.")
            item.update({
                "title": title,
                "due_at": due.isoformat(),
                "reminder_minutes": reminder_minutes,
                "active": True,
                "sent": [],
            })
            self._save()
            return dict(item)

    def _owned(self, user_id: str, chat_id: str, schedule_id: str) -> dict:
        for item in self._items:
            if (
                item["id"] == str(schedule_id)
                and item["user_id"] == str(user_id)
                and item["chat_id"] == str(chat_id)
            ):
                return item
        raise ValueError("Không tìm thấy lịch này trong cuộc trò chuyện hiện tại.")

    def delete(self, user_id: str, chat_id: str, schedule_id: str):
        with self._lock:
            item = self._owned(user_id, chat_id, schedule_id)
            self._items.remove(item)
            self._save()

    def set_active(self, user_id: str, chat_id: str, schedule_id: str, active: bool) -> dict:
        with self._lock:
            item = self._owned(user_id, chat_id, schedule_id)
            if item["sent"] and "due" in item["sent"]:
                raise ValueError("Lịch này đã hoàn thành, hãy tạo lịch mới nếu muốn săn lại.")
            item["active"] = bool(active)
            self._save()
            return dict(item)

    @staticmethod
    def _migrate_sent(sent, legacy_reminder: int) -> list[str]:
        valid = {"before_15", "before_10", "before_5", "due"}
        migrated = [x for x in sent if x in valid]
        if "before" in sent:
            nearest = min((15, 10, 5), key=lambda minutes: abs(minutes - legacy_reminder))
            marker = f"before_{nearest}"
            if marker not in migrated:
                migrated.append(marker)
        return migrated

    def due_notifications(self, now: datetime | None = None) -> list[tuple[dict, str]]:
        """Send each automatic reminder once, only in the minute after its target."""
        current = (now or datetime.now().astimezone()).astimezone()
        found = []
        with self._lock:
            for item in self._items:
                if not item["active"] or "due" in item["sent"]:
                    continue
                due = datetime.fromisoformat(item["due_at"]).astimezone()
                remaining = (due - current).total_seconds()
                if remaining <= 0:
                    found.append((dict(item), "due"))
                    continue
                for minutes in (15, 10, 5):
                    if (minutes - 1) * 60 < remaining <= minutes * 60:
                        phase = f"before_{minutes}"
                        if phase not in item["sent"]:
                            found.append((dict(item), phase))
                        break
        return found

    def mark_sent(self, schedule_id: str, phase: str):
        if phase not in ("before_15", "before_10", "before_5", "due"):
            raise ValueError("Trạng thái nhắc lịch không hợp lệ.")
        with self._lock:
            item = next((x for x in self._items if x["id"] == str(schedule_id)), None)
            if item is None or phase in item["sent"]:
                return
            item["sent"].append(phase)
            if phase == "due":
                item["active"] = False
            self._save()
