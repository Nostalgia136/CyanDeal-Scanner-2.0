
"""Telegram message sender with optional clickable product button."""
from __future__ import annotations

import json
import mimetypes
import uuid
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
    keyboard: list[list[dict]] | None = None,
    parse_mode: str | None = None,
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
    if parse_mode:
        payload["parse_mode"] = str(parse_mode)

    url = str(url).strip()
    if keyboard:
        payload["reply_markup"] = json.dumps({"inline_keyboard": keyboard}, ensure_ascii=False)
    elif url:
        parsed = urllib.parse.urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError(f"Link sản phẩm không hợp lệ: {url}")
        payload["reply_markup"] = json.dumps(
            {"inline_keyboard": [[{"text": "🛒 MUA NGAY", "url": url}]]},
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



def _telegram_api_result(request, timeout: int) -> dict:
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            result = json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Telegram HTTP Error {exc.code}: {detail}") from exc
    except URLError as exc:
        raise RuntimeError(f"Không kết nối được Telegram: {exc.reason}") from exc
    except TimeoutError as exc:
        raise RuntimeError("Gửi ảnh Telegram quá thời gian chờ.") from exc
    if not result.get("ok"):
        raise RuntimeError(f"Telegram từ chối gửi ảnh: {result}")
    return result


def _send_photo_bytes(
    token: str,
    chat_id: str,
    image_data: bytes,
    content_type: str,
    caption: str,
    timeout: int,
    url: str,
    keyboard: list[list[dict]] | None = None,
    parse_mode: str | None = None,
) -> dict:
    boundary = "----CyanDealScanner" + uuid.uuid4().hex
    fields = {
        "chat_id": chat_id,
        "caption": str(caption)[:1024],
    }
    if parse_mode:
        fields["parse_mode"] = str(parse_mode)
    url = str(url).strip()
    if keyboard:
        fields["reply_markup"] = json.dumps({"inline_keyboard": keyboard}, ensure_ascii=False)
    elif url:
        parsed = urllib.parse.urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError(f"Link sản phẩm không hợp lệ: {url}")
        fields["reply_markup"] = json.dumps({
            "inline_keyboard": [[{"text": "🛒 MUA NGAY", "url": url}]]
        }, ensure_ascii=False)

    mime = content_type.split(";", 1)[0].strip().lower()
    if not mime.startswith("image/"):
        mime = "image/jpeg"
    extension = mimetypes.guess_extension(mime) or ".jpg"
    body = bytearray()
    for name, value in fields.items():
        body.extend(f"--{boundary}\r\n".encode("ascii"))
        body.extend(
            f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode("utf-8")
        )
        body.extend(str(value).encode("utf-8"))
        body.extend(b"\r\n")
    body.extend(f"--{boundary}\r\n".encode("ascii"))
    body.extend(
        f'Content-Disposition: form-data; name="photo"; filename="photo{extension}"\r\n'.encode("ascii")
    )
    body.extend(f"Content-Type: {mime}\r\n\r\n".encode("ascii"))
    body.extend(image_data)
    body.extend(b"\r\n")
    body.extend(f"--{boundary}--\r\n".encode("ascii"))

    request = urllib.request.Request(
        f"{TELEGRAM_API}/bot{token}/sendPhoto",
        data=bytes(body),
        headers={
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            "User-Agent": "CyanDeal-Scanner/2.0",
        },
        method="POST",
    )
    return _telegram_api_result(request, timeout)


def send_photo(
    token: str,
    chat_id: str | int,
    photo_url: str,
    caption: str,
    timeout: int = 20,
    url: str = "",
    keyboard: list[list[dict]] | None = None,
    parse_mode: str | None = None,
) -> dict:
    """Send a photo by URL, then upload its bytes if Telegram cannot fetch that URL."""
    token = str(token).strip()
    chat_id = str(chat_id).strip()
    photo_url = str(photo_url).strip()
    if not token or not chat_id:
        raise ValueError("Telegram Bot Token hoặc Chat ID đang bị trống.")
    photo = urllib.parse.urlparse(photo_url)
    if photo.scheme not in ("http", "https") or not photo.netloc:
        raise ValueError("URL ảnh sản phẩm không hợp lệ.")

    url = str(url).strip()
    if url:
        parsed = urllib.parse.urlparse(url)
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError(f"Link sản phẩm không hợp lệ: {url}")

    # First ask Telegram to fetch the public image URL (fast path).
    payload = {
        "chat_id": chat_id,
        "photo": photo_url,
        "caption": str(caption)[:1024],
    }
    if parse_mode:
        payload["parse_mode"] = str(parse_mode)
    if keyboard:
        payload["reply_markup"] = json.dumps({"inline_keyboard": keyboard}, ensure_ascii=False)
    elif url:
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
        return _telegram_api_result(request, timeout)
    except Exception as url_error:
        first_error = str(url_error)

    # Some marketplace/CDN image URLs block Telegram's fetcher. Download the
    # image from the user's machine and upload it as multipart instead.
    try:
        image_request = urllib.request.Request(
            photo_url,
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0 Safari/537.36",
                "Accept": "image/avif,image/webp,image/apng,image/svg+xml,image/*,*/*;q=0.8",
            },
            method="GET",
        )
        with urllib.request.urlopen(image_request, timeout=timeout) as response:
            content_type = response.headers.get("Content-Type", "image/jpeg")
            image_data = response.read(10 * 1024 * 1024 + 1)
        if len(image_data) > 10 * 1024 * 1024:
            raise RuntimeError("Ảnh vượt giới hạn 10 MB của Telegram.")
        if not image_data:
            raise RuntimeError("URL ảnh trả về dữ liệu rỗng.")
        if not content_type.lower().startswith("image/"):
            signatures = (
                image_data.startswith(b"\xff\xd8\xff"),
                image_data.startswith(b"\x89PNG\r\n\x1a\n"),
                image_data.startswith((b"GIF87a", b"GIF89a")),
                image_data.startswith(b"RIFF") and image_data[8:12] == b"WEBP",
            )
            if not any(signatures):
                raise RuntimeError(f"URL không trả về dữ liệu ảnh ({content_type}).")
            content_type = "image/jpeg" if signatures[0] else (
                "image/png" if signatures[1] else (
                    "image/gif" if signatures[2] else "image/webp"
                )
            )
        return _send_photo_bytes(
            token, chat_id, image_data, content_type, caption, timeout, url, keyboard, parse_mode
        )
    except Exception as upload_error:
        raise RuntimeError(
            "Telegram không tải được ảnh qua URL và CyanDeal cũng không thể "
            f"tải ảnh lên trực tiếp. Lỗi URL: {first_error}. Lỗi tải lên: {upload_error}"
        ) from upload_error



