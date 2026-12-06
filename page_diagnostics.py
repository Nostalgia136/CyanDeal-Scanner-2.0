"""Conservative HTML page classification for CyanDeal Scanner 2.0.

This module does not solve or bypass verification. It distinguishes a normal
product page from explicit access/verification/error pages so the scanner
cannot report a false 'verification passed' result.
"""
from __future__ import annotations

from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
import re


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        if data.strip():
            self.parts.append(data.strip())


@dataclass(frozen=True)
class PageDiagnosis:
    status: str
    reason: str
    retryable: bool
    user_action_required: bool


def _visible_text(html: str) -> str:
    parser = _TextExtractor()
    try:
        parser.feed(html)
        parser.close()
        return re.sub(r"\s+", " ", " ".join(parser.parts)).strip().lower()
    except Exception:
        return re.sub(r"\s+", " ", re.sub(r"<[^>]*>", " ", html)).strip().lower()


def diagnose_html(html: str, url: str = "") -> PageDiagnosis:
    """Classify page state using explicit failure markers before product checks."""
    text = _visible_text(html)
    url_l = url.lower()

    # Explicit error page must win over generic words such as 'product' in scripts.
    if "page unavailable" in text or "sorry, something went wrong" in text:
        return PageDiagnosis("blocked_or_unavailable", "Shopee trả về trang Page Unavailable", True, True)

    if "/verify/traffic/" in url_l or "verify/traffic/error" in text:
        return PageDiagnosis("verification_or_traffic_block", "Trang đang ở luồng xác minh/lỗi lưu lượng", True, True)

    verify_markers = ("verify you are human", "xác minh bạn không phải", "kéo thanh", "captcha")
    if any(marker in text for marker in verify_markers):
        return PageDiagnosis("verification_required", "Trang yêu cầu xác minh", True, True)

    login_markers = ("đăng nhập", "log in", "login to continue")
    if any(marker in text for marker in login_markers):
        return PageDiagnosis("login_required", "Trang yêu cầu đăng nhập", True, True)

    # Do not count words inside scripts/styles as products. A product page must
    # have recognizable product links in actual markup, not generic JS bundles.
    product_link_count = len(re.findall(
        r'href=["\'][^"\']*/products/[^"\']+["\']', html, flags=re.I
    ))
    if product_link_count:
        return PageDiagnosis("product_results", f"Tìm thấy {product_link_count} liên kết sản phẩm", False, False)

    if not text:
        return PageDiagnosis("empty_or_unreadable", "Trang không có nội dung văn bản", True, True)

    return PageDiagnosis("unknown", "Chưa đủ dấu hiệu để kết luận trạng thái trang", True, True)


def diagnose_file(path: str | Path, url: str = "") -> PageDiagnosis:
    return diagnose_html(Path(path).read_text(encoding="utf-8", errors="replace"), url)
