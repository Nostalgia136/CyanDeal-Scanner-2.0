"""Monitor a public Telegram channel preview and relay keyword-matched posts."""
from __future__ import annotations

import json
import re
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from typing import Callable
import unicodedata

from telegram_sender import send_message, send_photo


CHANNEL_USERNAME = "cuongtruewireless"
CHANNEL_URL = f"https://t.me/s/{CHANNEL_USERNAME}"
KEYWORDS = ("lỗi giá", "giá lỗi", "bug giá", "giá sập", "giá ảo")
MAX_PAGE_BYTES = 5 * 1024 * 1024
MAX_BACKFILL_PAGES = 25


@dataclass
class ChannelPost:
    post_id: int
    text: str = ""
    photo_url: str = ""
    links: list[str] = field(default_factory=list)

    @property
    def url(self) -> str:
        return f"https://t.me/{CHANNEL_USERNAME}/{self.post_id}"


class _TelegramPostParser(HTMLParser):
    """Extract Telegram's public widget post wrappers without third-party HTML libs."""

    _VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img",
                  "input", "link", "meta", "param", "source", "track", "wbr"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.posts: list[ChannelPost] = []
        self.current: ChannelPost | None = None
        self.capture_depth = 0
        self.text_parts: list[str] = []

    @staticmethod
    def _classes(attrs: dict[str, str | None]) -> set[str]:
        return set((attrs.get("class") or "").split())

    @staticmethod
    def _photo_from_style(style: str) -> str:
        match = re.search(
            r"background-image\s*:\s*url\(\s*(['\"]?)(.*?)\1\s*\)",
            style,
            flags=re.IGNORECASE,
        )
        return match.group(2).strip() if match else ""

    def _finish_post(self):
        if self.current is None:
            return
        text = "".join(self.text_parts)
        lines = [re.sub(r"[ \t\xa0]+", " ", line).strip()
                 for line in text.replace("\r", "").split("\n")]
        self.current.text = "\n".join(line for line in lines if line).strip()
        self.posts.append(self.current)
        self.current = None
        self.capture_depth = 0
        self.text_parts = []

    def handle_starttag(self, tag: str, attrs_list):
        attrs = dict(attrs_list)
        classes = self._classes(attrs)

        if tag == "div" and "tgme_widget_message" in classes and attrs.get("data-post"):
            self._finish_post()
            raw_id = str(attrs["data-post"]).rsplit("/", 1)[-1]
            try:
                self.current = ChannelPost(post_id=int(raw_id))
            except ValueError:
                self.current = None
            return

        if self.current is None:
            return

        if "tgme_widget_message_photo_wrap" in classes:
            photo = self._photo_from_style(attrs.get("style") or "")
            if photo and not self.current.photo_url:
                self.current.photo_url = urllib.parse.urljoin(CHANNEL_URL, photo)

        if "tgme_widget_message_text" in classes:
            self.capture_depth = 1
            return

        if self.capture_depth:
            if tag == "br":
                self.text_parts.append("\n")
            elif tag not in self._VOID_TAGS:
                self.capture_depth += 1
            if tag == "a" and attrs.get("href"):
                href = urllib.parse.urljoin(CHANNEL_URL, attrs["href"])
                if href.startswith(("https://", "http://")) and href not in self.current.links:
                    self.current.links.append(href)

    def handle_startendtag(self, tag: str, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in self._VOID_TAGS:
            self.handle_endtag(tag)

    def handle_endtag(self, tag: str):
        if self.capture_depth and tag not in self._VOID_TAGS:
            self.capture_depth -= 1

    def handle_data(self, data: str):
        if self.current is not None and self.capture_depth:
            self.text_parts.append(data)

    def close(self):
        super().close()
        self._finish_post()


def parse_channel_posts(html: str) -> list[ChannelPost]:
    parser = _TelegramPostParser()
    parser.feed(html)
    parser.close()
    return parser.posts


def matching_keywords(text: str) -> tuple[str, ...]:
    normalized = unicodedata.normalize("NFC", str(text)).casefold()
    return tuple(keyword for keyword in KEYWORDS if keyword in normalized)


def _split_message(message: str, limit: int = 3900) -> list[str]:
    """Split long text below Telegram's message-size limit."""
    remaining = message.strip()
    chunks: list[str] = []
    while len(remaining) > limit:
        split_at = remaining.rfind("\n", 0, limit)
        if split_at < limit // 2:
            split_at = limit
        chunks.append(remaining[:split_at].strip())
        remaining = remaining[split_at:].strip()
    if remaining:
        chunks.append(remaining)
    return chunks


class TelegramChannelWatcher:
    """Poll one public channel, process only new posts, and persist its cursor."""

    def __init__(
        self,
        state_path: str | Path,
        fetch_timeout: int = 20,
        max_backfill_pages: int = MAX_BACKFILL_PAGES,
    ):
        self.state_path = Path(state_path)
        self.fetch_timeout = fetch_timeout
        self.max_backfill_pages = max(1, int(max_backfill_pages))

    def _load_state(self) -> dict:
        if not self.state_path.exists():
            return {}
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise RuntimeError(f"Không đọc được trạng thái theo dõi kênh: {exc}") from exc
        if not isinstance(data, dict):
            raise RuntimeError("File trạng thái theo dõi kênh không đúng định dạng.")
        return data

    def _save_cursor(self, post_id: int):
        state = self._load_state()
        channels = state.setdefault("channels", {})
        channels[CHANNEL_USERNAME] = {"last_seen_id": int(post_id)}
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.state_path.with_suffix(self.state_path.suffix + ".tmp")
        temp.write_text(
            json.dumps(state, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        temp.replace(self.state_path)

    def _fetch_page(self, url: str) -> list[ChannelPost]:
        request = urllib.request.Request(
            url,
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 Chrome/120.0 Safari/537.36"
                ),
                "Accept": "text/html,application/xhtml+xml",
            },
            method="GET",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.fetch_timeout) as response:
                raw = response.read(MAX_PAGE_BYTES + 1)
        except Exception as exc:
            raise RuntimeError(f"Không tải được trang công khai Telegram: {exc}") from exc
        if len(raw) > MAX_PAGE_BYTES:
            raise RuntimeError("Trang Telegram vượt giới hạn dung lượng an toàn.")
        charset = "utf-8"
        content_type = ""
        try:
            content_type = response.headers.get("Content-Type", "")
        except Exception:
            pass
        match = re.search(r"charset=([\w-]+)", content_type, flags=re.IGNORECASE)
        if match:
            charset = match.group(1)
        try:
            html = raw.decode(charset, errors="replace")
        except LookupError:
            html = raw.decode("utf-8", errors="replace")
        posts = parse_channel_posts(html)
        if not posts:
            raise RuntimeError(
                "Telegram không trả về bài đăng theo cấu trúc công khai dự kiến."
            )
        return posts

    def _collect_new_posts(self, last_seen_id: int) -> list[ChannelPost]:
        collected: dict[int, ChannelPost] = {}
        page_url = CHANNEL_URL
        reached_cursor = False
        previous_oldest = None

        for _ in range(self.max_backfill_pages):
            page_posts = self._fetch_page(page_url)
            for post in page_posts:
                collected[post.post_id] = post

            ids = [post.post_id for post in page_posts]
            oldest = min(ids)
            if oldest <= last_seen_id:
                reached_cursor = True
                break
            if oldest == previous_oldest:
                break
            previous_oldest = oldest
            page_url = f"{CHANNEL_URL}?before={oldest}"

        if not reached_cursor:
            raise RuntimeError(
                "Có quá nhiều bài mới để đọc hết trong giới hạn an toàn; "
                "chưa cập nhật mốc để tránh bỏ sót bài."
            )
        return [collected[key] for key in sorted(collected) if key > last_seen_id]

    @staticmethod
    def _relay_post(post: ChannelPost, token: str, chat_id: str | int):
        matched = matching_keywords(post.text)
        if not matched:
            return False

        message = (
            "🚨 TIN CÓ TỪ KHÓA LỖI GIÁ\n"
            f"Từ khóa: {', '.join(matched)}\n\n"
            f"{post.text}\n\n"
            f"🔗 Bài gốc: {post.url}"
        )

        if post.photo_url and len(message) <= 1024:
            try:
                send_photo(token, chat_id, post.photo_url, message)
                return True
            except Exception:
                # Fall back to a text relay if Telegram cannot fetch the public image.
                pass

        for chunk in _split_message(message):
            send_message(token, chat_id, chunk)
        return True

    def poll(self, token: str, chat_id: str | int) -> dict:
        token = str(token).strip()
        chat_id = str(chat_id).strip()
        if not token or not chat_id:
            raise ValueError("Cần cấu hình Telegram Bot Token và Chat ID.")

        state = self._load_state()
        channel_state = state.get("channels", {}).get(CHANNEL_USERNAME, {})
        last_seen_id = channel_state.get("last_seen_id")

        latest_posts = self._fetch_page(CHANNEL_URL)
        latest_id = max(post.post_id for post in latest_posts)

        if last_seen_id is None:
            # First run establishes a baseline; old posts are never bulk-forwarded.
            self._save_cursor(latest_id)
            return {
                "baseline": True,
                "new_posts": 0,
                "matched": 0,
                "sent": 0,
                "last_seen_id": latest_id,
            }

        try:
            last_seen_id = int(last_seen_id)
        except (TypeError, ValueError) as exc:
            raise RuntimeError("Mốc bài đăng đã lưu không hợp lệ.") from exc

        if latest_id <= last_seen_id:
            return {
                "baseline": False,
                "new_posts": 0,
                "matched": 0,
                "sent": 0,
                "last_seen_id": last_seen_id,
            }

        # Reuse the already-fetched latest page for the common case.
        collected = {post.post_id: post for post in latest_posts}
        oldest_latest = min(collected)
        if oldest_latest > last_seen_id:
            page_url = f"{CHANNEL_URL}?before={oldest_latest}"
            reached_cursor = False
            previous_oldest = None
            for _ in range(self.max_backfill_pages):
                older_posts = self._fetch_page(page_url)
                for post in older_posts:
                    collected[post.post_id] = post
                oldest = min(post.post_id for post in older_posts)
                if oldest <= last_seen_id:
                    reached_cursor = True
                    break
                if oldest == previous_oldest:
                    break
                previous_oldest = oldest
                page_url = f"{CHANNEL_URL}?before={oldest}"
            if not reached_cursor:
                raise RuntimeError(
                    "Kênh đăng quá nhiều bài giữa hai lượt quét; "
                    "chưa xử lý để tránh bỏ sót bài."
                )

        new_posts = [
            collected[key] for key in sorted(collected)
            if key > last_seen_id
        ]
        matched = 0
        sent = 0
        cursor = last_seen_id

        for post in new_posts:
            keywords = matching_keywords(post.text)
            if keywords:
                matched += 1
                self._relay_post(post, token, chat_id)
                sent += 1
            # Advance only after a matching post has been delivered successfully.
            self._save_cursor(post.post_id)
            cursor = post.post_id

        return {
            "baseline": False,
            "new_posts": len(new_posts),
            "matched": matched,
            "sent": sent,
            "last_seen_id": cursor,
        }
