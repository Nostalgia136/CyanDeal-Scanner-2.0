
"""Telegram message sender with optional clickable product button."""
from __future__ import annotations

import json
import urllib.parse
import urllib.request
from urllib.error import HTTPError, URLError


TELEGRAM_API = "https://api.telegram.org"


def send_message(
    token: str,
    chat_id: str | int,
    message: str,
    timeout: int = 20,
    url: str = "",
) -> dict:
    """
    Send a Telegram message.

    If a valid product URL is provided, attach an inline keyboard button:
    🛒 MUA NGAY

    Existing calls without URL remain compatible.
    """
    token = str(token).strip()
    chat_id = str(chat_id).strip()
    message = str(message)

    if not token:
        raise ValueError("Telegram Bot Token đang bị trống.")

    if not chat_id:
        raise ValueError("Telegram Chat ID đang bị trống.")

    if not message.strip():
        raise ValueError("Nội dung tin nhắn đang bị trống.")

    payload = {
        "chat_id": chat_id,
        "text": message,
        "disable_web_page_preview": "true",
    }

    url = str(url).strip()

    if url:
        parsed = urllib.parse.urlparse(url)

        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError(f"Link sản phẩm không hợp lệ: {url}")

        payload["reply_markup"] = json.dumps(
            {
                "inline_keyboard": [
                    [
                        {
                            "text": "🛒 MUA NGAY",
                            "url": url,
                        }
                    ]
                ]
            },
            ensure_ascii=False,
        )

    api_url = f"{TELEGRAM_API}/bot{token}/sendMessage"

    data = urllib.parse.urlencode(payload).encode("utf-8")

    request = urllib.request.Request(
        api_url,
        data=data,
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "User-Agent": "CyanDeal-Scanner/2.0",
        },
        method="POST",
    )

    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            result = json.loads(response.read().decode("utf-8"))

    except HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(
            f"Telegram HTTP Error {exc.code}: {detail}"
        ) from exc

    except URLError as exc:
        raise RuntimeError(
            f"Không kết nối được Telegram: {exc.reason}"
        ) from exc

    except TimeoutError as exc:
        raise RuntimeError("Gửi Telegram quá thời gian chờ.") from exc

    if not result.get("ok"):
        raise RuntimeError(
            f"Telegram từ chối gửi tin: {result}"
        )

    return result



def send_photo(
    token: str,
    chat_id: str | int,
    photo_url: str,
    caption: str,
    timeout: int = 20,
    url: str = "",
) -> dict:
    """Send a product image with caption and an optional verified purchase button."""
    token = str(token).strip()
    chat_id = str(chat_id).strip()
    photo_url = str(photo_url).strip()
    if not token or not chat_id:
        raise ValueError("Telegram Bot Token hoặc Chat ID đang bị trống.")
    photo = urllib.parse.urlparse(photo_url)
    if photo.scheme not in ("http", "https") or not photo.netloc:
        raise ValueError("URL ảnh sản phẩm không hợp lệ.")

    payload = {
        "chat_id": chat_id,
        "photo": photo_url,
        "caption": str(caption)[:1024],
    }
    url = str(url).strip()
    if url:
        parsed = urllib.parse.urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError(f"Link sản phẩm không hợp lệ: {url}")
        payload["reply_markup"] = json.dumps({
            "inline_keyboard": [[{"text": "🛒 MUA NGAY", "url": url}]]
        }, ensure_ascii=False)

    request = urllib.request.Request(
        f"{TELEGRAM_API}/bot{token}/sendPhoto",
        data=urllib.parse.urlencode(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "User-Agent": "CyanDeal-Scanner/2.0",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            result = json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Telegram sendPhoto HTTP Error {exc.code}: {detail}") from exc
    except URLError as exc:
        raise RuntimeError(f"Không kết nối được Telegram: {exc.reason}") from exc
    except TimeoutError as exc:
        raise RuntimeError("Gửi ảnh Telegram quá thời gian chờ.") from exc

    if not result.get("ok"):
        raise RuntimeError(f"Telegram từ chối gửi ảnh: {result}")
    return result
