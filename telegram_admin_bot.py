"""Owner/admin command interface for CyanDeal's Telegram bot."""
from __future__ import annotations

import json
import re
import threading
import time
from datetime import datetime
from pathlib import Path
from urllib.error import HTTPError, URLError
import urllib.parse
import urllib.request

from telegram_schedule import DealScheduleStore, parse_schedule_message


USER_ID_RE = re.compile(r"^[0-9]{1,20}$")
RECENT_WINDOWS = {10, 20, 25, 60}
PAGE_SIZE = 10
COMMAND_PERMISSIONS = ("status", "channels", "recent", "test", "admins", "schedule")


class AdminUserStore:
    """Persistent registry of Telegram users discovered through /start."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self._lock = threading.RLock()
        self.owner_id = ""
        self.admin_ids: list[str] = []
        self.users: dict[str, dict] = {}
        self._load()

    def _load(self):
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                return
            owner = str(data.get("owner_id", "")).strip()
            self.owner_id = owner if USER_ID_RE.fullmatch(owner) else ""
            raw_admins = data.get("admin_ids", [])
            if isinstance(raw_admins, list):
                self.admin_ids = sorted({
                    str(x).strip() for x in raw_admins
                    if USER_ID_RE.fullmatch(str(x).strip()) and str(x).strip() != self.owner_id
                })
            raw_users = data.get("users", {})
            if isinstance(raw_users, dict):
                for key, value in raw_users.items():
                    user_id = str(key).strip()
                    if USER_ID_RE.fullmatch(user_id) and isinstance(value, dict):
                        self.users[user_id] = {
                            "user_id": user_id,
                            "first_name": str(value.get("first_name", ""))[:100],
                            "last_name": str(value.get("last_name", ""))[:100],
                            "username": str(value.get("username", ""))[:100],
                            "chat_id": str(value.get("chat_id", ""))[:32],
                            "last_seen": float(value.get("last_seen", 0) or 0),
                            "permissions": [x for x in value.get("permissions", [])
                                            if x in COMMAND_PERMISSIONS],
                        }
            # Migrate older admin IDs into the discovered-user list.
            for user_id in self.admin_ids:
                self.users.setdefault(user_id, {
                    "user_id": user_id, "first_name": "", "last_name": "",
                    "username": "", "chat_id": "", "last_seen": 0,
                    "permissions": list(COMMAND_PERMISSIONS),
                })
        except FileNotFoundError:
            pass
        except (OSError, json.JSONDecodeError, TypeError, ValueError) as exc:
            raise RuntimeError(
                "Không đọc được danh sách Owner/Admin. Hãy kiểm tra file telegram_admin_users.json."
            ) from exc

    def _save(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_suffix(self.path.suffix + ".tmp")
        temp.write_text(json.dumps({
            "owner_id": self.owner_id,
            "admin_ids": self.admin_ids,
            "users": self.users,
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        temp.replace(self.path)

    @staticmethod
    def validate_user_id(value: str) -> str:
        user_id = str(value).strip()
        if not USER_ID_RE.fullmatch(user_id):
            raise ValueError("Telegram User ID không hợp lệ.")
        return user_id

    def record_user(self, user: dict, chat: dict | None = None):
        user_id = self.validate_user_id(user.get("id", ""))
        with self._lock:
            current = self.users.setdefault(user_id, {
                "user_id": user_id, "first_name": "", "last_name": "",
                "username": "", "chat_id": "", "last_seen": 0,
                "permissions": [],
            })
            current.update({
                "first_name": str(user.get("first_name", current["first_name"]))[:100],
                "last_name": str(user.get("last_name", current["last_name"]))[:100],
                "username": str(user.get("username", current["username"]))[:100],
                "chat_id": str((chat or {}).get("id", current["chat_id"]))[:32],
                "last_seen": time.time(),
            })
            self._save()
            return dict(current)

    def set_owner_once(self, user_id: str):
        user_id = self.validate_user_id(user_id)
        with self._lock:
            if self.owner_id and self.owner_id != user_id:
                raise ValueError("Owner đã được thiết lập và không thể thay đổi tại đây.")
            if user_id not in self.users:
                raise ValueError("Owner phải là người đã nhắn /start với bot và xuất hiện trong danh sách.")
            self.owner_id = user_id
            self.admin_ids = [x for x in self.admin_ids if x != user_id]
            self._save()

    def add_admin(self, user_id: str, permissions=None):
        user_id = self.validate_user_id(user_id)
        with self._lock:
            if not self.owner_id:
                raise ValueError("Cần thiết lập Owner từ danh sách người đã nhắn /start.")
            if user_id == self.owner_id:
                raise ValueError("Tài khoản Owner đã có toàn quyền.")
            if user_id not in self.users:
                raise ValueError("Người dùng chưa nhắn /start với bot.")
            if user_id not in self.admin_ids:
                self.admin_ids.append(user_id)
                self.admin_ids.sort()
            self.users[user_id]["permissions"] = sorted(
                set(permissions if permissions is not None else COMMAND_PERMISSIONS)
                & set(COMMAND_PERMISSIONS)
            )
            self._save()

    def remove_admin(self, user_id: str):
        user_id = self.validate_user_id(user_id)
        with self._lock:
            if user_id == self.owner_id:
                raise ValueError("Không thể thu hồi quyền Owner.")
            if user_id not in self.admin_ids:
                raise ValueError("ID này không nằm trong danh sách Admin.")
            self.admin_ids.remove(user_id)
            if user_id in self.users:
                self.users[user_id]["permissions"] = []
            self._save()

    def set_admin_permissions(self, user_id: str, permissions):
        user_id = self.validate_user_id(user_id)
        with self._lock:
            if user_id not in self.admin_ids:
                raise ValueError("Chỉ có thể phân quyền cho Admin đã được cấp.")
            self.users[user_id]["permissions"] = sorted(
                set(permissions) & set(COMMAND_PERMISSIONS)
            )
            self._save()

    def role(self, user_id: str) -> str:
        user_id = str(user_id).strip()
        with self._lock:
            if user_id and user_id == self.owner_id:
                return "owner"
            if user_id and user_id in self.admin_ids:
                return "admin"
        return ""

    def permissions_for(self, user_id: str) -> list[str]:
        if self.role(user_id) == "owner":
            return list(COMMAND_PERMISSIONS)
        with self._lock:
            return list(self.users.get(str(user_id).strip(), {}).get("permissions", []))

    def is_allowed(self, user_id: str, command: str) -> bool:
        return command in self.permissions_for(user_id)


    def snapshot(self) -> dict:
        with self._lock:
            return {
                "owner_id": self.owner_id,
                "admin_ids": list(self.admin_ids),
                "users": sorted(
                    [dict(value) for value in self.users.values()],
                    key=lambda item: (item.get("first_name", "").casefold(), item["user_id"]),
                ),
            }


class TelegramAdminBot:
    """Long-poll command handler. Uses the same bot token as the deal notifier."""

    def __init__(self, token: str, store: AdminUserStore, state_path: str | Path,
                 history_provider, status_provider, channels_provider, test_provider,
                 expanded_provider=None, purchase_links_provider=None, log=None):
        self.token = str(token).strip()
        self.store = store
        self.state_path = Path(state_path)
        self.history_provider = history_provider
        self.status_provider = status_provider
        self.channels_provider = channels_provider
        self.test_provider = test_provider
        self.expanded_provider = expanded_provider or (lambda _key: None)
        self.purchase_links_provider = purchase_links_provider or (lambda _key: [])
        self.log = log or (lambda _message: None)
        self.offset = self._load_offset()
        self._registered_commands = False
        self.schedule_store = DealScheduleStore(self.state_path.with_name("deal_schedules.json"))
        self.pending_schedule_path = self.state_path.with_name("pending_schedule_inputs.json")
        self._pending_schedule_inputs = self._load_pending_schedule_inputs()

    def _load_offset(self) -> int:
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
            return max(0, int(data.get("offset", 0)))
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            return 0

    def _save_offset(self):
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.state_path.with_suffix(self.state_path.suffix + ".tmp")
        temp.write_text(json.dumps({"offset": self.offset}, indent=2), encoding="utf-8")
        temp.replace(self.state_path)
    
    def _load_pending_schedule_inputs(self) -> dict[tuple[str, str], float]:
        """Restore in-progress /taolich prompts after an app or bot restart."""
        try:
            payload = json.loads(self.pending_schedule_path.read_text(encoding="utf-8"))
            entries = payload.get("pending", []) if isinstance(payload, dict) else []
            now = time.time()
            restored = {}
            for item in entries:
                if not isinstance(item, dict):
                    continue
                user_id = str(item.get("user_id", "")).strip()
                chat_id = str(item.get("chat_id", "")).strip()
                expires_at = float(item.get("expires_at", 0) or 0)
                # Keep recently expired prompts so the next user message gets
                # an explicit timeout reply instead of being silently ignored.
                if user_id and chat_id and expires_at > now - 86400:
                    restored[(user_id, chat_id)] = expires_at
            return restored
        except FileNotFoundError:
            return {}
        except (OSError, ValueError, TypeError, json.JSONDecodeError) as exc:
            self.log(f"Không đọc được trạng thái chờ tạo lịch; yêu cầu /taolich mới: {exc}")
            return {}

    def _save_pending_schedule_inputs(self):
        """Atomically persist pending prompts without storing message contents."""
        self.pending_schedule_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "pending": [
                {"user_id": user_id, "chat_id": chat_id, "expires_at": expires_at}
                for (user_id, chat_id), expires_at in self._pending_schedule_inputs.items()
            ]
        }
        temp = self.pending_schedule_path.with_suffix(self.pending_schedule_path.suffix + ".tmp")
        temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        temp.replace(self.pending_schedule_path)

    def _api(self, method: str, payload: dict, timeout: int = 12) -> dict:
        body = urllib.parse.urlencode({
            key: json.dumps(value, ensure_ascii=False) if isinstance(value, (dict, list)) else value
            for key, value in payload.items()
        }).encode("utf-8")
        request = urllib.request.Request(
            f"https://api.telegram.org/bot{self.token}/{method}",
            data=body,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                result = json.loads(response.read().decode("utf-8", "replace"))
        except HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")
            raise RuntimeError(f"Telegram HTTP {exc.code}: {detail}") from exc
        except URLError as exc:
            raise RuntimeError(f"Không kết nối được Telegram: {exc.reason}") from exc
        if not result.get("ok"):
            raise RuntimeError(str(result.get("description") or result))
        return result

    def _send(self, chat_id: str, text: str, keyboard=None, force_reply: bool = False):
        payload = {"chat_id": str(chat_id), "text": str(text)[:4000], "disable_web_page_preview": True}
        if force_reply:
            payload["reply_markup"] = {
                "force_reply": True,
                "input_field_placeholder": "Nhập ngày giờ và nội dung lịch...",
                "selective": True,
            }
        elif keyboard:
            payload["reply_markup"] = {"inline_keyboard": keyboard}
        return self._api("sendMessage", payload)

    def _edit(self, chat_id: str, message_id: int, text: str, keyboard=None):
        payload = {"chat_id": str(chat_id), "message_id": int(message_id),
                   "text": str(text)[:4000], "disable_web_page_preview": True}
        if keyboard:
            payload["reply_markup"] = {"inline_keyboard": keyboard}
        else:
            payload["reply_markup"] = {"inline_keyboard": []}
        return self._api("editMessageText", payload)

    def _expand_alert_in_place(self, message: dict, detail: str):
        """Expand an alert by editing the tapped Telegram message, never sending a new one."""
        chat_id = str((message.get("chat") or {}).get("id", "")).strip()
        message_id = int(message.get("message_id") or 0)
        if not chat_id or not message_id:
            raise ValueError("Thiếu thông tin tin nhắn cần mở rộng.")

        # Keep purchase URL buttons, but remove the now-unneeded Xem thêm callback.
        markup = message.get("reply_markup") or {}
        rows = markup.get("inline_keyboard") or []
        keyboard = [
            [button for button in row if not button.get("callback_data", "").startswith("more:")]
            for row in rows
        ]
        keyboard = [row for row in keyboard if row]
        payload = {"chat_id": chat_id, "message_id": message_id}

        if message.get("photo") and len(str(detail)) > 1024:
            # Photo captions are limited to 1,024 characters. Keep the original
            # photo alert intact and send the complete expanded description only
            # after the user taps "Xem thêm".
            self._send(chat_id, str(detail)[:4000])
            self._api("editMessageReplyMarkup", {
                "chat_id": chat_id,
                "message_id": message_id,
                "reply_markup": {"inline_keyboard": keyboard},
            })
            return {"ok": True, "description": "Expanded details sent separately"}
        if message.get("photo"):
            payload["caption"] = str(detail)
            method = "editMessageCaption"
        else:
            payload["text"] = str(detail)[:4000]
            payload["disable_web_page_preview"] = True
            method = "editMessageText"

        payload["reply_markup"] = {"inline_keyboard": keyboard}
        return self._api(method, payload)


    def _send_purchase_details(self, message: dict, detail: str, links: list[str]):
        """Send one readable message with the full deal description and all product URLs."""
        chat_id = str((message.get("chat") or {}).get("id", "")).strip()
        if not chat_id:
            raise ValueError("Thiếu thông tin cuộc trò chuyện để gửi danh sách link.")

        full_text = str(detail or "").strip()
        missing_links = [url for url in links[:20] if url not in full_text]
        if missing_links:
            full_text += "\n\n🛒 Link mua sản phẩm:\n"
            full_text += "\n".join(
                f"{index}. {url}" for index, url in enumerate(links[:20], 1)
            )
        if not full_text:
            raise ValueError("Không còn nội dung hoặc link mua hàng.")
        return self._send(chat_id, full_text[:4000])

    def _answer_callback(self, callback_id: str, text: str = ""):
        self._api("answerCallbackQuery", {"callback_query_id": callback_id, "text": text[:180]})

    def _set_commands(self):
        if self._registered_commands:
            return
        self._api("setMyCommands", {"commands": [
            {"command": "start", "description": "Đăng ký người dùng và xem quyền"},
            {"command": "help", "description": "Xem lệnh quản trị"},
            {"command": "status", "description": "Tình trạng CyanDeal"},
            {"command": "channels", "description": "Tình trạng các kênh nguồn"},
            {"command": "recent", "description": "Deal đã gửi gần đây"},
            {"command": "test", "description": "Gửi tin thử đến nhóm thông báo"},
            {"command": "admins", "description": "Danh sách Owner/Admin"},
            {"command": "addadmin", "description": "Owner: cấp quyền Admin"},
            {"command": "removeadmin", "description": "Owner: thu hồi quyền Admin"},
            {"command": "lich", "description": "Xem và quản lý lịch săn deal"},
            {"command": "taolich", "description": "Tạo lịch săn deal mới"},
            {"command": "sualich", "description": "Sửa một lịch săn deal"},
            {"command": "batlich", "description": "Bật một lịch săn deal"},
            {"command": "tatlich", "description": "Tắt một lịch săn deal"},
            {"command": "xoalich", "description": "Xóa một lịch săn deal"},
        ]})
        self._registered_commands = True

    @staticmethod
    def _help_text(role: str, permissions=None) -> str:
        descriptions = {
            "status": "/status — tình trạng bot",
            "channels": "/channels — tình trạng các kênh nguồn",
            "recent": "/recent — deal đã gửi gần đây; thêm 10, 20, 25 hoặc 60 để chọn khoảng thời gian",
            "test": "/test — gửi tin thử đến nhóm thông báo",
            "admins": "/admins — xem Owner/Admin",
            "schedule": "/lich — xem, bật/tắt hoặc xóa lịch săn deal",
        }
        allowed = list(COMMAND_PERMISSIONS) if role == "owner" else list(permissions or [])
        lines = ["🤖 CyanDeal — lệnh anh/chị được cấp quyền"]
        lines.extend(descriptions[name] for name in COMMAND_PERMISSIONS if name in allowed)
        if role == "owner":
            lines.extend([
                "/addadmin <Telegram User ID> — cấp quyền Admin",
                "/removeadmin <Telegram User ID> — thu hồi quyền Admin",
            ])
        if not allowed and role != "owner":
            lines.append("Chưa được cấp quyền chạy lệnh vận hành.")
        lines.append("Mỗi trang /recent hiển thị tối đa 10 deal.")
        if "schedule" in allowed or role == "owner":
            lines.append("/taolich — sau đó gửi: 19/12 9h Săn deal 100%")
            lines.append("Giờ nhận 9, 9h, 9:1, 9:01, 9h30 hoặc 21:00; thiếu phút thì hiểu là :00.")
            lines.append("Tự động nhắc trước 15 phút, 10 phút, 5 phút và đúng giờ; ngày tự dùng năm hiện tại.")
            lines.append("/sualich ID | YYYY-MM-DD giờ | Nội dung — sửa lịch; giờ dùng cùng định dạng linh hoạt.")
            lines.append("/xoalich ID — xóa lịch; /batlich ID hoặc /tatlich ID — bật/tắt lịch.")
        return "\n".join(lines)

    def _recent_page(self, chat_id: str, window: int, page: int, message_id=None):
        records = self.history_provider(window)
        pages = max(1, (len(records) + PAGE_SIZE - 1) // PAGE_SIZE)
        page = max(0, min(page, pages - 1))
        selected = records[page * PAGE_SIZE:(page + 1) * PAGE_SIZE]
        if not selected:
            body = f"Chưa có deal nào được gửi trong {window} phút gần nhất."
        else:
            lines = [f"🧾 DEAL ĐÃ GỬI · {window} PHÚT GẦN ĐÂY · TRANG {page + 1}/{pages}"]
            for index, item in enumerate(selected, page * PAGE_SIZE + 1):
                stamp = time.strftime("%H:%M", time.localtime(float(item.get("timestamp", 0))))
                kind = "🚨 LỖI GIÁ" if item.get("kind") == "error" else "🔥 DEAL"
                channel = str(item.get("channel") or "không rõ")
                snippet = " ".join(str(item.get("text") or "").split())
                if len(snippet) > 190:
                    snippet = snippet[:187] + "..."
                lines.append(f"\n{index}. {stamp} · {kind} · @{channel}\n{snippet}")
                link = str(item.get("url") or "")
                if link:
                    lines.append(link)
            body = "\n".join(lines)
        keyboard = []
        row = []
        if page > 0:
            row.append({"text": "⬅ Trước", "callback_data": f"recent|{window}|{page - 1}"})
        if page + 1 < pages:
            row.append({"text": "Tiếp ➡", "callback_data": f"recent|{window}|{page + 1}"})
        if row:
            keyboard.append(row)
        if message_id is None:
            self._send(chat_id, body, keyboard or None)
        else:
            self._edit(chat_id, message_id, body, keyboard or None)

    def _schedule_keyboard(self, items: list[dict]):
        keyboard = []
        for item in items[:20]:
            toggle_text = "⏸ Tắt" if item.get("active") else "▶ Bật"
            keyboard.append([
                {"text": f"{toggle_text} · {item['id']}", "callback_data": f"sched|toggle|{item['id']}"},
                {"text": f"🗑 Xóa · {item['id']}", "callback_data": f"sched|delete|{item['id']}"},
            ])
        return keyboard

    def _schedule_list_text(self, user_id: str, chat_id: str) -> tuple[str, list[list[dict]] | None]:
        items = self.schedule_store.list_for_user(user_id, chat_id)
        if not items:
            return ("⏰ ANH CHƯA CÓ LỊCH SĂN DEAL NÀO.\n\n"
                    "Tạo nhanh bằng một lệnh duy nhất:\n"
                    "/taolich 19/12 17h55 Săn deal 100%\n\n"
                    "Hoặc gửi /taolich rồi bấm Trả lời (Reply) tin nhắn hướng dẫn của bot.\n"
                    "Bot tự nhắc trước 15 phút, 10 phút, 5 phút và đúng giờ."), None
        lines = ["⏰ LỊCH SĂN DEAL CỦA ANH"]
        for item in sorted(items, key=lambda x: x["due_at"]):
            due = datetime.fromisoformat(item["due_at"]).astimezone()
            state = "🟢 ĐANG BẬT" if item["active"] else ("✅ HOÀN THÀNH" if "due" in item["sent"] else "⚪ ĐANG TẮT")
            reminder = "tự nhắc 15p · 10p · 5p · đúng giờ"
            lines.append(f"\n🆔 {item['id']} · {state}\n📅 {due.strftime('%d/%m/%Y %H:%M')}\n🎯 {item['title']}\n🔔 {reminder}")
        if len(items) > 20:
            lines.append("\nChỉ hiển thị nút thao tác cho 20 lịch đầu tiên; dùng lệnh ID để quản lý lịch khác.")
        return "\n".join(lines), self._schedule_keyboard(items)

    def _dispatch_due_schedules(self):
        for item, phase in self.schedule_store.due_notifications():
            due = datetime.fromisoformat(item["due_at"]).astimezone()
            when = due.strftime("%d/%m/%Y lúc %H:%M")
            if phase.startswith("before_"):
                minutes = int(phase.split("_", 1)[1])
                message = (f"🔔 CÒN {minutes} PHÚT NỮA ĐẾN GIỜ SĂN DEAL!\n\n"
                           f"⏰ {when}\n🎯 {item['title']}\n\nChuẩn bị săn deal nhé anh!")
            else:
                message = (f"🚨 ĐẾN GIỜ SĂN DEAL!\n\n⏰ {when}\n🎯 {item['title']}\n\n"
                           "Anh kiểm tra deal ngay nhé!")
            try:
                self._send(item["chat_id"], message)
                self.schedule_store.mark_sent(item["id"], phase)
                self.log(f"Đã gửi nhắc lịch săn deal {item['id']} ({phase}).")
            except Exception as exc:
                self.log(f"Chưa gửi được lịch săn deal {item['id']}; sẽ thử lại: {exc}")

    def _handle_command(self, message: dict):
        chat = message.get("chat") or {}
        chat_id = str(chat.get("id", "")).strip()
        user = message.get("from") or {}
        user_id = str(user.get("id", "")).strip()
        text = str(message.get("text") or "").strip()
        if not chat_id or not user_id:
            return
        if not text.startswith("/"):
            pending_key = (user_id, chat_id)
            pending_until = self._pending_schedule_inputs.pop(pending_key, None)
            if pending_until is None:
                return
            self._save_pending_schedule_inputs()
            if pending_until < time.time():
                self._send(chat_id, "⌛ Yêu cầu tạo lịch đã hết hạn (10 phút). Anh gửi /taolich để bắt đầu lại nhé.")
                self.log(f"Yêu cầu /taolich hết hạn cho user {user_id} trong chat {chat_id}.")
                return
            try:
                due_text, title, reminder = parse_schedule_message(text)
                item = self.schedule_store.add(user_id, chat_id, due_text, title, reminder)
                due = datetime.fromisoformat(item["due_at"]).astimezone()
                self._send(chat_id, f"✅ ĐÃ TẠO LỊCH SĂN DEAL\n\n🆔 {item['id']}\n📅 {due.strftime('%d/%m/%Y %H:%M')}\n🎯 {item['title']}\n🔔 Tự nhắc: 15p · 10p · 5p · đúng giờ")
                self.log(f"Đã tạo lịch săn deal {item['id']} cho user {user_id} trong chat {chat_id}.")
            except Exception as exc:
                self._send(chat_id, "❌ Không tạo được lịch: " + str(exc) + "\n\nGửi lại /taolich để thử lại.")
                self.log(f"Tạo lịch săn deal thất bại cho user {user_id}: {exc}")
            return
        parts = text.split()
        command = parts[0].split("@", 1)[0].lower()
        args = parts[1:]
        if command in ("/start", "/id"):
            self.store.record_user(user, chat)
            role = self.store.role(user_id)
            role_text = {"owner": "Owner — toàn quyền", "admin": "Admin — quyền vận hành"}.get(role, "Chưa được cấp quyền quản trị")
            self._send(chat_id,
                f"🤖 CyanDeal đã kết nối.\nTelegram User ID: {user_id}\nQuyền hiện tại: {role_text}\n\n"
                + (self._help_text(role, self.store.permissions_for(user_id)) if role else "Bạn đã được ghi nhận trong danh sách người dùng. Owner sẽ thấy tên, username và Telegram ID của bạn trong tab Quản lý người dùng để cấp quyền."))
            return
        role = self.store.role(user_id)
        if not role:
            self._send(chat_id, "🔒 Tài khoản này chưa được Owner cấp quyền quản trị.")
            return
        if command in ("/help", "/commands"):
            self._send(chat_id, self._help_text(role, self.store.permissions_for(user_id)))
        elif command == "/status":
            if not self.store.is_allowed(user_id, "status"):
                self._send(chat_id, "🔒 Anh/chị chưa được cấp quyền /status.")
                return
            info = self.status_provider()
            state = "ĐANG THEO DÕI" if info.get("running") else "ĐANG DỪNG"
            self._send(chat_id,
                f"📡 CyanDeal: {state}\n"
                f"Kênh đọc được: {info.get('channels_ok', 0)}/{info.get('channels_total', 0)}\n"
                f"Bài mới: {info.get('new_posts', 0)} · Tin gửi: {info.get('sent', 0)} · Trùng bỏ: {info.get('duplicates', 0)}\n"
                f"Kiểm tra gần nhất: {info.get('checked_at', 'chưa có dữ liệu')}")
        elif command == "/channels":
            if not self.store.is_allowed(user_id, "channels"):
                self._send(chat_id, "🔒 Anh/chị chưa được cấp quyền /channels.")
                return
            channels = self.channels_provider()
            lines = ["📡 DANH SÁCH KÊNH NGUỒN"]
            for item in channels:
                mark = "🟢 ON" if item.get("enabled") else "⚪ OFF"
                health = "· đọc được" if item.get("ok") else ("· lỗi: " + str(item.get("error")) if item.get("error") else "")
                lines.append(f"{mark} @{item.get('username')} {health}")
            self._send(chat_id, "\n".join(lines)[:3900] if len(lines) > 1 else "Chưa có kênh nào.")
        elif command == "/recent":
            if not self.store.is_allowed(user_id, "recent"):
                self._send(chat_id, "🔒 Anh/chị chưa được cấp quyền /recent.")
                return
            window = 20
            if args:
                try:
                    window = int(args[0])
                except ValueError:
                    window = 0
            if window not in RECENT_WINDOWS:
                self._send(chat_id, "Dùng: /recent hoặc /recent 10, /recent 20, /recent 25, /recent 60.")
                return
            self._recent_page(chat_id, window, 0)
        elif command == "/test":
            if not self.store.is_allowed(user_id, "test"):
                self._send(chat_id, "🔒 Anh/chị chưa được cấp quyền /test.")
                return
            try:
                result = self.test_provider()
                self._send(chat_id, "✅ Đã gửi tin thử đến: " + ", ".join(result))
            except Exception as exc:
                self._send(chat_id, "❌ Không gửi được tin thử: " + str(exc)[:700])
        elif command == "/admins":
            if not self.store.is_allowed(user_id, "admins"):
                self._send(chat_id, "🔒 Anh/chị chưa được cấp quyền /admins.")
                return
            snapshot = self.store.snapshot()
            lines = ["👥 QUẢN LÝ QUYỀN"]
            owner_user = next((item for item in snapshot["users"]
                               if item["user_id"] == snapshot["owner_id"]), None)
            owner_name = " ".join(x for x in (
                (owner_user or {}).get("first_name", ""),
                (owner_user or {}).get("last_name", ""),
            ) if x).strip()
            lines.append(
                f"👑 Owner: {owner_name or 'chưa thiết lập'} · {snapshot['owner_id'] or 'chưa thiết lập'}"
            )
            for user_id in snapshot["admin_ids"]:
                user = next((item for item in snapshot["users"] if item["user_id"] == user_id), {})
                name = " ".join(x for x in (user.get("first_name", ""), user.get("last_name", "")) if x).strip()
                username = f" (@{user['username']})" if user.get("username") else ""
                permissions = ", ".join(user.get("permissions", [])) or "chưa cấp lệnh"
                lines.append(f"🛡 Admin: {name or user_id}{username} · {user_id} · {permissions}")
            self._send(chat_id, "\n".join(lines))
        elif command == "/lich":
            if not self.store.is_allowed(user_id, "schedule"):
                self._send(chat_id, "🔒 Anh/chị chưa được cấp quyền quản lý lịch săn deal.")
                return
            body, keyboard = self._schedule_list_text(user_id, chat_id)
            self._send(chat_id, body, keyboard)
        elif command == "/taolich":
            if not self.store.is_allowed(user_id, "schedule"):
                self._send(chat_id, "🔒 Anh/chị chưa được cấp quyền quản lý lịch săn deal.")
                return
            raw = text[len(parts[0]):].strip()
            if not raw:
                self._pending_schedule_inputs[(user_id, chat_id)] = time.time() + 600
                self._save_pending_schedule_inputs()
                self._send(chat_id, "⏰ Anh bấm Trả lời (Reply) ngay tin nhắn này rồi gửi nội dung lịch nhé.\n\nVí dụ:\n19/12 17h55 Săn deal 100%\n\nHoặc tạo nhanh bằng một lệnh duy nhất:\n/taolich 19/12 17h55 Săn deal 100%\n\n• Ngày/tháng, tự dùng năm hiện tại.\n• Giờ nhận 9, 9h, 9:1, 9:01, 9h30, 17h55 hoặc 21:00.\n• Nếu chỉ ghi giờ, phút mặc định là 00.\n• Bot tự nhắc trước 15 phút, 10 phút, 5 phút và đúng giờ.\n• Anh có 10 phút để trả lời tin nhắn này.", force_reply=True)
                return
            try:
                due_text, title, reminder = parse_schedule_message(raw)
                item = self.schedule_store.add(user_id, chat_id, due_text, title, reminder)
                due = datetime.fromisoformat(item["due_at"]).astimezone()
                self._send(chat_id, f"✅ ĐÃ TẠO LỊCH SĂN DEAL\n\n🆔 {item['id']}\n📅 {due.strftime('%d/%m/%Y %H:%M')}\n🎯 {item['title']}\n🔔 Nhắc trước: {reminder} phút\n\nDùng /lich để xem và quản lý lịch.")
            except Exception as exc:
                self._send(chat_id, "❌ " + str(exc))
        elif command == "/sualich":
            if not self.store.is_allowed(user_id, "schedule"):
                self._send(chat_id, "🔒 Anh/chị chưa được cấp quyền quản lý lịch săn deal.")
                return
            raw = text[len(parts[0]):].strip()
            fields = [x.strip() for x in raw.split("|", 3)]
            if len(fields) not in (3, 4):
                self._send(chat_id, "Cú pháp:\n/sualich ID | YYYY-MM-DD giờ | Nội dung deal")
                return
            try:
                item = self.schedule_store.update(user_id, chat_id, fields[0], fields[1], fields[2], 15)
                due = datetime.fromisoformat(item["due_at"]).astimezone()
                self._send(chat_id, f"✏️ ĐÃ CẬP NHẬT LỊCH {item['id']}\n\n📅 {due.strftime('%d/%m/%Y %H:%M')}\n🎯 {item['title']}\n🔔 Tự nhắc: 15p · 10p · 5p · đúng giờ")
            except Exception as exc:
                self._send(chat_id, "❌ " + str(exc))
        elif command in ("/xoalich", "/batlich", "/tatlich"):
            if not self.store.is_allowed(user_id, "schedule"):
                self._send(chat_id, "🔒 Anh/chị chưa được cấp quyền quản lý lịch săn deal.")
                return
            if len(args) != 1:
                self._send(chat_id, f"Cú pháp: {command} ID (xem ID bằng /lich).")
                return
            try:
                if command == "/xoalich":
                    self.schedule_store.delete(user_id, chat_id, args[0])
                    self._send(chat_id, f"🗑 Đã xóa lịch {args[0]}.")
                else:
                    active = command == "/batlich"
                    self.schedule_store.set_active(user_id, chat_id, args[0], active)
                    self._send(chat_id, f"{'🟢 Đã bật' if active else '⚪ Đã tắt'} lịch {args[0]}.")
            except Exception as exc:
                self._send(chat_id, "❌ " + str(exc))
        elif command == "/addadmin":
            if role != "owner":
                self._send(chat_id, "🔒 Chỉ Owner mới được cấp quyền Admin.")
            elif len(args) != 1:
                self._send(chat_id, "Cú pháp: /addadmin <Telegram User ID>")
            else:
                try:
                    self.store.add_admin(args[0])
                    self.log(f"Owner đã cấp quyền Admin cho Telegram User ID {args[0]}.")
                    self._send(chat_id, f"✅ Đã cấp quyền Admin cho {args[0]}. Người đó cần nhắn /start với bot.")
                except Exception as exc:
                    self._send(chat_id, "❌ " + str(exc))
        elif command == "/removeadmin":
            if role != "owner":
                self._send(chat_id, "🔒 Chỉ Owner mới được thu hồi quyền Admin.")
            elif len(args) != 1:
                self._send(chat_id, "Cú pháp: /removeadmin <Telegram User ID>")
            else:
                try:
                    self.store.remove_admin(args[0])
                    self.log(f"Owner đã thu hồi quyền Admin của Telegram User ID {args[0]}.")
                    self._send(chat_id, f"✅ Đã thu hồi quyền Admin của {args[0]}.")
                except Exception as exc:
                    self._send(chat_id, "❌ " + str(exc))
        else:
            self._send(chat_id, "Lệnh chưa được hỗ trợ. Gửi /help để xem danh sách.")

    def _handle_callback(self, callback: dict):
        user = callback.get("from") or {}
        user_id = str(user.get("id", "")).strip()
        message = callback.get("message") or {}
        chat_id = str((message.get("chat") or {}).get("id", "")).strip()
        message_id = (message.get("message_id") or 0)
        data = str(callback.get("data") or "")
        if data.startswith("buy:"):
            key = data.split(":", 1)[1]
            links = self.purchase_links_provider(key)
            detail = self.expanded_provider(key)
            if links:
                try:
                    self._send_purchase_details(message, detail or "", links)
                    self._answer_callback(str(callback.get("id") or ""), "Đã gửi mô tả và toàn bộ link sản phẩm.")
                except Exception as exc:
                    self._answer_callback(str(callback.get("id") or ""), "Không thể gửi danh sách link.")
                    self.log(f"Không thể gửi mô tả và link mua hàng Telegram: {exc}")
            else:
                self._answer_callback(str(callback.get("id") or ""), "Danh sách link đã hết hạn.")
            return
        if data.startswith("more:"):
            key = data.split(":", 1)[1]
            detail = self.expanded_provider(key)
            if detail:
                try:
                    self._expand_alert_in_place(message, detail)
                    self._answer_callback(str(callback.get("id") or ""), "Đã mở rộng nội dung.")
                except Exception as exc:
                    self._answer_callback(str(callback.get("id") or ""), "Không thể mở rộng tin nhắn.")
                    self.log(f"Không thể mở rộng cảnh báo Telegram tại chỗ: {exc}")
            else:
                self._answer_callback(str(callback.get("id") or ""), "Nội dung chi tiết đã hết hạn.")
            return
        if data.startswith("sched|"):
            if not self.store.is_allowed(user_id, "schedule"):
                self._answer_callback(str(callback.get("id") or ""), "Không có quyền quản lý lịch.")
                return
            try:
                _, action, schedule_id = data.split("|", 2)
                if action == "delete":
                    self.schedule_store.delete(user_id, chat_id, schedule_id)
                    result_text = f"Đã xóa lịch {schedule_id}."
                elif action == "toggle":
                    current = next((x for x in self.schedule_store.list_for_user(user_id, chat_id) if x["id"] == schedule_id), None)
                    if current is None:
                        raise ValueError("Không tìm thấy lịch này.")
                    updated = self.schedule_store.set_active(user_id, chat_id, schedule_id, not current["active"])
                    result_text = f"Đã {'bật' if updated['active'] else 'tắt'} lịch {schedule_id}."
                else:
                    raise ValueError("Nút thao tác không hợp lệ.")
                body, keyboard = self._schedule_list_text(user_id, chat_id)
                self._edit(chat_id, message_id, body, keyboard)
                self._answer_callback(str(callback.get("id") or ""), result_text)
            except Exception as exc:
                self._answer_callback(str(callback.get("id") or ""), str(exc))
            return
        if not self.store.is_allowed(user_id, "recent"):
            self._answer_callback(str(callback.get("id") or ""), "Không có quyền xem trang này.")
            return
        try:
            prefix, window, page = data.split("|", 2)
            if prefix != "recent":
                raise ValueError
            window, page = int(window), int(page)
            if window not in RECENT_WINDOWS or page < 0:
                raise ValueError
            self._answer_callback(str(callback.get("id") or ""))
            self._recent_page(chat_id, window, page, message_id=message_id)
        except Exception:
            self._answer_callback(str(callback.get("id") or ""), "Nút không còn hợp lệ.")

    def poll_once(self) -> int:
        # Long polling gets a wider HTTP timeout than Telegram's server-side wait.
        result = self._api("getUpdates", {
            "offset": self.offset, "timeout": 10,
            "allowed_updates": ["message", "callback_query"],
        }, timeout=20)
        updates = result.get("result") or []
        for update in updates:
            self.offset = max(self.offset, int(update.get("update_id", 0)) + 1)
            try:
                if update.get("message"):
                    self._handle_command(update["message"])
                elif update.get("callback_query"):
                    self._handle_callback(update["callback_query"])
            except Exception as exc:
                self.log(f"Lệnh Telegram không xử lý được: {exc}")
        if updates:
            self._save_offset()
        return len(updates)

    def run(self, stop_event):
        backoff = 5
        was_disconnected = False
        while not stop_event.is_set():
            try:
                self._set_commands()
                self.poll_once()
                self._dispatch_due_schedules()
                if was_disconnected:
                    self.log("Bot quản trị Telegram đã kết nối lại.")
                    was_disconnected = False
                backoff = 5
            except Exception as exc:
                message = str(exc)
                was_disconnected = True
                self.log(f"Bot lệnh quản trị Telegram: {message}")
                if "409" in message or "Conflict" in message:
                    self.log("Bot lệnh bị xung đột getUpdates; kiểm tra xem có tiến trình khác dùng cùng Bot Token không.")
                    return
                retry_match = re.search(r"retry\s+after\s+(\d+)", message, re.IGNORECASE)
                if not retry_match:
                    retry_match = re.search(r'"retry_after"\s*:\s*(\d+)', message, re.IGNORECASE)
                wait_seconds = max(backoff, int(retry_match.group(1)) + 1) if retry_match else backoff
                self.log(f"Bot quản trị sẽ tự kết nối lại sau {wait_seconds} giây.")
                stop_event.wait(wait_seconds)
                backoff = min(30, max(5, backoff * 2))
