
"""TinyFish Agent REST client with detailed, safe diagnostics."""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
import urllib.parse
from typing import Any


BASE = "https://agent.tinyfish.ai/v1"

PRODUCT_SCHEMA = {
    "type": "object",
    "properties": {
        "page_status": {"type": "string"},
        "products": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "current_price": {"type": "string"},
                    "original_price": {"type": "string"},
                    "discount": {"type": "string"},
                    "url": {"type": "string"},
                },
                "required": ["name", "current_price", "url"],
            },
        },
    },
    "required": ["page_status", "products"],
}


class TinyFishError(RuntimeError):
    pass


def _json_preview(value: Any, limit: int = 1800) -> str:
    """Return a bounded diagnostic preview without exposing credentials."""
    try:
        text = json.dumps(value, ensure_ascii=False, default=str)
    except Exception:
        text = str(value)

    if len(text) > limit:
        return text[:limit] + "... [đã rút gọn]"
    return text


def _error_message(value: Any) -> str:
    if isinstance(value, dict):
        return str(
            value.get("message")
            or value.get("detail")
            or value.get("error")
            or _json_preview(value, 800)
        )
    return str(value or "Không có thông tin lỗi")


class TinyFishClient:
    def __init__(self, api_key: str, timeout: int = 45):
        if not api_key or not api_key.strip():
            raise ValueError("Chưa nhập TinyFish API key")

        self.api_key = api_key.strip()
        self.timeout = timeout

    def _request(
        self,
        url: str,
        method: str = "GET",
        payload: dict | None = None,
    ) -> dict:
        data = (
            json.dumps(payload).encode("utf-8")
            if payload is not None else None
        )

        req = urllib.request.Request(
            url,
            data=data,
            method=method,
            headers={
                "X-API-Key": self.api_key,
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
        )

        try:
            with urllib.request.urlopen(
                req, timeout=self.timeout
            ) as response:
                body = response.read().decode("utf-8", "replace")

                if not body:
                    return {}

                try:
                    result = json.loads(body)
                except json.JSONDecodeError as exc:
                    raise TinyFishError(
                        "TinyFish trả về nội dung không phải JSON: "
                        + body[:800]
                    ) from exc

                if not isinstance(result, dict):
                    raise TinyFishError(
                        "Phản hồi TinyFish không phải object JSON: "
                        + _json_preview(result)
                    )

                return result

        except urllib.error.HTTPError as exc:
            detail = exc.read().decode(
                "utf-8", "replace"
            )[:1000]

            if exc.code in (401, 403):
                raise TinyFishError(
                    f"TinyFish từ chối API key/quyền truy cập "
                    f"(HTTP {exc.code}). Kiểm tra key và quyền dịch vụ. "
                    f"Chi tiết: {detail}"
                ) from exc

            raise TinyFishError(
                f"TinyFish HTTP {exc.code}: {detail}"
            ) from exc

        except (urllib.error.URLError, TimeoutError) as exc:
            raise TinyFishError(
                f"Không kết nối được TinyFish: {exc}"
            ) from exc

    @staticmethod
    def _decode_result(value: Any) -> dict:
        if isinstance(value, str):
            try:
                value = json.loads(value)
            except json.JSONDecodeError as exc:
                raise TinyFishError(
                    "Trường result là chuỗi nhưng không phải JSON hợp lệ: "
                    + value[:1000]
                ) from exc

        if not isinstance(value, dict):
            raise TinyFishError(
                "Trường result không phải object JSON. Nhận được: "
                + _json_preview(value)
            )

        return value

    def test_connection(self) -> str:
        payload = {
            "url": "https://example.com",
            "goal": (
                "Read the page title only. Do not click, "
                "submit forms, or change anything."
            ),
            "output_schema": {
                "type": "object",
                "properties": {"title": {"type": "string"}},
                "required": ["title"],
            },
            "browser_profile": "lite",
        }

        result = self._request(
            BASE + "/automation/run",
            "POST",
            payload,
        )

        status = str(result.get("status", "")).upper()

        if status != "COMPLETED":
            raise TinyFishError(
                "Lượt kiểm tra API không hoàn tất. "
                f"Status: {status or 'không có'}. "
                f"Phản hồi: {_json_preview(result)}"
            )

        data = self._decode_result(result.get("result") or {})
        title = str(data.get("title", "")).strip()

        if not title:
            raise TinyFishError(
                "API đã nhận yêu cầu nhưng không trả tiêu đề trang thử. "
                f"Dữ liệu nhận được: {_json_preview(data)}"
            )

        return title

    def search_products(
        self,
        query: str,
        profile_id: str = "",
        max_products: int = 10,
    ) -> list[dict[str, Any]]:
        query = query.strip()

        if not query:
            raise ValueError(
                "Từ khóa tìm kiếm không được để trống"
            )

        max_products = max(1, min(int(max_products), 10))

        goal = (
            f"Mở trang tìm kiếm Lazada Việt Nam cho từ khóa {query!r}. "
            f"Chỉ đọc tối đa {max_products} sản phẩm đầu tiên; "
            "lấy tên, giá hiện tại, giá gốc nếu hiển thị, "
            "mức giảm nếu hiển thị và URL sản phẩm. "
            "Không mua hàng, không thêm giỏ, không gửi biểu mẫu. "
            "Nếu CAPTCHA, xác minh hoặc chặn truy cập thì dừng và "
            "ghi rõ trạng thái; không tìm cách vượt qua."
        )

        payload: dict[str, Any] = {
            "url": (
                "https://www.lazada.vn/catalog/?q="
                + urllib.parse.quote(query)
            ),
            "goal": goal,
            "output_schema": PRODUCT_SCHEMA,
            "browser_profile": "lite",
        }

        if profile_id.strip():
            payload.update({
                "use_profile": True,
                "profile_id": profile_id.strip(),
            })

        queued = self._request(
            BASE + "/automation/run-async",
            "POST",
            payload,
        )

        run_id = queued.get("run_id")

        if not run_id:
            raise TinyFishError(
                "TinyFish không trả run_id. "
                f"Phản hồi: {_json_preview(queued)}"
            )

        deadline = time.monotonic() + 240

        while time.monotonic() < deadline:
            result = self._request(
                BASE + "/runs/" + urllib.parse.quote(str(run_id), safe=""),
            )

            status = str(result.get("status", "")).upper()

            if status == "COMPLETED":
                data = self._decode_result(
                    result.get("result") or {}
                )

                page_status = str(
                    data.get("page_status", "")
                ).strip().lower()

                if page_status not in (
                    "success", "completed", "ok"
                ):
                    raise TinyFishError(
                        "TinyFish hoàn tất lượt chạy nhưng "
                        "không xác nhận đọc trang thành công.\n"
                        f"Run ID: {run_id}\n"
                        f"Page status: {page_status or 'không có'}\n"
                        f"Các trường nhận được: {list(data.keys())}\n"
                        f"Dữ liệu phản hồi: {_json_preview(data)}"
                    )

                products = data.get("products")

                if not isinstance(products, list):
                    raise TinyFishError(
                        "TinyFish không trả danh sách products dạng list.\n"
                        f"Dữ liệu phản hồi: {_json_preview(data)}"
                    )

                if not products:
                    raise TinyFishError(
                        "TinyFish đọc trang nhưng không tìm thấy sản phẩm.\n"
                        f"Run ID: {run_id}\n"
                        f"Dữ liệu phản hồi: {_json_preview(data)}"
                    )

                return products[:max_products]

            if status in ("FAILED", "CANCELLED"):
                error = _error_message(result.get("error"))

                raise TinyFishError(
                    f"Lượt quét TinyFish {status}.\n"
                    f"Run ID: {run_id}\n"
                    f"Nguyên nhân: {error}\n"
                    f"Phản hồi: {_json_preview(result)}"
                )

            time.sleep(3)

        raise TinyFishError(
            "Quá thời gian chờ TinyFish (240 giây).\n"
            f"Run ID: {run_id}\n"
            f"Trạng thái cuối chưa nhận được: {status or 'không rõ'}"
        )
