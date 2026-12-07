"""Product intelligence: product classification, price history and voucher evidence.

The module is deliberately conservative: public HTML is a fallback, and a voucher
is never called verified unless the marketplace checkout/apply state was observed.
"""
from __future__ import annotations

import json
import re
import sqlite3
from contextlib import closing
import time
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path
from typing import Any


MARKET_HOSTS = {
    "shopee": ("shopee.vn", "www.shopee.vn"),
    "lazada": ("lazada.vn", "www.lazada.vn"),
}
CATEGORY_RULES = (
    ("Điện tử", "Âm thanh", ("tai nghe", "headphone", "earphone", "loa bluetooth", "loa")),
    ("Điện tử", "Điện thoại & máy tính bảng", ("điện thoại", "smartphone", "iphone", "samsung galaxy", "tablet", "ipad")),
    ("Điện tử", "Máy tính & linh kiện", ("laptop", "máy tính", "cpu", "gpu", "card màn hình", "ram", "ssd", "mainboard")),
    ("Điện tử", "Phụ kiện", ("sạc", "cáp", "củ sạc", "pin dự phòng", "hub usb", "chuột", "bàn phím")),
    ("Gia dụng", "Thiết bị gia đình", ("máy hút bụi", "robot hút bụi", "nồi chiên", "máy lọc không khí", "máy lọc nước")),
    ("Thời trang", "Quần áo & phụ kiện", ("áo", "quần", "giày", "dép", "túi xách", "đồng hồ")),
    ("Sức khỏe & làm đẹp", "Chăm sóc cá nhân", ("mỹ phẩm", "sữa rửa mặt", "kem chống nắng", "máy sấy tóc")),
    ("Nhà cửa & đời sống", "Đồ dùng gia đình", ("chăn", "ga", "gối", "đèn", "nội thất")),
)


def detect_marketplace(url: str) -> str:
    parsed = urllib.parse.urlparse(str(url).strip())
    host = (parsed.hostname or "").lower()
    for market, hosts in MARKET_HOSTS.items():
        if host in hosts or any(host.endswith("." + h) for h in hosts):
            return market
    raise ValueError("Chỉ hỗ trợ link sản phẩm Shopee Việt Nam hoặc Lazada Việt Nam.")


def normalize_product_url(url: str) -> str:
    raw = str(url or "").strip()
    parsed = urllib.parse.urlparse(raw)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ValueError("Link sản phẩm không hợp lệ.")
    detect_marketplace(raw)
    # Remove tracking query parameters while preserving SKU/variant selectors.
    keep = {"sp_atk", "sku", "variation", "variation_id", "v"}
    query = urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
    clean = [(k, v) for k, v in query if k.lower() in keep]
    return urllib.parse.urlunparse((
        parsed.scheme, parsed.netloc, parsed.path, "", urllib.parse.urlencode(clean), ""
    ))


def classify_category(title: str) -> tuple[str, str]:
    text = str(title or "").casefold()
    for main, sub, words in CATEGORY_RULES:
        if any(word.casefold() in text for word in words):
            return main, sub
    return "Chưa xác định", "Cần phân tích thêm"


def parse_price(value: Any) -> int | None:
    if value is None:
        return None
    digits = re.sub(r"[^0-9]", "", str(value))
    if not digits:
        return None
    try:
        price = int(digits)
    except ValueError:
        return None
    return price if 0 < price < 2_000_000_000 else None


class _MetaParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.meta: dict[str, str] = {}
        self.links: list[tuple[str, str]] = []
        self.title_parts: list[str] = []
        self.in_title = False

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag.lower() == "meta":
            key = (a.get("property") or a.get("name") or "").lower()
            value = a.get("content", "")
            if key and value:
                self.meta[key] = value
        elif tag.lower() == "a" and a.get("href"):
            self.links.append((a.get("href", ""), a.get("aria-label", "") or a.get("title", "")))
        elif tag.lower() == "title":
            self.in_title = True

    def handle_endtag(self, tag):
        if tag.lower() == "title":
            self.in_title = False

    def handle_data(self, data):
        if self.in_title and data.strip():
            self.title_parts.append(data.strip())


@dataclass
class VoucherCandidate:
    code: str = ""
    title: str = ""
    discount_text: str = ""
    min_spend: str = ""
    expiry: str = ""
    source: str = ""
    save_url: str = ""
    product_url: str = ""
    status: str = "unverified"
    evidence: str = "Tìm thấy thông tin hiển thị; chưa thử áp dụng trong giỏ hàng."


@dataclass
class ProductAnalysis:
    marketplace: str
    product_url: str
    title: str = ""
    brand: str = ""
    category: str = "Chưa xác định"
    subcategory: str = "Cần phân tích thêm"
    current_price: int | None = None
    original_price: int | None = None
    image_url: str = ""
    product_id: str = ""
    page_status: str = "not_checked"
    history_count: int = 0
    lowest_seen_price: int | None = None
    highest_seen_price: int | None = None
    vouchers: list[VoucherCandidate] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


