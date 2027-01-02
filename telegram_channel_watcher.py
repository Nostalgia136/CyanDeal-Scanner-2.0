"""Monitor a public Telegram channel preview and relay keyword-matched posts."""
from __future__ import annotations

import hashlib
import html
import json
import re
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
import unicodedata

from telegram_sender import send_message, send_photo, send_rich_alert


CHANNEL_USERNAME = "cuongtruewireless"
CHANNEL_URL = f"https://t.me/s/{CHANNEL_USERNAME}"
KEYWORDS = ("lỗi giá", "giá lỗi", "bug giá", "giá sập", "giá ảo")


@dataclass(frozen=True)
class ChannelSource:
    username: str
    label: str
    error_only: bool = False

    @property
    def url(self) -> str:
        return f"https://t.me/s/{self.username}"


CHANNEL_SOURCES = (
    ChannelSource("cuongtruewireless", "Cuồng True Wireless"),
    ChannelSource("ankervn", "Cộng Đồng Sử Dụng Phụ Kiện Anker"),
    ChannelSource("congdongchoisacvn", "Cộng Đồng Chơi Sạc VN"),
    ChannelSource("gocsandeal", "Góc Săn Deal"),
    ChannelSource("stevendealcongnghe", "Thông báo Deal công nghệ"),
    ChannelSource("hoisansalepc", "Hội săn sale PC"),
    ChannelSource("sansalelinhkienpc1", "Săn Sale Linh Kiện PC"),
)
MAX_PAGE_BYTES = 5 * 1024 * 1024
MAX_BACKFILL_PAGES = 25
_PREVIEW_REQUEST_LOCK = threading.Lock()
_PREVIEW_NEXT_REQUEST_AT = 0.0
_PREVIEW_MIN_INTERVAL_SECONDS = 1.1
PRODUCT_HOSTS = (
    "lazada.vn", "shopee.vn", "tiki.vn", "sendo.vn",
    "tiktok.com", "dienmayxanh.com", "thegioididong.com",
)
PRODUCT_CATEGORIES = (
    ("Tai nghe", ("tai nghe", "earbuds", "earphone", "headphone", "airpods", "bluetooth tws")),
    ("Điện thoại", ("điện thoại", "smartphone", "iphone", "samsung galaxy", "redmi", "oppo", "vivo", "note 15 pro")),
    ("Laptop & máy tính", ("laptop", "macbook", "máy tính", "notebook", "mini pc")),
    ("Máy tính bảng", ("máy tính bảng", "tablet", "ipad")),
    ("Đồng hồ", ("đồng hồ", "smartwatch", "watch ultra", "vòng đeo tay")),
    ("Loa & âm thanh", ("loa bluetooth", "loa", "soundbar", "dac", "amply", "micro", "speaker")),
    ("Linh kiện PC", ("rtx", "geforce", "gpu", "cpu", "ryzen", "intel core", "i5 14400", "7800x3d", "mainboard", "bo mạch chủ", "ram", "ssd", "vga", "card màn hình", "nguồn pc", "tản nhiệt", "case máy tính")),
    ("Sạc & phụ kiện", ("sạc", "cáp", "củ sạc", "adapter", "ốp lưng", "bao da", "pin dự phòng", "power bank", "usb tester", "anker", "ugreen", "cuktech", "baseus", "pisen", "movespeed")),
    ("Gaming", ("gaming", "tay cầm", "controller", "bàn phím cơ", "bàn phím", "chuột gaming", "console", "aula", "mechanical keyboard", "pad chuột")),
    ("Gia dụng điện tử", ("máy hút bụi", "nồi chiên", "nồi cơm", "máy lọc", "gia dụng", "robot hút bụi", "máy sấy tóc", "quạt mini")),
)


@dataclass
class ChannelPost:
    post_id: int
    text: str = ""
    photo_url: str = ""
    links: list[str] = field(default_factory=list)
    channel_username: str = CHANNEL_USERNAME
    channel_label: str = ""
    comment_count: int | None = None

    @property
    def url(self) -> str:
        return f"https://t.me/{self.channel_username}/{self.post_id}"


