"""Telegram private-link intake for CyanDeal product analysis."""
from __future__ import annotations

import json
import re
import time
from urllib.error import HTTPError, URLError
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Callable

from telegram_sender import send_message


URL_RE = re.compile(r"https?://[^\s<>]+", re.IGNORECASE)


class TelegramProductLinkBot:
    """Long-poll Telegram updates and analyze links only in allow-listed chats.

    /start is answered in any chat with that chat's ID so the owner can add it
    to the desktop allow-list. Product URLs are analyzed only after allow-listing.
    """

    def __init__(self, state_path: str | Path, allowed_chat_ids: list[str]):
        self.state_path = Path(state_path)
        self.allowed_chat_ids = {str(x).strip() for x in allowed_chat_ids if str(x).strip()}
        self.offset = 0
        try:
            state = json.loads(self.state_path.read_text(encoding="utf-8"))
            self.offset = max(0, int(state.get("offset", 0)))
        except Exception:
            self.offset = 0

    @staticmethod
    def _api(token: str, method: str, payload: dict, timeout: int = 15) -> dict:
        body = urllib.parse.urlencode({
            key: json.dumps(value, ensure_ascii=False) if isinstance(value, (dict, list)) else value
            for key, value in payload.items()
        }).encode("utf-8")
        request = urllib.request.Request(
            f"https://api.telegram.org/bot{token}/{method}",
            data=body,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                result = json.loads(response.read().decode("utf-8", "replace"))
        except HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")
            if exc.code == 409 or "Conflict" in detail:
                raise RuntimeError("Telegram báo xung đột getUpdates (409). Có thể một chương trình khác đang nhận tin bằng cùng Bot Token. Hãy chỉ chạy một CyanDeal và tắt webhook/tiến trình polling khác.") from exc
            raise RuntimeError(f"Telegram HTTP {exc.code}: {detail}") from exc
        except URLError as exc:
            raise RuntimeError(f"Không kết nối được Telegram: {exc.reason}") from exc
        if not result.get("ok"):
            description = str(result.get("description") or result)
            if result.get("error_code") == 409 or "Conflict" in description:
                raise RuntimeError("Telegram báo xung đột getUpdates (409). Có thể một chương trình khác đang nhận tin bằng cùng Bot Token. Hãy chỉ chạy một CyanDeal và tắt webhook/tiến trình polling khác.")
            raise RuntimeError("Telegram API từ chối yêu cầu: " + description)
        return result

    def check_polling_ready(self, token: str) -> None:
        result = self._api(token, "getWebhookInfo", {}, timeout=8)
        webhook_url = str((result.get("result") or {}).get("url") or "").strip()
        if webhook_url:
            raise RuntimeError("Bot Token đang bật webhook nên không thể nhận link bằng getUpdates. CyanDeal không tự xóa webhook; hãy tắt webhook ở dịch vụ đang dùng hoặc dùng Bot Token riêng cho CyanDeal.")

    def poll_once(self, token: str, analyze_url: Callable[[str], str]) -> int:
        result = self._api(token, "getUpdates", {
            "offset": self.offset,
            "timeout": 3,
            "allowed_updates": ["message"],
        }, timeout=6)
        updates = result.get("result") or []
        handled = 0
        for update in updates:
            update_id = int(update.get("update_id", 0))
            self.offset = max(self.offset, update_id + 1)
            message = update.get("message") or {}
            chat = message.get("chat") or {}
            chat_id = str(chat.get("id", "")).strip()
            text = str(message.get("text") or "").strip()
            if not chat_id or not text:
                continue
            if text.startswith("/start") or text.startswith("/id"):
                send_message(
                    token, chat_id,
                    "🤖 CyanDeal đã sẵn sàng nhận link sản phẩm Shopee/Lazada.\n"
                    f"Chat ID của cuộc trò chuyện này: {chat_id}\n"
                    "Nếu đây là anh, hãy thêm Chat ID này vào ô “Chat ID nhận link phân tích” trong CyanDeal trên máy tính, lưu cấu hình rồi gửi lại link. "
                    "Cyan chỉ phân tích link trong các Chat ID được cho phép."
                )
                handled += 1
                continue
            urls = URL_RE.findall(text)
            if not urls:
                if chat_id in self.allowed_chat_ids:
                    send_message(token, chat_id, "Anh gửi link sản phẩm Shopee hoặc Lazada nhé.")
                continue
            if chat_id not in self.allowed_chat_ids:
                send_message(
                    token, chat_id,
                    "🔒 Chat này chưa được cấp quyền phân tích link. "
                    f"Chat ID của anh là {chat_id}; hãy thêm ID này vào phần cấu hình CyanDeal trên máy tính."
                )
                handled += 1
                continue
            # One URL per message; ignore punctuation commonly attached to links.
            url = urls[0].rstrip(".,;!?) ]}")
            try:
                reply = analyze_url(url)
            except Exception as exc:
                reply = "Không phân tích được link: " + str(exc)
            send_message(token, chat_id, reply)
            handled += 1
        if updates:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            self.state_path.write_text(
                json.dumps({"offset": self.offset}, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        return handled

    def run(self, token: str, analyze_url: Callable[[str], str], stop_event, on_error=None):
        try:
            self.check_polling_ready(token)
        except Exception as exc:
            if on_error:
                on_error(str(exc))
            return

        while not stop_event.is_set():
            try:
                self.poll_once(token, analyze_url)
            except Exception as exc:
                message = str(exc)
                if on_error:
                    on_error(message)
                if "xung đột getUpdates" in message or "webhook" in message.lower():
                    return
                stop_event.wait(3)