class ProductIntelligence:
    """Local SQLite history plus conservative public-page product extraction."""

    def __init__(self, database: str | Path):
        self.database = Path(database)
        self.database.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.database)) as db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS product_observations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    market TEXT NOT NULL,
                    product_key TEXT NOT NULL,
                    url TEXT NOT NULL,
                    title TEXT NOT NULL,
                    price INTEGER NOT NULL,
                    observed_at TEXT NOT NULL
                )
            """)
            db.execute("""
                CREATE INDEX IF NOT EXISTS idx_product_history
                ON product_observations(market, product_key, id)
            """)
            db.commit()

    @staticmethod
    def _product_key(market: str, url: str, title: str = "") -> str:
        parsed = urllib.parse.urlparse(url)
        path = parsed.path.rstrip("/")
        # Marketplace item IDs are stable in the URL path when available.
        match = re.search(r"(?:i\.|-i\.)?(\d{8,})(?:\.|$|/)", path)
        if match:
            return match.group(1)
        return path or re.sub(r"\W+", "-", title.casefold())[:100]

    def _record(self, market: str, key: str, url: str, title: str, price: int):
        stamp = datetime.now(timezone.utc).isoformat()
        with closing(sqlite3.connect(self.database)) as db:
            # Avoid inflating history when the same price is observed repeatedly
            # within a short 20-minute window.
            row = db.execute(
                "SELECT price, observed_at FROM product_observations "
                "WHERE market=? AND product_key=? ORDER BY id DESC LIMIT 1",
                (market, key),
            ).fetchone()
            if row and int(row[0]) == price:
                try:
                    last = datetime.fromisoformat(row[1])
                    if (datetime.now(timezone.utc) - last).total_seconds() < 1200:
                        return
                except Exception:
                    pass
            db.execute(
                "INSERT INTO product_observations(market,product_key,url,title,price,observed_at) VALUES(?,?,?,?,?,?)",
                (market, key, url, title, price, stamp),
            )
            db.commit()

    def history(self, market: str, key: str, limit: int = 100) -> list[dict]:
        with closing(sqlite3.connect(self.database)) as db:
            rows = db.execute(
                "SELECT price, observed_at FROM product_observations "
                "WHERE market=? AND product_key=? ORDER BY id DESC LIMIT ?",
                (market, key, max(1, min(int(limit), 500))),
            ).fetchall()
        return [{"price": int(p), "observed_at": stamp} for p, stamp in reversed(rows)]

    def analyze_public(self, url: str, timeout: int = 18) -> ProductAnalysis:
        clean_url = normalize_product_url(url)
        market = detect_marketplace(clean_url)
        result = ProductAnalysis(marketplace=market, product_url=clean_url)
        request = urllib.request.Request(
            clean_url,
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124 Safari/537.36",
                "Accept-Language": "vi-VN,vi;q=0.9,en;q=0.8",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                html = response.read(3_000_000).decode("utf-8", "replace")
            parser = _MetaParser()
            parser.feed(html)
            meta = parser.meta
            result.title = (
                meta.get("og:title") or meta.get("twitter:title")
                or " ".join(parser.title_parts)
            ).strip()
            result.image_url = meta.get("og:image", "")
            result.current_price = (
                parse_price(meta.get("product:price:amount"))
                or parse_price(meta.get("og:price:amount"))
            )
            result.page_status = "public_page_read"
            result.notes.append("Thông tin lấy từ trang công khai; có thể thiếu dữ liệu do nội dung tải động.")
            # Search embedded JSON-LD offers where present.
            for match in re.finditer(r'<script[^>]+type=["\']application/ld\+json["\'][^>]*>(.*?)</script>', html, re.I | re.S):
                try:
                    obj = json.loads(match.group(1))
                except Exception:
                    continue
                stack = obj if isinstance(obj, list) else [obj]
                while stack:
                    item = stack.pop()
                    if isinstance(item, dict):
                        if item.get("@type") == "Product":
                            result.title = result.title or str(item.get("name", ""))
                            brand = item.get("brand")
                            result.brand = str(brand.get("name", "")) if isinstance(brand, dict) else str(brand or "")
                            offers = item.get("offers")
                            offer_list = offers if isinstance(offers, list) else [offers]
                            for offer in offer_list:
                                if isinstance(offer, dict):
                                    result.current_price = result.current_price or parse_price(offer.get("price"))
                                    result.original_price = result.original_price or parse_price(offer.get("highPrice"))
                        for value in item.values():
                            if isinstance(value, (dict, list)):
                                stack.append(value)
                    elif isinstance(item, list):
                        stack.extend(item)
            # Discover only voucher-related links actually present on the page.
            for href, label in parser.links:
                label_text = (label or "").casefold()
                if not any(word in label_text for word in ("voucher", "mã giảm", "coupon", "ưu đãi", "collect")):
                    continue
                absolute = urllib.parse.urljoin(clean_url, href)
                parsed = urllib.parse.urlparse(absolute)
                if parsed.scheme in ("http", "https") and parsed.hostname and parsed.hostname.endswith(("shopee.vn", "lazada.vn")):
                    result.vouchers.append(VoucherCandidate(
                        title=label or "Trang voucher",
                        source=market,
                        save_url=absolute,
                        product_url=clean_url,
                        status="unverified",
                        evidence="Đường dẫn voucher được phát hiện trên trang sản phẩm; chưa xác minh điều kiện hoặc lưu mã.",
                    ))
            result.category, result.subcategory = classify_category(result.title)
            if not result.title:
                result.notes.append("Không đọc được tên sản phẩm từ HTML công khai.")
            if result.current_price:
                key = self._product_key(market, clean_url, result.title)
                result.product_id = key
                self._record(market, key, clean_url, result.title, result.current_price)
                history = self.history(market, key)
                result.history_count = len(history)
                if history:
                    prices = [row["price"] for row in history]
                    result.lowest_seen_price = min(prices)
                    result.highest_seen_price = max(prices)
            else:
                result.notes.append("Chưa đọc được giá từ HTML; cần dùng trình duyệt TinyFish để đọc nội dung tải động.")
        except Exception as exc:
            result.page_status = "public_page_unavailable"
            result.notes.append(f"Không đọc được trang công khai: {exc}")
        return result

    def merge_agent_result(self, url: str, data: dict[str, Any]) -> ProductAnalysis:
        clean_url = normalize_product_url(url)
        market = detect_marketplace(clean_url)
        title = str(data.get("title") or "").strip()
        category, subcategory = classify_category(title)
        result = ProductAnalysis(
            marketplace=market,
            product_url=clean_url,
            title=title,
            brand=str(data.get("brand") or ""),
            category=str(data.get("category") or category),
            subcategory=str(data.get("subcategory") or subcategory),
            current_price=parse_price(data.get("current_price")),
            original_price=parse_price(data.get("original_price")),
            image_url=str(data.get("image_url") or ""),
            page_status=str(data.get("page_status") or "agent_read"),
        )
        key = self._product_key(market, clean_url, title)
        result.product_id = key
        if result.current_price:
            self._record(market, key, clean_url, title, result.current_price)
            history = self.history(market, key)
            result.history_count = len(history)
            if history:
                prices = [x["price"] for x in history]
                result.lowest_seen_price = min(prices)
                result.highest_seen_price = max(prices)
        for item in data.get("vouchers", []) if isinstance(data.get("vouchers"), list) else []:
            if not isinstance(item, dict):
                continue
            save_url = str(item.get("save_url") or "").strip()
            if save_url:
                parsed = urllib.parse.urlparse(save_url)
                allowed_hosts = MARKET_HOSTS[market]
                host = (parsed.hostname or "").lower()
                if (
                    parsed.scheme not in ("http", "https")
                    or not host
                    or not any(host == item or host.endswith("." + item) for item in allowed_hosts)
                ):
                    save_url = ""
            result.vouchers.append(VoucherCandidate(
                code=str(item.get("code") or ""),
                title=str(item.get("title") or ""),
                discount_text=str(item.get("discount") or ""),
                min_spend=str(item.get("min_spend") or ""),
                expiry=str(item.get("expiry") or ""),
                source=market,
                save_url=save_url,
                product_url=clean_url,
                status="unverified",
                evidence=str(item.get("evidence") or "Agent tìm thấy voucher nhưng chưa xác minh áp dụng trong giỏ hàng."),
            ))
        result.notes.append("Voucher chỉ được xác minh khi trạng thái áp dụng thực tế được quan sát; link không rõ nguồn sẽ bị loại.")
        return result


def format_analysis(result: ProductAnalysis) -> str:
    lines = [
        f"🔎 PHÂN TÍCH SẢN PHẨM — {result.marketplace.upper()}",
        result.title or "Chưa đọc được tên sản phẩm",
        f"Ngành hàng: {result.category} → {result.subcategory}",
        f"Giá hiện tại: {result.current_price:,}đ" if result.current_price else "Giá hiện tại: Chưa đọc được",
    ]
    if result.original_price:
        lines.append(f"Giá gốc hiển thị: {result.original_price:,}đ")
    if result.lowest_seen_price:
        lines.append(f"Đáy giá Cyan đã ghi nhận: {result.lowest_seen_price:,}đ ({result.history_count} lần ghi nhận)")
    else:
        lines.append("Lịch sử giá: Bắt đầu tích lũy từ lần kiểm tra này.")
    if result.vouchers:
        lines.append("Voucher/đường dẫn tìm thấy:")
        for voucher in result.vouchers[:8]:
            lines.append(f"• {voucher.title or voucher.code or 'Voucher'} — CHƯA XÁC MINH")
            if voucher.save_url:
                lines.append(f"  Nơi lưu mã: {voucher.save_url}")
    else:
        lines.append("Voucher: Chưa tìm thấy đường dẫn nhận/lưu mã có thể xác minh.")
    lines.extend(f"• {note}" for note in result.notes[:3])
    lines.append("Mở sản phẩm: " + result.product_url)
    return "\n".join(lines)



def analyze_with_tinyfish(
    service: ProductIntelligence,
    client,
    url: str,
    profile_id: str = "",
    timeout_seconds: int = 210,
) -> ProductAnalysis:
    """Read product and visible voucher evidence with an existing browser profile.

    The agent is explicitly read-only: it must not collect vouchers, add to cart,
    apply codes, submit forms, or place orders. Returned voucher links are
    candidates until a real apply result is observed separately.
    """
    clean_url = normalize_product_url(url)
    schema = {
        "type": "object",
        "properties": {
            "page_status": {"type": "string"},
            "title": {"type": "string"},
            "brand": {"type": "string"},
            "category": {"type": "string"},
            "subcategory": {"type": "string"},
            "current_price": {"type": "string"},
            "original_price": {"type": "string"},
            "image_url": {"type": "string"},
            "vouchers": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "code": {"type": "string"},
                        "title": {"type": "string"},
                        "discount": {"type": "string"},
                        "min_spend": {"type": "string"},
                        "expiry": {"type": "string"},
                        "save_url": {"type": "string"},
                        "evidence": {"type": "string"},
                    },
                },
            },
        },
        "required": ["page_status", "title", "current_price", "vouchers"],
    }
    goal = (
        "Đọc trang sản phẩm đang mở. Chỉ đọc thông tin nhìn thấy được: tên, "
        "thương hiệu, ngành hàng, giá hiện tại, giá gốc, ảnh. Sau đó kiểm tra "
        "các voucher/ưu đãi hiển thị sẵn cho sản phẩm hoặc tài khoản đang đăng "
        "nhập (nếu phiên trình duyệt đã có đăng nhập). Với mỗi voucher, trích "
        "mã, tên, mức giảm, đơn tối thiểu, hạn dùng và href chính xác của nút "
        "nhận/lưu mã nếu trang hiển thị. Không tự chế URL. KHÔNG bấm nút nhận/"
        "lưu voucher, KHÔNG áp mã, KHÔNG thêm giỏ, KHÔNG gửi biểu mẫu, KHÔNG "
        "đặt hàng và KHÔNG thay đổi tài khoản. Không khẳng định voucher áp dụng "
        "được nếu chưa quan sát được trạng thái áp dụng thực tế. Nếu gặp CAPTCHA, "
        "xác minh hoặc chặn truy cập thì dừng, không vượt qua. Chỉ trả dữ liệu "
        "thực sự quan sát được; trường không có để trống."
    )
    payload = {
        "url": clean_url,
        "goal": goal,
        "output_schema": schema,
        "browser_profile": "lite",
    }
    if str(profile_id or "").strip():
        payload.update({"use_profile": True, "profile_id": str(profile_id).strip()})
    queued = client._request("https://agent.tinyfish.ai/v1/automation/run-async", "POST", payload)
    run_id = queued.get("run_id")
    if not isinstance(run_id, (str, int)) or not str(run_id).strip():
        raise RuntimeError("TinyFish không trả run_id hợp lệ khi phân tích sản phẩm.")
    run_url = "https://agent.tinyfish.ai/v1/runs/" + urllib.parse.quote(str(run_id).strip(), safe="")
    deadline = time.monotonic() + max(30, int(timeout_seconds))
    while time.monotonic() < deadline:
        response = client._request(run_url)
        status = str(response.get("status") or "").upper()
        if status == "COMPLETED":
            data = client._parse_result_data(response)
            if not client._page_read_succeeded(data.get("page_status")):
                raise RuntimeError(
                    "TinyFish không xác nhận đọc được trang sản phẩm: "
                    + str(data.get("page_status") or "không rõ")
                )
            return service.merge_agent_result(clean_url, data)
        if status in ("FAILED", "CANCELLED", "ERROR", "EXPIRED", "TIMED_OUT"):
            raise RuntimeError("TinyFish phân tích sản phẩm thất bại: " + client._error_message(response))
        time.sleep(3)
    raise RuntimeError("Quá thời gian chờ phân tích sản phẩm TinyFish; chưa gửi yêu cầu lặp để tránh phát sinh phí.")