class _TelegramPostParser(HTMLParser):
    """Extract Telegram's public widget post wrappers without third-party HTML libs."""

    _VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img",
                  "input", "link", "meta", "param", "source", "track", "wbr"}

    def __init__(self, channel_username: str = CHANNEL_USERNAME):
        super().__init__(convert_charrefs=True)
        self.channel_username = channel_username
        self.channel_url = f"https://t.me/s/{channel_username}"
        self.posts: list[ChannelPost] = []
        self.current: ChannelPost | None = None
        self.capture_depth = 0
        self.media_depth = 0
        self.text_parts: list[str] = []
        self.comment_depth = 0
        self.comment_parts: list[str] = []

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
        comment_text = " ".join(self.comment_parts)
        count_match = re.search(r"(\d[\d,.]*)", comment_text)
        if count_match:
            try:
                self.current.comment_count = int(
                    count_match.group(1).replace(",", "").replace(".", "")
                )
            except ValueError:
                self.current.comment_count = None
        self.posts.append(self.current)
        self.current = None
        self.capture_depth = 0
        self.media_depth = 0
        self.text_parts = []
        self.comment_depth = 0
        self.comment_parts = []

    @staticmethod
    def _first_srcset(value: str) -> str:
        value = str(value or "").strip()
        if not value:
            return ""
        return value.split(",", 1)[0].strip().split(" ", 1)[0]

    def _append_http_link(self, value: str):
        value = str(value or "").strip()
        if not value:
            return
        href = urllib.parse.urljoin(self.channel_url, value)
        parsed = urllib.parse.urlparse(href)
        if parsed.scheme in ("https", "http") and parsed.netloc and href not in self.current.links:
            self.current.links.append(href)

    def _append_photo_candidate(self, value: str):
        if self.current.photo_url or not value:
            return
        candidate = urllib.parse.urljoin(self.channel_url, str(value).strip())
        parsed = urllib.parse.urlparse(candidate)
        if parsed.scheme in ("https", "http") and parsed.netloc:
            self.current.photo_url = candidate

    def handle_starttag(self, tag: str, attrs_list):
        attrs = dict(attrs_list)
        classes = self._classes(attrs)

        if tag == "div" and "tgme_widget_message" in classes and attrs.get("data-post"):
            self._finish_post()
            raw_post = str(attrs["data-post"])
            post_parts = raw_post.split("/", 1)
            if len(post_parts) != 2 or post_parts[0].casefold() != self.channel_username.casefold():
                return
            raw_id = post_parts[-1]
            try:
                self.current = ChannelPost(
                    post_id=int(raw_id),
                    channel_username=self.channel_username,
                    channel_label=next(
                        (source.label for source in CHANNEL_SOURCES
                         if source.username == self.channel_username),
                        self.channel_username,
                    ),
                )
            except ValueError:
                self.current = None
            return

        if self.current is None:
            return

        # Telegram public previews expose linked-discussion counts in a dedicated
        # comments element on channels where comments are enabled.
        if "tgme_widget_message_comments" in classes or "tgme_widget_message_comments_count" in classes:
            self.comment_depth = 1
            return
        if self.comment_depth and tag not in self._VOID_TAGS:
            self.comment_depth += 1

        # Only accept images inside Telegram's actual post-media elements.
        # The post header also contains an avatar; scanning every src/style in the
        # widget can mistakenly relay that channel avatar as the deal image.
        media_classes = {
            "tgme_widget_message_photo_wrap",
            "tgme_widget_message_photo",
            "tgme_widget_message_video_thumb",
            "tgme_widget_message_document_thumb",
        }
        starts_media = bool(classes & media_classes)
        if starts_media and self.media_depth == 0:
            if tag not in self._VOID_TAGS:
                self.media_depth = 1
        elif self.media_depth and tag not in self._VOID_TAGS:
            self.media_depth += 1

        if self.media_depth or starts_media:
            self._append_photo_candidate(self._photo_from_style(attrs.get("style") or ""))
            for key in ("data-src", "data-original", "data-photo", "data-image", "src"):
                self._append_photo_candidate(attrs.get(key) or "")
            for key in ("data-srcset", "srcset"):
                self._append_photo_candidate(self._first_srcset(attrs.get(key) or ""))

        # Product links may be attached to media/button wrappers outside text.
        if tag == "a":
            self._append_http_link(attrs.get("href") or "")
        self._append_http_link(attrs.get("data-url") or "")
        self._append_http_link(attrs.get("data-href") or "")

        if "tgme_widget_message_text" in classes:
            self.capture_depth = 1
            return

        if self.capture_depth:
            if tag == "br":
                self.text_parts.append("\n")
            elif tag not in self._VOID_TAGS:
                self.capture_depth += 1

    def handle_startendtag(self, tag: str, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in self._VOID_TAGS:
            self.handle_endtag(tag)

    def handle_endtag(self, tag: str):
        if tag not in self._VOID_TAGS:
            if self.capture_depth:
                self.capture_depth -= 1
            if self.media_depth:
                self.media_depth -= 1
            if self.comment_depth:
                self.comment_depth -= 1

    def handle_data(self, data: str):
        if self.current is not None and self.capture_depth:
            self.text_parts.append(data)
        if self.current is not None and self.comment_depth:
            self.comment_parts.append(data)

    def close(self):
        super().close()
        self._finish_post()


def parse_channel_posts(
    html: str, channel_username: str = CHANNEL_USERNAME
) -> list[ChannelPost]:
    parser = _TelegramPostParser(channel_username)
    parser.feed(html)
    parser.close()
    return parser.posts


def matching_keywords(text: str) -> tuple[str, ...]:
    """Match explicit error-price phrases while excluding only the negated occurrence."""
    normalized = _plain_text(text)
    matched = []
    for keyword in KEYWORDS:
        needle = _plain_text(keyword)
        for occurrence in re.finditer(re.escape(needle), normalized):
            prefix = normalized[max(0, occurrence.start() - 42):occurrence.start()]
            if re.search(
                r"(?:\bkhong phai\b|\bco phai\b|\bphai khong\b|"
                r"\btranh\b|\bdung nham\b|\bnham lan\b)\s*$",
                prefix,
            ):
                continue
            matched.append(keyword)
            break
    return tuple(matched)


DEAL_CUE_PATTERN = re.compile(
    r"(?<![a-z0-9])(?:flash sale|hot deal|deal ngon|deal|sale|gia tot|gia chi|"
    r"gia|day|re|hup|keo|giam soc|giam|check|ma giam|ma|voucher|xu|"
    r"uu dai|freeship|dong gia|chot don)(?![a-z0-9])"
)


PERCENT_PATTERN = re.compile(r"(?<![\w.])(\d{1,3}(?:[.,]\d+)?)\s*(?:%|phan\s+tram\b|pct\b)")
DISCOUNT_CUE_PATTERN = re.compile(r"\b(?:giam|toi\s+da|den|tiet\s+kiem|tiet\s+duoc|save|up\s+to|max(?:imum)?)\b")
DISCOUNT_VALUE_PATTERN = re.compile(
    r"(?<![\w.])(\d{1,3}(?:[.,]\d{3})+|\d+(?:[.,]\d+)?)\s*"
    r"(k|nghin|ngan|tr|trieu|million|d|đ|dong)\b"
)
USAGE_PERCENT_PREFIX = re.compile(
    r"(?:\b(?:ma|voucher|coupon|luot)\b.{0,28}\b"
    r"(?:da dung|da su dung|su dung|da ap dung|ap dung|da doi|da nhan)\b"
    r"|\b(?:da dung|da su dung|su dung|da ap dung|ap dung)\b)\s*$"
)
NON_DISCOUNT_PERCENT_PREFIX = re.compile(
    r"(?:\b(?:pin|battery|dung luong|hoan thanh|da hoan thanh|"
    r"tien do|do chai|danh gia|rating|ty le|phan tram su dung|"
    r"muc su dung|con lai)\b.{0,24})$"
)
HYPE_ERROR_PHRASES = (
    "keo quy", "keo huy diet", "keo diet", "keo dien", "keo khung",
    "keo khong tuong", "gia khong tuong", "re sap san", "gia sap san",
    "day lich su", "gia cham day", "cham day", "gia day", "day nhat",
    "pha day", "vo day gia",
)


def hype_error_signals(text: str) -> tuple[str, ...]:
    """Return high-intensity Vietnamese deal phrases that warrant error-price review."""
    normalized = _plain_text(text)
    return tuple(phrase for phrase in HYPE_ERROR_PHRASES if phrase in normalized)


def voucher_discount_percent(text: str) -> float | None:
    """Return the highest discount percentage, excluding code-redemption usage percentages."""
    normalized = _plain_text(text)
    values = []
    for match in PERCENT_PATTERN.finditer(normalized):
        left = normalized[max(0, match.start() - 42):match.start()]
        if USAGE_PERCENT_PREFIX.search(left) or NON_DISCOUNT_PERCENT_PREFIX.search(left):
            continue
        try:
            value = float(match.group(1).replace(",", "."))
        except ValueError:
            continue
        if 0 < value <= 100:
            values.append(value)
    return max(values) if values else None


def discount_amount_vnd(text: str) -> int | None:
    """Return the highest explicitly stated discount amount, not an ordinary product price."""
    normalized = _plain_text(text)
    values = []
    for cue in DISCOUNT_CUE_PATTERN.finditer(normalized):
        nearby = normalized[cue.end():cue.end() + 40]
        match = DISCOUNT_VALUE_PATTERN.search(nearby)
        if not match:
            continue
        raw = match.group(1).replace(",", ".")
        unit = match.group(2)
        try:
            if "." in raw and len(raw.rsplit(".", 1)[-1]) == 3:
                amount = float(raw.replace(".", ""))
            else:
                amount = float(raw)
        except ValueError:
            continue
        if unit in {"k", "nghin", "ngan"}:
            amount *= 1_000
        elif unit in {"tr", "trieu", "million"}:
            amount *= 1_000_000
        values.append(int(amount))
    return max(values) if values else None


def voucher_alert_kind(text: str) -> str | None:
    """Classify each voucher offer independently; never combine figures from different lines."""
    # A channel post may list several unrelated vouchers. Pairing the highest
    # percentage in the whole post with the highest cap from another voucher
    # creates false error-price alerts (e.g. 50% + a separate 200K cap).
    # Telegram's formatted voucher lists put each offer on its own line.
    # Keep each line independent while allowing comma-separated details of
    # the same offer (e.g. "Giảm 35%, tiết kiệm 200K").
    segments = []
    for raw_line in str(text or "").splitlines():
        # Normalize Vietnamese accents before matching offer labels such as
        # "mã MXH"; otherwise the split misses accented "mã" and combines
        # the percentage of one voucher with the cap of another.
        line = _plain_text(raw_line)
        parts = re.split(
            r",\s*(?=(?:back\s+ma|ma(?:\s+giam)?|voucher|coupon|"
            r"cao\s+xu|x\d+\s+ma)\b)",
            line,
            flags=re.IGNORECASE,
        )
        segments.extend(part for part in parts if part.strip())
    if not segments:
        segments = [str(text or "")]

    found_deal = False
    for segment in segments:
        percent = voucher_discount_percent(segment)
        savings = discount_amount_vnd(segment) or 0

        # Apply the thresholds only to values belonging to this one offer.
        if (
            (percent is not None and percent >= 70)
            or savings >= 500_000
            or (percent is not None and percent >= 35 and savings >= 200_000)
        ):
            return "error"
        if percent is not None and percent >= 35:
            found_deal = True
    return "deal" if found_deal else None


def error_price_signal(text: str) -> tuple[str, tuple[str, ...]]:
    """Preserve Build #468's explicit and high-intensity signals, then apply new deal thresholds."""
    explicit = matching_keywords(text)
    if explicit:
        return "error", explicit
    hype = hype_error_signals(text)
    if hype:
        return "error", hype
    voucher_kind = voucher_alert_kind(text)
    if voucher_kind:
        return voucher_kind, ()
    return "none", ()


ERROR_PRICE_ALERT_OFFSETS_SECONDS = (0, 12, 24, 36, 48)
ERROR_PRICE_ALERT_TEXT = (
    "<b>LỖI GIÁ, LỖI GIÁ, LỖI GIÁ, LỖI GIÁ, LỖI GIÁ</b>\n"
    "💥💥💥💥💥\n"
    "💥💥💥💥💥\n"
    "💥💥💥💥💥"
)


def _contains_voucher_marker(text: str) -> bool:
    normalized = _plain_text(text)
    return bool(re.search(
        r"\b(?:voucher|coupon|freeship|free\s*ship|ma\s*(?:giam|sale|freeship|ship)|code\s*giam|ma\s*uu\s*dai)\b",
        normalized,
    ))


def deal_marker(text: str, kind: str, links: list[str] | None = None, has_product_image: bool = False) -> str:
    """Choose final-line icon(s): voucher-only 🎁, ordinary deal 🍀, error deal 💥."""
    has_product = has_product_image or classify_product(text) != "Khác" or any(
        _is_product_url(link) for link in (links or [])
    )
    has_voucher = _contains_voucher_marker(text)
    if not has_product and has_voucher:
        return "🎁"
    # Text-only deal posts may not name a recognizable product. Keep a visible
    # deal/error marker rather than silently dropping the marker altogether.
    return ("💥" if kind == "error" else "🍀") + ("🎁" if has_voucher else "")


def voucher_filter_self_test() -> list[dict]:
    """Run deterministic local checks for the agreed Telegram voucher thresholds."""
    cases = (
        ("35% không cần từ voucher", "Tai nghe Bluetooth giảm 35%", "deal"),
        ("49% vẫn là deal", "Sạc Anker giảm 49%", "deal"),
        ("50% chưa đủ điều kiện 💥", "Tai nghe Bluetooth giảm 50%", "deal"),
        ("Mã đã dùng 90%", "Mã đã dùng 90%", "none"),
        ("Voucher đã sử dụng 95%", "Voucher đã sử dụng 95%", "none"),
        ("Giảm 50%, mã đã dùng 90%", "Giảm 50%, mã đã dùng 90%", "deal"),
        ("Giảm 70%", "Tai nghe giảm 70%", "error"),
        ("Tiết kiệm 500K", "Sạc Anker tiết kiệm 500.000đ", "error"),
        ("Giảm 35% + tiết kiệm 200K", "Tai nghe giảm 35%, tiết kiệm 200.000đ", "error"),
        ("Giảm 35% + tiết kiệm 199K", "Tai nghe giảm 35%, tiết kiệm 199.000đ", "deal"),
        ("Giảm 50% + tiết kiệm 199K", "Tai nghe giảm 50%, tiết kiệm 199.000đ", "deal"),
        ("Đã sử dụng 80% voucher", "Đã sử dụng 80% voucher", "none"),
        ("Đã dùng 90%, giảm 30%", "Đã dùng 90%, giảm 30%", "none"),
        ("Kèo quỷ", "Kèo quỷ tai nghe Anker", "error"),
        ("Đáy lịch sử", "Giá đáy lịch sử của SSD", "error"),
        ("Hỏi về lỗi giá", "Có phải lỗi giá không?", "none"),
        ("Giảm tối đa 500K", "Sạc Anker giảm tối đa 500.000đ", "error"),
        ("Giá sản phẩm 500K", "Tai nghe giá sản phẩm 500K", "none"),
    )
    results = []
    for label, sample, expected in cases:
        actual = error_price_signal(sample)[0]
        amount = discount_amount_vnd(sample)
        results.append({
            "label": label,
            "sample": sample,
            "expected": expected,
            "actual": actual,
            "discount_amount_vnd": amount,
            "passed": actual == expected and (
                label != "Giá sản phẩm 500K không phải mức giảm tiền"
                or amount is None
            ),
        })
    return results


def _plain_text(text: str) -> str:
    decomposed = unicodedata.normalize("NFD", str(text).casefold())
    without_marks = "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")
    return without_marks.replace("đ", "d")


