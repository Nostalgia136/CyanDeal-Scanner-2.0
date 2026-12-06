"""Minimal Telegram Bot API sender using the Python standard library."""
from __future__ import annotations
import json, urllib.parse, urllib.request

def send_message(token: str, chat_id: str | int, message: str, timeout: int = 20) -> None:
    if not token or not chat_id:
        raise ValueError("Thiếu bot_token hoặc chat_id trong config.json")
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    body = urllib.parse.urlencode({"chat_id": str(chat_id), "text": message, "disable_web_page_preview": "true"}).encode()
    req = urllib.request.Request(url, data=body, headers={"Content-Type":"application/x-www-form-urlencoded"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except Exception as exc:
        raise RuntimeError(f"Không gửi được Telegram: {exc}") from exc
    if not payload.get("ok"):
        raise RuntimeError(f"Telegram API báo lỗi: {payload.get('description', 'unknown error')}")