def send_rich_alert(
    token: str,
    chat_id: str | int,
    summary: str,
    details: str,
    photo_url: str = "",
    keyboard: list[list[dict]] | None = None,
    timeout: int = 30,
) -> dict:
    """Send a Rich Message with an inline expandable details block."""
    import html

    token = str(token).strip()
    chat_id = str(chat_id).strip()
    if not token or not chat_id:
        raise ValueError("Telegram Bot Token hoặc Chat ID đang bị trống.")

    summary_html = html.escape(str(summary)).replace("\n", "<br>")
    details_html = html.escape(str(details)).replace("\n", "<br>")
    html_content = (
        (f'<img src="tg://photo?id=deal_photo"/>' if photo_url else "")
        + f"<p>{summary_html}</p>"
        + "<details><summary>📖 Xem thêm</summary>"
        + f"<p>{details_html}</p>"
        + "</details>"
    )
    rich_message = {"html": html_content}
    if photo_url:
        parsed = urllib.parse.urlparse(str(photo_url).strip())
        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            raise ValueError("URL ảnh sản phẩm không hợp lệ.")
        rich_message["media"] = [{
            "id": "deal_photo",
            "media": {"type": "photo", "media": str(photo_url).strip()},
        }]

    payload = {
        "chat_id": chat_id,
        "rich_message": json.dumps(rich_message, ensure_ascii=False),
    }
    if keyboard:
        payload["reply_markup"] = json.dumps(
            {"inline_keyboard": keyboard}, ensure_ascii=False
        )
    request = urllib.request.Request(
        f"{TELEGRAM_API}/bot{token}/sendRichMessage",
        data=urllib.parse.urlencode(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "User-Agent": "CyanDeal-Scanner/2.0",
        },
        method="POST",
    )
    return _telegram_api_result(request, timeout)