def classify_product(text: str) -> str:
    """Classify using transparent product keywords; never infer a price verdict."""
    normalized = _plain_text(text)
    for category, terms in PRODUCT_CATEGORIES:
        for term in terms:
            needle = _plain_text(term)
            if re.search(rf"(?<![a-z0-9]){re.escape(needle)}(?![a-z0-9])", normalized):
                return category
    return "Khác"


def is_relevant_deal(text: str, links: list[str] | None = None) -> bool:
    """Accept technology deals without requiring a stated discount, price, or deal keyword.

    The seven monitored sources are curated deal channels. Product/category or
    marketplace-link relevance is the only content gate for the main deal chat;
    cross-channel duplicate suppression controls repeated forwards.
    """
    has_supported_product_link = any(_is_product_url(link) for link in (links or []))
    has_known_category = classify_product(text) != "Khác"
    return has_known_category or has_supported_product_link

def _is_product_url(url: str) -> bool:
    try:
        parsed = urllib.parse.urlparse(url)
        host = (parsed.hostname or "").lower()
        return parsed.scheme in ("http", "https") and any(
            host == domain or host.endswith("." + domain)
            for domain in PRODUCT_HOSTS
        )
    except ValueError:
        return False


class _OpenGraphImageParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.image = ""

    def handle_starttag(self, tag, attrs_list):
        if tag.lower() != "meta" or self.image:
            return
        attrs = {str(k).lower(): v for k, v in attrs_list}
        key = (attrs.get("property") or attrs.get("name") or "").lower()
        if key in ("og:image", "twitter:image", "twitter:image:src"):
            value = (attrs.get("content") or "").strip()
            if value:
                self.image = value


def parse_preview_image(html: str, page_url: str) -> str:
    parser = _OpenGraphImageParser()
    parser.feed(html)
    parser.close()
    image_url = urllib.parse.urljoin(page_url, parser.image) if parser.image else ""
    parsed = urllib.parse.urlparse(image_url)
    if parsed.scheme not in ("http", "https") or not parsed.netloc:
        return ""
    return image_url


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
    """Poll only public Telegram sources explicitly enabled by the user."""

    def __init__(
        self,
        state_path: str | Path,
        fetch_timeout: int = 20,
        max_backfill_pages: int = MAX_BACKFILL_PAGES,
        channels: tuple[ChannelSource, ...] = (),
    ):
        self.state_path = Path(state_path)
        self.fetch_timeout = fetch_timeout
        self.max_backfill_pages = max(1, int(max_backfill_pages))
        self.channels = tuple(channels)
        self._poll_lock = threading.Lock()
        self._channels_lock = threading.RLock()
        # Cross-channel duplicate detection and state persistence must be one
        # atomic operation while channel fetches run concurrently.
        self._delivery_lock = threading.RLock()
        self._reminder_worker_guard = threading.Lock()
        self._reminder_worker_active = False

    def set_channels(self, channels):
        """Atomically replace active channels; the next poll uses this list."""
        with self._channels_lock:
            self.channels = tuple(channels)

    def baseline_channel(self, source: ChannelSource) -> dict:
        """Set the latest post as baseline; never backfill older deals."""
        posts = self._fetch_page(source.url)
        latest_id = max(post.post_id for post in posts)
        self._save_cursor(latest_id, source.username)
        return {"username": source.username, "latest_post_id": latest_id, "posts_read": len(posts)}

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

    def _write_state(self, state: dict):
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.state_path.with_suffix(self.state_path.suffix + ".tmp")
        temp.write_text(
            json.dumps(state, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        temp.replace(self.state_path)

    def export_state(self) -> dict:
        """Return a consistent snapshot for multi-device failover synchronization."""
        with self._delivery_lock:
            return self._load_state()

    def synchronize_state(self, synchronizer) -> dict:
        """Merge the cloud checkpoint without discarding device-local watcher metadata."""
        with self._poll_lock, self._delivery_lock:
            local_state = self._load_state()
            merged = synchronizer.initialize(local_state, allow_initialize=True)
            if not isinstance(merged, dict):
                raise RuntimeError("Checkpoint đồng bộ trả về dữ liệu không hợp lệ.")
            combined = dict(local_state)
            for key in (
                "channels", "sent_deal_signatures", "sent_fingerprints",
                "error_price_reminder", "expanded_notifications", "recent_alerts",
                "last_diagnostics", "telegram_admin_offset",
                "literal_error_gate_started_at",
            ):
                if key in merged:
                    combined[key] = merged[key]
            self._write_state(combined)
            return combined

    def _save_channel_state(self, channel_username: str, updates: dict):
        state = self._load_state()
        channels = state.setdefault("channels", {})
        channel_state = channels.setdefault(channel_username, {})
        channel_state.update(updates)
        self._write_state(state)

    def _save_cursor(self, post_id: int, channel_username: str = CHANNEL_USERNAME):
        self._save_channel_state(channel_username, {"last_seen_id": int(post_id)})

    def _record_diagnostics(self, diagnostic: dict):
        state = self._load_state()
        state["last_diagnostics"] = {
            "checked_at": datetime.now().astimezone().isoformat(timespec="seconds"),
            **diagnostic,
        }
        self._write_state(state)
        return state["last_diagnostics"]

    def get_diagnostics(self) -> dict:
        state = self._load_state()
        diagnostic = state.get("last_diagnostics")
        if isinstance(diagnostic, dict):
            return diagnostic
        legacy = state.get("channels", {}).get(CHANNEL_USERNAME, {}).get("diagnostics", {})
        return legacy if isinstance(legacy, dict) else {}

    def _source_match(self, post: ChannelPost, source: ChannelSource):
        signal, evidence = error_price_signal(post.text)
        if signal == "error":
            return ("error", evidence)
        relevant = is_relevant_deal(post.text, post.links)
        # Curated deal channels commonly publish image-led offers with little
        # text. A real post-media image is therefore sufficient for a normal
        # deal alert, even when its caption misses numeric discount thresholds.
        has_deal_image = bool(post.photo_url)
        # A very high discussion count is a strong popularity signal, but only
        # promote a recognisable product/deal post; ordinary viral chat is ignored.
        if relevant and (post.comment_count or 0) >= 50:
            return ("error", (f"{post.comment_count} bình luận",))
        if signal == "deal":
            return ("deal", ())
        if source.error_only:
            return None
        if relevant or has_deal_image:
            return ("deal", ())
        return None

    def check_now(self) -> dict:
        """Check every configured public preview without sending or moving cursors."""
        with self._poll_lock:
            with self._channels_lock:
                channels = tuple(self.channels)
            if not channels:
                raise RuntimeError("Chưa có kênh Telegram nào được bật.")
            results = []
            worker_count = len(channels)
            with ThreadPoolExecutor(max_workers=worker_count) as executor:
                pending = {
                    executor.submit(self._fetch_page, source.url): source
                    for source in channels
                }
                for future in as_completed(pending):
                    source = pending[future]
                    try:
                        posts = future.result()
                        for post in posts:
                            post.channel_label = source.label
                        results.append({
                            "username": source.username,
                            "label": source.label,
                            "ok": True,
                            "posts_read": len(posts),
                            "matched_visible": sum(
                                1 for post in posts if self._source_match(post, source)
                            ),
                            "images_visible": sum(1 for post in posts if post.photo_url),
                            "latest_post_id": max(post.post_id for post in posts),
                        })
                    except Exception as exc:
                        results.append({
                            "username": source.username,
                            "label": source.label,
                            "ok": False,
                            "error": str(exc),
                            "posts_read": 0,
                            "matched_visible": 0,
                            "images_visible": 0,
                        })
            ok_count = sum(1 for item in results if item["ok"])
            diagnostic = {
                "ok": ok_count > 0,
                "mode": "manual",
                "channels": results,
                "channels_ok": ok_count,
                "channels_total": len(results),
                "posts_read": sum(item["posts_read"] for item in results),
                "matched_visible": sum(item["matched_visible"] for item in results),
                "images_visible": sum(item.get("images_visible", 0) for item in results),
                "latest_post_id": max(
                    (item["latest_post_id"] for item in results
                     if item.get("ok") and item.get("latest_post_id") is not None),
                    default=None,
                ),
                "message": "Đã kiểm tra các trang xem trước công khai.",
            }
            return self._record_diagnostics(diagnostic)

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
        # Telegram public previews apply flood control to bursts of page requests.
        # Serialize preview requests, space them out, and honor the server's retry_after.
        global _PREVIEW_NEXT_REQUEST_AT
        raw = None
        content_type = ""
        last_error = None
        for attempt in range(3):
            with _PREVIEW_REQUEST_LOCK:
                wait = max(0.0, _PREVIEW_NEXT_REQUEST_AT - time.monotonic())
                if wait:
                    time.sleep(wait)
                try:
                    with urllib.request.urlopen(request, timeout=self.fetch_timeout) as response:
                        raw = response.read(MAX_PAGE_BYTES + 1)
                        content_type = response.headers.get("Content-Type", "")
                    _PREVIEW_NEXT_REQUEST_AT = time.monotonic() + _PREVIEW_MIN_INTERVAL_SECONDS
                    last_error = None
                    break
                except urllib.error.HTTPError as exc:
                    detail = exc.read().decode("utf-8", errors="replace")
                    if exc.code == 429:
                        retry_after = 0
                        try:
                            body = json.loads(detail)
                            retry_after = int((body.get("parameters") or {}).get("retry_after") or 0)
                        except (ValueError, TypeError, json.JSONDecodeError):
                            pass
                        if not retry_after:
                            header_wait = exc.headers.get("Retry-After", "0") if exc.headers else "0"
                            try:
                                retry_after = int(header_wait)
                            except (TypeError, ValueError):
                                retry_after = 0
                        if not retry_after:
                            match = re.search(r"retry\s+after\s+(\d+)", detail, re.IGNORECASE)
                            retry_after = int(match.group(1)) if match else 10
                        _PREVIEW_NEXT_REQUEST_AT = time.monotonic() + max(1, retry_after) + 1
                        last_error = RuntimeError(
                            f"Telegram giới hạn truy cập kênh (HTTP 429); chờ {retry_after}s trước lượt kế tiếp."
                        )
                        if attempt < 2:
                            continue
                        break
                    last_error = RuntimeError(f"Telegram HTTP Error {exc.code}: {detail}")
                    break
                except Exception as exc:
                    _PREVIEW_NEXT_REQUEST_AT = time.monotonic() + _PREVIEW_MIN_INTERVAL_SECONDS
                    last_error = exc
                    break
        if last_error is not None or raw is None:
            raise RuntimeError(f"Không tải được trang công khai Telegram: {last_error}") from last_error
        if len(raw) > MAX_PAGE_BYTES:
            raise RuntimeError("Trang Telegram vượt giới hạn dung lượng an toàn.")
        charset = "utf-8"
        match = re.search(r"charset=([\w-]+)", content_type, flags=re.IGNORECASE)
        if match:
            charset = match.group(1)
        try:
            html = raw.decode(charset, errors="replace")
        except LookupError:
            html = raw.decode("utf-8", errors="replace")
        parts = urllib.parse.urlparse(url).path.strip("/").split("/")
        username = parts[-1] if parts else CHANNEL_USERNAME
        if username == "s" and len(parts) > 1:
            username = parts[-1]
        posts = parse_channel_posts(html, username)
        if not posts:
            raise RuntimeError(
                "Telegram không trả về bài đăng theo cấu trúc công khai dự kiến."
            )
        return posts

    @staticmethod
    def normalize_channel_username(value: str) -> str:
        """Accept a public Telegram username or URL and return its username."""
        raw = str(value or "").strip()
        if not raw:
            raise ValueError("Anh chưa nhập tên hoặc link kênh Telegram.")
        if raw.startswith("@"):
            raw = raw[1:]
        if "://" in raw or raw.lower().startswith("t.me/"):
            parsed = urllib.parse.urlparse(raw if "://" in raw else "https://" + raw)
            if (parsed.hostname or "").lower() not in {"t.me", "www.t.me"}:
                raise ValueError("Link phải thuộc Telegram (t.me).")
            parts = [part for part in parsed.path.split("/") if part]
            if parts and parts[0].lower() == "s":
                parts = parts[1:]
            if not parts:
                raise ValueError("Link Telegram chưa có tên kênh.")
            raw = parts[0]
        if not re.fullmatch(r"[A-Za-z0-9_]{5,32}", raw):
            raise ValueError("Tên kênh không đúng định dạng username Telegram công khai.")
        return raw

    def check_channel_access(self, identifier: str) -> dict:
        """Verify one exact public channel by fetching and validating its own posts."""
        username = self.normalize_channel_username(identifier)
        posts = self._fetch_page(f"https://t.me/s/{username}")
        if not posts:
            raise RuntimeError("Không tìm thấy bài đăng công khai của kênh này.")
        if any(post.channel_username.casefold() != username.casefold() for post in posts):
            raise RuntimeError("Telegram trả về nội dung không khớp tên kênh đã nhập.")
        return {
            "username": username,
            "posts_read": len(posts),
            "latest_post_id": max(post.post_id for post in posts),
            "channel_url": f"https://t.me/{username}",
            "preview_url": f"https://t.me/s/{username}",
        }

    def _fetch_product_image(self, product_url: str) -> str:
        if not _is_product_url(product_url):
            return ""
        request = urllib.request.Request(
            product_url,
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120.0 Safari/537.36",
                "Accept": "text/html,application/xhtml+xml",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=self.fetch_timeout) as response:
                final_url = response.geturl()
                if not _is_product_url(final_url):
                    return ""
                content_type = response.headers.get("Content-Type", "")
                if "html" not in content_type.lower():
                    return ""
                raw = response.read(512 * 1024 + 1)
                if len(raw) > 512 * 1024:
                    return ""
                charset_match = re.search(r"charset=([\w-]+)", content_type, re.IGNORECASE)
                charset = charset_match.group(1) if charset_match else "utf-8"
                try:
                    html = raw.decode(charset, errors="replace")
                except LookupError:
                    html = raw.decode("utf-8", errors="replace")
                return parse_preview_image(html, final_url)
        except Exception:
            return ""

    @staticmethod
    def _canonical_product_key(url: str) -> str:
        try:
            parsed = urllib.parse.urlparse(str(url).strip())
            if parsed.scheme not in ("http", "https") or not parsed.hostname:
                return ""
            host = parsed.hostname.lower()
            path = re.sub(r"/+", "/", parsed.path or "/").rstrip("/")
            return f"{host}{path}".casefold()
        except ValueError:
            return ""

    @staticmethod
    def _price_values(text: str) -> list[int]:
        values = set()
        pattern = re.compile(
            r"(?<![a-z0-9])(\d[\d.,]*)(?:\s*)(k|tr|trieu|đ|d|vnd)(?![a-z])"
        )
        for match in pattern.finditer(_plain_text(text)):
            raw, unit = match.groups()
            unit = unit.casefold()
            try:
                if unit == "k":
                    amount = int(round(float(raw.replace(",", ".")) * 1000))
                elif unit in ("tr", "trieu"):
                    amount = int(round(float(raw.replace(",", ".")) * 1_000_000))
                else:
                    amount = int(re.sub(r"[^0-9]", "", raw))
                if amount > 0:
                    values.add(amount)
            except (TypeError, ValueError, OverflowError):
                continue
        return sorted(values)

    @staticmethod
    def _deal_signature(post: ChannelPost) -> dict:
        text = _plain_text(post.text)
        text = re.sub(r"https?://\S+", " ", text)
        text = re.sub(
            r"(?<![a-z0-9])\d[\d.,]*(?:\s*)(?:k|tr|trieu|đ|d|vnd)(?![a-z])",
            " ", text,
        )
        text = DEAL_CUE_PATTERN.sub(" ", text)
        text = re.sub(r"\b(?:loi gia|gia loi|bug gia|gia sap|gia ao)\b", " ", text)
        stopwords = {
            "tai", "nghe", "sale", "deal", "hot", "gia", "con", "chi",
            "giam", "soc", "voucher", "freeship", "ma", "uu", "dai",
            "mua", "ngay", "hang", "san", "pham", "chinh", "moi",
            "bao", "hanh", "toan", "quoc", "viet", "nam", "dong", "re",
        }
        tokens = sorted({
            token for token in re.findall(r"[a-z0-9]{2,}", text)
            if token not in stopwords
        })
        links = sorted({
            TelegramChannelWatcher._canonical_product_key(link)
            for link in post.links if _is_product_url(link)
        } - {""})
        return {
            "tokens": tokens,
            "prices": TelegramChannelWatcher._price_values(post.text),
            "links": links,
        }

    @staticmethod
    def _fingerprint(post: ChannelPost) -> str:
        signature = TelegramChannelWatcher._deal_signature(post)
        payload = (
            " ".join(signature["tokens"])
            + "|" + ",".join(map(str, signature["prices"]))
            + "|" + "|".join(signature["links"])
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def _load_sent_deals(self) -> list[dict]:
        saved = self._load_state().get("sent_deal_signatures", [])
        if not isinstance(saved, list):
            return []
        # Suppress cross-channel reposts only within the same short deal wave.
        # A later repost (for example 30 minutes later) is eligible again.
        cutoff = time.time() - 20 * 60
        return [
            item for item in saved
            if isinstance(item, dict)
            and isinstance(item.get("timestamp"), (int, float))
            and item["timestamp"] >= cutoff
        ]

    def _is_duplicate_deal(
        self, post: ChannelPost, sent_deals: list[dict], kind: str = "deal"
    ) -> bool:
        current = self._deal_signature(post)
        current_tokens = set(current["tokens"])
        current_links = set(current["links"])
        current_prices = set(current["prices"])
        for previous in sent_deals:
            # Let a later error-price classification reach its dedicated chat
            # even if the ordinary deal was already forwarded to the main chat.
            if kind == "error" and previous.get("kind") != "error":
                continue
            previous_prices = set(previous.get("prices", []))
            if bool(current_prices) != bool(previous_prices):
                continue
            if current_prices and not current_prices.intersection(previous_prices):
                continue
            previous_links = set(previous.get("links", []))
            if current_links and current_links.intersection(previous_links):
                return True
            previous_tokens = set(previous.get("tokens", []))
            common = current_tokens.intersection(previous_tokens)
            union = current_tokens.union(previous_tokens)
            if not union or len(common) < 3:
                continue
            similarity = len(common) / len(union)
            minimum_similarity = 0.82 if current_prices else 0.9
            if similarity >= minimum_similarity:
                return True
        return False

    def _save_deal_signature(self, post: ChannelPost, kind: str = "deal"):
        state = self._load_state()
        saved = state.get("sent_deal_signatures", [])
        if not isinstance(saved, list):
            saved = []
        cutoff = time.time() - 24 * 60 * 60
        saved = [
            item for item in saved
            if isinstance(item, dict)
            and isinstance(item.get("timestamp"), (int, float))
            and item["timestamp"] >= cutoff
        ]
        saved.append({
            **self._deal_signature(post),
            "kind": kind,
            "timestamp": time.time(),
        })
        state["sent_deal_signatures"] = saved[-500:]
        self._write_state(state)

    def _save_expanded_notification(self, post: ChannelPost, detail: str, purchase_links=None) -> str:
        """Store the full text behind the public 'Xem thêm' callback."""
        state = self._load_state()
        saved = state.get("expanded_notifications", {})
        if not isinstance(saved, dict):
            saved = {}
        cutoff = time.time() - 7 * 24 * 60 * 60
        saved = {
            key: value for key, value in saved.items()
            if isinstance(value, dict)
            and isinstance(value.get("timestamp"), (int, float))
            and value["timestamp"] >= cutoff
        }
        key = uuid.uuid4().hex[:12]
        saved[key] = {"timestamp": time.time(), "text": str(detail)[:3900], "purchase_links": list(purchase_links or [])[:20]}
        if len(saved) > 300:
            saved = dict(sorted(saved.items(), key=lambda item: item[1]["timestamp"])[-300:])
        state["expanded_notifications"] = saved
        self._write_state(state)
        return key

    def get_expanded_notification(self, key: str) -> str | None:
        saved = self._load_state().get("expanded_notifications", {})
        item = saved.get(str(key)) if isinstance(saved, dict) else None
        if not isinstance(item, dict):
            return None
        if time.time() - float(item.get("timestamp", 0)) > 7 * 24 * 60 * 60:
            return None
        return str(item.get("text") or "") or None

    def get_purchase_links(self, key: str) -> list[str]:
        saved = self._load_state().get("expanded_notifications", {})
        item = saved.get(str(key)) if isinstance(saved, dict) else None
        if not isinstance(item, dict):
            return []
        if time.time() - float(item.get("timestamp", 0)) > 7 * 24 * 60 * 60:
            return []
        return [
            str(url) for url in item.get("purchase_links", [])
            if isinstance(url, str) and url.startswith(("https://", "http://"))
        ][:20]

    def _save_recent_alert(self, post: ChannelPost, kind: str = "deal"):
        """Keep a bounded audit trail for the Telegram /recent command."""
        state = self._load_state()
        saved = state.get("recent_alerts", [])
        if not isinstance(saved, list):
            saved = []
        saved.append({
            "timestamp": time.time(),
            "kind": kind,
            "channel": post.channel_username,
            "text": str(post.text or "")[:1200],
            "url": str(post.url or ""),
            "photo_url": str(post.photo_url or ""),
        })
        state["recent_alerts"] = saved[-500:]
        self._write_state(state)

    def get_recent_alerts(self, window_minutes: int = 20) -> list[dict]:
        """Return newest successfully relayed alerts within the requested window."""
        cutoff = time.time() - max(1, int(window_minutes)) * 60
        saved = self._load_state().get("recent_alerts", [])
        if not isinstance(saved, list):
            return []
        return sorted(
            [item for item in saved
             if isinstance(item, dict)
             and isinstance(item.get("timestamp"), (int, float))
             and item["timestamp"] >= cutoff],
            key=lambda item: item["timestamp"],
            reverse=True,
        )

    def _seen_fingerprints(self) -> dict:
        saved = self._load_state().get("sent_fingerprints", {})
        if not isinstance(saved, dict):
            return {}
        # Exact fingerprints use the same 20-minute cross-channel window.
        cutoff = time.time() - 20 * 60
        return {
            key: value for key, value in saved.items()
            if isinstance(value, (int, float)) and value >= cutoff
        }

    def _save_fingerprint(self, fingerprint: str):
        state = self._load_state()
        saved = state.get("sent_fingerprints", {})
        if not isinstance(saved, dict):
            saved = {}
        cutoff = time.time() - 24 * 60 * 60
        saved = {
            key: value for key, value in saved.items()
            if isinstance(value, (int, float)) and value >= cutoff
        }
        saved[fingerprint] = time.time()
        if len(saved) > 500:
            saved = dict(sorted(saved.items(), key=lambda item: item[1])[-500:])
        state["sent_fingerprints"] = saved
        self._write_state(state)

    @staticmethod
    @staticmethod
    def _literal_loi_gia(text: str) -> bool:
        return "lỗi giá" in matching_keywords(text)

    @staticmethod
    def _error_price_reminder_text() -> str:
        return ERROR_PRICE_ALERT_TEXT

    @staticmethod
    def _telegram_retry_after(exc: Exception) -> int | None:
        match = re.search(r'"retry_after"\s*:\s*(\d+)', str(exc))
        return max(1, int(match.group(1))) if match else None

    def _send_error_price_signal(self, token, main_chat_id, error_chat_id):
        main_destination = str(main_chat_id or "").strip()
        error_destination = str(error_chat_id or "").strip()
        destination = error_destination or main_destination
        if not destination:
            raise ValueError("Chưa cấu hình nhóm nhận cảnh báo lỗi giá.")
        try:
            return send_message(
                token, destination, self._error_price_reminder_text(), parse_mode="HTML"
            )
        except Exception:
            if not error_destination or error_destination == main_destination:
                raise
            return send_message(
                token, main_destination, self._error_price_reminder_text(), parse_mode="HTML"
            )

    def _start_error_price_reminder(self, token, main_chat_id, error_chat_id):
        """A phrase-bearing source post after a quiet minute starts a 60-second alert chain."""
        now = time.time()
        with self._delivery_lock:
            state = self._load_state()
            gate_started_at = float(state.get("literal_error_gate_started_at", 0) or 0)
            # The first phrase-bearing deal starts a fixed 60-second gate.
            # Other phrase-bearing deals during that minute do not reset the timer.
            if not gate_started_at:
                state["literal_error_gate_started_at"] = now
                self._write_state(state)
                return False
            if now - gate_started_at < 60:
                return False
            state["literal_error_gate_started_at"] = now

            reminder = {
                "started_at": now,
                "destination": str(error_chat_id or "").strip() or str(main_chat_id or "").strip(),
                "next_due": [now + offset for offset in ERROR_PRICE_ALERT_OFFSETS_SECONDS],
                "next_index": 0,
            }
            state["error_price_reminder"] = reminder
            self._write_state(state)
            try:
                self._send_error_price_signal(token, main_chat_id, error_chat_id)
            except Exception as exc:
                retry_after = self._telegram_retry_after(exc)
                reminder["next_due"][0] = now + (retry_after or 30)
                reminder["last_error"] = str(exc)[:500]
                state["error_price_reminder"] = reminder
                self._write_state(state)
                self._ensure_error_price_reminder_worker(token, main_chat_id, error_chat_id)
                return False
            reminder["next_index"] = 1
            state["error_price_reminder"] = reminder
            self._write_state(state)
            self._ensure_error_price_reminder_worker(token, main_chat_id, error_chat_id)
            return True

    def _send_due_error_price_reminders(self, token, main_chat_id, error_chat_id):
        now = time.time()
        with self._delivery_lock:
            state = self._load_state()
            reminder = state.get("error_price_reminder", {})
            if not isinstance(reminder, dict):
                return 0
            due = reminder.get("next_due", [])
            index = int(reminder.get("next_index", 0) or 0)
            if index >= len(due) or now < float(due[index]):
                return 0
            try:
                self._send_error_price_signal(token, main_chat_id, error_chat_id)
            except Exception as exc:
                retry_after = self._telegram_retry_after(exc)
                due[index] = now + (retry_after or 30)
                reminder["next_due"] = due
                reminder["last_error"] = str(exc)[:500]
                state["error_price_reminder"] = reminder
                self._write_state(state)
                return 0
            index += 1
            reminder["next_index"] = index
            if index < len(due):
                due[index] = max(float(due[index]), time.time() + 12)
                reminder["next_due"] = due
                state["error_price_reminder"] = reminder
            else:
                state.pop("error_price_reminder", None)
            self._write_state(state)
            return 1

    def _ensure_error_price_reminder_worker(self, token, main_chat_id, error_chat_id):
        """Run reminder deadlines independently of the slower channel-poll interval."""
        with self._reminder_worker_guard:
            if self._reminder_worker_active:
                return
            state = self._load_state()
            reminder = state.get("error_price_reminder", {})
            if not isinstance(reminder, dict) or not reminder.get("next_due"):
                return
            index = int(reminder.get("next_index", 0) or 0)
            if index >= len(reminder["next_due"]):
                return
            self._reminder_worker_active = True
            threading.Thread(
                target=self._run_error_price_reminder_worker,
                args=(token, main_chat_id, error_chat_id),
                name="CyanDeal-ErrorPrice-Reminder",
                daemon=True,
            ).start()

    def _run_error_price_reminder_worker(self, token, main_chat_id, error_chat_id):
        try:
            while True:
                with self._delivery_lock:
                    state = self._load_state()
                    reminder = state.get("error_price_reminder", {})
                    if not isinstance(reminder, dict):
                        return
                    due = reminder.get("next_due", [])
                    index = int(reminder.get("next_index", 0) or 0)
                    if index >= len(due):
                        return
                    deadline = float(due[index])
                wait = deadline - time.time()
                if wait > 0:
                    time.sleep(min(wait, 1.0))
                    continue
                self._send_due_error_price_reminders(token, main_chat_id, error_chat_id)
        finally:
            with self._reminder_worker_guard:
                self._reminder_worker_active = False
            # If a new chain was created at the worker-exit boundary, pick it up.
            self._ensure_error_price_reminder_worker(token, main_chat_id, error_chat_id)

    @staticmethod
    def _relay_post(
        post: ChannelPost,
        token: str,
        chat_id: str | int,
        watcher=None,
        kind: str | None = None,
        error_chat_id: str | int | None = None,
        diagnostics: dict | None = None,
    ):
        if kind is None:
            signal, _evidence = error_price_signal(post.text)
            if signal in ("error", "deal"):
                kind = signal
            elif is_relevant_deal(post.text, post.links) or bool(post.photo_url):
                kind = "deal"
            else:
                return False

        configured_error_chat = str(error_chat_id or "").strip()
        main_chat = str(chat_id or "").strip()
        destination = configured_error_chat if kind == "error" and configured_error_chat else main_chat
        source_label = post.channel_label or post.channel_username
        original_text = str(post.text or "(Bài đăng không có mô tả văn bản)")
        escaped_text = html.escape(original_text)
        # Bold only the phrase already present in the source post; never insert it.
        escaped_text = re.sub(
            r"lỗi\s+giá",
            lambda match: f"<b>{match.group(0)}</b>",
            escaped_text,
            flags=re.IGNORECASE,
        )
        message_lines = [escaped_text]
        if post.channel_label == "KIỂM THỬ NỘI BỘ":
            message_lines.extend(["", "🧪 Tin giả lập nội bộ — không có bài đăng gốc."])
        else:
            message_lines.extend(["", f"🔗 Bài gốc: {html.escape(post.url)}"])
        message_lines.append(
            f"📣 Nguồn: {html.escape(source_label)} (@{html.escape(post.channel_username)})"
        )
        marker = deal_marker(post.text, kind, post.links, has_product_image=bool(post.photo_url))
        if marker:
            message_lines.append(marker)
        full_message = "\n".join(message_lines).strip()

        def deliver(target):
            if post.photo_url:
                if len(full_message) <= 1024:
                    send_photo(token, target, post.photo_url, full_message, parse_mode="HTML")
                else:
                    send_photo(token, target, post.photo_url, "", parse_mode="HTML")
                    remaining = full_message
                    while remaining:
                        chunk = remaining[:3900]
                        if len(remaining) > 3900:
                            split_at = chunk.rfind("\n")
                            if split_at < 2000:
                                split_at = chunk.rfind(" ")
                            if split_at >= 2000:
                                chunk = remaining[:split_at]
                        send_message(token, target, chunk.rstrip(), parse_mode="HTML")
                        remaining = remaining[len(chunk):].lstrip()
            else:
                remaining = full_message
                while remaining:
                    chunk = remaining[:3900]
                    if len(remaining) > 3900:
                        split_at = chunk.rfind("\n")
                        if split_at < 2000:
                            split_at = chunk.rfind(" ")
                        if split_at >= 2000:
                            chunk = remaining[:split_at]
                    send_message(token, target, chunk.rstrip(), parse_mode="HTML")
                    remaining = remaining[len(chunk):].lstrip()

        try:
            deliver(destination)
        except Exception:
            # Do not lose an error-price deal when the dedicated group rejects it.
            if kind != "error" or not configured_error_chat or configured_error_chat == main_chat:
                raise
            deliver(main_chat)
            destination = main_chat

        if diagnostics is not None:
            diagnostics["messages_sent"] = diagnostics.get("messages_sent", 0) + int(not post.photo_url or len(full_message) > 1024)
            diagnostics["photos_sent"] = diagnostics.get("photos_sent", 0) + int(bool(post.photo_url))
            if kind == "error" and destination == main_chat and configured_error_chat:
                diagnostics["error_group_fallbacks"] = diagnostics.get("error_group_fallbacks", 0) + 1
        return True


    def _poll_channel(
        self,
        source: ChannelSource,
        token: str,
        chat_id: str | int,
        error_chat_id: str | int | None = None,
        latest_posts: list[ChannelPost] | None = None,
    ) -> dict:
        state = self._load_state()
        channel_state = state.get("channels", {}).get(source.username, {})
        last_seen_id = channel_state.get("last_seen_id")

        if latest_posts is None:
            latest_posts = self._fetch_page(source.url)
        latest_id = max(post.post_id for post in latest_posts)
        matched_visible = sum(
            1 for post in latest_posts if self._source_match(post, source)
        )
        if last_seen_id is None:
            self._save_cursor(latest_id, source.username)
            return {
                "username": source.username, "label": source.label,
                "baseline": True, "new_posts": 0, "matched": 0,
                "sent": 0, "duplicates": 0, "last_seen_id": latest_id,
                "latest_post_id": latest_id, "posts_read": len(latest_posts),
                "matched_visible": matched_visible,
            }

        try:
            last_seen_id = int(last_seen_id)
        except (TypeError, ValueError) as exc:
            raise RuntimeError(f"Mốc bài đăng đã lưu của @{source.username} không hợp lệ.") from exc

        if latest_id <= last_seen_id:
            return {
                "username": source.username, "label": source.label,
                "baseline": False, "new_posts": 0, "matched": 0,
                "sent": 0, "duplicates": 0, "last_seen_id": last_seen_id,
                "latest_post_id": latest_id, "posts_read": len(latest_posts),
                "matched_visible": matched_visible,
            }

        collected = {post.post_id: post for post in latest_posts}
        oldest_latest = min(collected)
        if oldest_latest > last_seen_id:
            page_url = f"{source.url}?before={oldest_latest}"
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
                page_url = f"{source.url}?before={oldest}"
            if not reached_cursor:
                raise RuntimeError(
                    f"Kênh @{source.username} đăng quá nhiều bài giữa hai lượt quét; "
                    "chưa xử lý để tránh bỏ sót bài."
                )

        new_posts = [
            collected[key] for key in sorted(collected) if key > last_seen_id
        ]
        matched = sent = duplicates = 0
        cursor = last_seen_id
        fingerprints = self._seen_fingerprints()
        sent_deals = self._load_sent_deals()
        delivery = {
            "images_sent": 0,
            "images_missing": 0,
            "image_send_failures": 0,
            "image_warnings": [],
        }

        for post in new_posts:
            match = self._source_match(post, source)
            if match:
                matched += 1
                fingerprint = self._fingerprint(post)
                kind, _ = match
                # Fetches remain concurrent, but deduplication + Telegram send
                # + durable signature writes are serialized across all enabled
                # channels. This prevents two workers seeing the same unseen
                # deal and both forwarding it before either saves its marker.
                with self._delivery_lock:
                    fingerprints = self._seen_fingerprints()
                    sent_deals = self._load_sent_deals()
                    if fingerprint in fingerprints or self._is_duplicate_deal(post, sent_deals, kind):
                        duplicates += 1
                    else:
                        self._relay_post(
                            post, token, chat_id, watcher=self, kind=kind,
                            error_chat_id=error_chat_id, diagnostics=delivery,
                        )
                        sent += 1
                        self._save_fingerprint(fingerprint)
                        self._save_deal_signature(post, kind)
                        self._save_recent_alert(post, kind)
                        if self._literal_loi_gia(post.text):
                            self._start_error_price_reminder(token, chat_id, error_chat_id)
                        fingerprints[fingerprint] = time.time()
                        sent_deals.append({
                            **self._deal_signature(post),
                            "kind": kind,
                            "timestamp": time.time(),
                        })
            self._save_cursor(post.post_id, source.username)
            cursor = post.post_id

        return {
            "username": source.username, "label": source.label,
            "baseline": False, "new_posts": len(new_posts),
            "matched": matched, "sent": sent, "duplicates": duplicates,
            "last_seen_id": cursor, "latest_post_id": latest_id,
            "posts_read": len(latest_posts), "matched_visible": matched_visible,
            **delivery,
        }

    def poll(
        self,
        token: str,
        chat_id: str | int,
        error_chat_id: str | int | None = None,
    ) -> dict:
        token = str(token).strip()
        chat_id = str(chat_id).strip()
        error_chat_id = str(error_chat_id or "").strip()
        if not token or not chat_id:
            raise ValueError("Cần cấu hình Telegram Bot Token và Chat ID.")

        self._ensure_error_price_reminder_worker(token, chat_id, error_chat_id)
        self._send_due_error_price_reminders(token, chat_id, error_chat_id)
        with self._poll_lock:
            results = []
            errors = []
            # Fetch all channel previews together; handle each channel as soon
            # as its first page arrives, so one slow channel cannot block others.
            with self._channels_lock:
                channels = tuple(self.channels)
            if not channels:
                raise RuntimeError("Chưa có kênh Telegram nào được bật.")
            # Every enabled channel gets its own fetch worker. Disabled channels are
            # absent from the active list, so there is no fixed seven-channel scan.
            worker_count = len(channels)
            with ThreadPoolExecutor(max_workers=worker_count) as executor:
                pending = {
                    executor.submit(self._fetch_page, source.url): source
                    for source in channels
                }
                for future in as_completed(pending):
                    source = pending[future]
                    try:
                        posts = future.result()
                        for post in posts:
                            post.channel_label = source.label
                        results.append(self._poll_channel(
                            source, token, chat_id, error_chat_id,
                            latest_posts=posts,
                        ))
                    except Exception as exc:
                        errors.append({
                            "username": source.username,
                            "label": source.label,
                            "error": str(exc),
                        })

            ok_count = len(results)
            diagnostic = {
                "ok": ok_count > 0,
                "mode": "automatic",
                "channels": [
                    {**item, "ok": True} for item in results
                ] + [
                    {**item, "ok": False} for item in errors
                ],
                "channels_ok": ok_count,
                "channels_total": len(channels),
                "posts_read": sum(item["posts_read"] for item in results),
                "matched_visible": sum(item["matched_visible"] for item in results),
                "new_posts": sum(item["new_posts"] for item in results),
                "matched_new": sum(item["matched"] for item in results),
                "sent": sum(item["sent"] for item in results),
                "duplicates": sum(item["duplicates"] for item in results),
                "images_sent": sum(item.get("images_sent", 0) for item in results),
                "images_missing": sum(item.get("images_missing", 0) for item in results),
                "image_send_failures": sum(item.get("image_send_failures", 0) for item in results),
                "image_warnings": [
                    warning for item in results
                    for warning in item.get("image_warnings", [])
                ][:10],
                "errors": errors,
                "message": "Đã theo dõi các nguồn Telegram công khai.",
            }
            self._record_diagnostics(diagnostic)
            # Preserve the original single-channel result fields for callers/tests
            # that explicitly instantiate the watcher with one source.
            single_channel = (
                results[0]
                if len(channels) == 1 and len(results) == 1 and not errors
                else {}
            )
            return {
                "baseline": (
                    len(results) == len(channels)
                    and not errors
                    and all(item["baseline"] for item in results)
                ),
                "new_posts": diagnostic["new_posts"],
                "matched": diagnostic["matched_new"],
                "sent": diagnostic["sent"],
                "duplicates": diagnostic["duplicates"],
                "last_seen_id": single_channel.get("last_seen_id"),
                "latest_post_id": single_channel.get("latest_post_id"),
                "posts_read": diagnostic["posts_read"],
                "matched_visible": diagnostic["matched_visible"],
                "channels": diagnostic["channels"],
                "errors": errors,
                "channels_ok": ok_count,
                "channels_total": len(channels),
                "images_sent": diagnostic["images_sent"],
                "images_missing": diagnostic["images_missing"],
                "image_send_failures": diagnostic["image_send_failures"],
                "image_warnings": diagnostic["image_warnings"],
            }
