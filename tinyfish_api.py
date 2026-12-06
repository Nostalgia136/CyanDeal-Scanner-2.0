
"""TinyFish Agent REST client (official API); keeps credentials local."""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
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


class TinyFishClient:
    def __init__(self, api_key: str, timeout: int = 45):
        if not api_key or not api_key.strip():
            raise ValueError("Chưa nhập TinyFish API key")

        self.api_key = api_key.strip()
        self.timeout = timeout

    @staticmethod
    def _json_preview(data: Any, limit: int = 1800) -> str:
        try:
            value = json.dumps(
                data,
                ensure_ascii=False,
                default=str,
            )
        except Exception:
            value = str(data)

        if len(value) > limit:
            return value[:limit] + " ... [đã rút gọn]"

        return value

    @staticmethod
    def _error_message(result: dict) -> str:
        error = result.get("error")

        if isinstance(error, dict):
            return str(
                error.get("message")
                or error.get("detail")
                or error
            )

        if error:
            return str(error)

        return "không rõ lỗi"

    def _request(
        self,
        url: str,
        method: str = "GET",
        payload: dict | None = None,
    ) -> dict:
        data = (
            json.dumps(payload).encode("utf-8")
            if payload is not None
            else None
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
                req,
                timeout=self.timeout,
            ) as response:
                body = response.read().decode(
                    "utf-8",
                    "replace",
                )

                if not body:
                    return {}

                result = json.loads(body)

                if not isinstance(result, dict):
                    raise TinyFishError(
                        "TinyFish trả về dữ liệu JSON không đúng cấu trúc."
                    )

                return result

        except urllib.error.HTTPError as exc:
            detail = exc.read().decode(
                "utf-8",
                "replace",
            )[:1000]

            if exc.code in (401, 403):
                raise TinyFishError(
                    "TinyFish từ chối API key hoặc quyền truy cập "
                    f"(HTTP {exc.code}). Hãy kiểm tra key và gói dịch vụ."
                ) from exc

            raise TinyFishError(
                f"TinyFish HTTP {exc.code}: {detail}"
            ) from exc

        except (urllib.error.URLError, TimeoutError) as exc:
            raise TinyFishError(
                f"Không kết nối được TinyFish: {exc}"
            ) from exc

        except json.JSONDecodeError as exc:
            raise TinyFishError(
                "TinyFish trả về dữ liệu không phải JSON hợp lệ."
            ) from exc

    @staticmethod
    def _parse_result_data(result: dict) -> dict:
        data = result.get("result") or {}

        if isinstance(data, str):
            try:
                data = json.loads(data)
            except json.JSONDecodeError as exc:
                raise TinyFishError(
                    "Kết quả TinyFish không phải JSON hợp lệ: "
                    + data[:500]
                ) from exc

        if not isinstance(data, dict):
            raise TinyFishError(
                "Kết quả TinyFish không có cấu trúc object: "
                + str(type(data).__name__)
            )

        return data

    @staticmethod
    def _page_read_succeeded(page_status: Any) -> bool:
        """
        TinyFish có thể trả:
        - success
        - success - search results displayed...
        - completed
        - ok

        Chấp nhận trạng thái thành công có mô tả đi kèm.
        """
        if not isinstance(page_status, str):
            return False

        status = page_status.strip().lower()

        if not status:
            return False

        first_word = status.split(maxsplit=1)[0].strip(":-_")

        return first_word in {
            "success",
            "completed",
            "ok",
        }

    def test_connection(self) -> str:
        payload = {
            "url": "https://example.com",
            "goal": (
                "Read the page title only. Do not click, "
                "submit forms, or change anything."
            ),
            "output_schema": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                },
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
                "API đã phản hồi nhưng lượt kiểm tra không hoàn tất: "
                + self._error_message(result)
            )

        data = self._parse_result_data(result)
        title = str(data.get("title", "")).strip()

        if not title:
            raise TinyFishError(
                "API đã nhận yêu cầu nhưng không trả tiêu đề trang kiểm tra."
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

        max_products = max(1, min(int(max_products), 50))

        goal = (
            f"Mở trang tìm kiếm Lazada Việt Nam cho từ khóa {query!r}. "
            f"Chỉ đọc tối đa {max_products} sản phẩm đầu tiên; "
            "lấy tên, giá hiện tại, giá gốc nếu hiển thị, "
            "mức giảm nếu hiển thị và URL sản phẩm. "
            "Không mua hàng, không thêm giỏ, không gửi biểu mẫu. "
            "Nếu CAPTCHA, xác minh hoặc chặn truy cập thì dừng "
            "và mô tả trạng thái; không vượt qua."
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
                "TinyFish không trả run_id: "
                + self._json_preview(queued)
            )

        deadline = time.monotonic() + 240

        while time.monotonic() < deadline:
            result = self._request(
                BASE + "/runs/" + str(run_id)
            )

            status = str(
                result.get("status", "")
            ).upper()

            if status == "COMPLETED":
                data = self._parse_result_data(result)

                page_status = data.get("page_status", "")

                # FIX: chấp nhận "success - mô tả..." thay vì
                # chỉ chấp nhận đúng chuỗi "success".
                if not self._page_read_succeeded(page_status):
                    fields = list(data.keys())

                    raise TinyFishError(
                        "TinyFish hoàn tất lượt chạy nhưng không "
                        "xác nhận đọc trang thành công.\n"
                        f"Run ID: {run_id}\n"
                        f"Page status: {page_status or 'không rõ'}\n"
                        f"Các trường nhận được: {fields}\n"
                        "Dữ liệu phản hồi: "
                        + self._json_preview(data)
                    )

                products = data.get("products")

                if not isinstance(products, list):
                    raise TinyFishError(
                        "Lazada đã mở thành công nhưng TinyFish "
                        "không trả danh sách products.\n"
                        f"Run ID: {run_id}\n"
                        "Dữ liệu phản hồi: "
                        + self._json_preview(data)
                    )

                # Chỉ giữ các phần tử sản phẩm dạng object.
                valid_products = [
                    item
                    for item in products
                    if isinstance(item, dict)
                ]

                return valid_products[:max_products]

            if status in ("FAILED", "CANCELLED"):
                raise TinyFishError(
                    f"Lượt quét TinyFish {status}: "
                    + self._error_message(result)
                    + f"\nRun ID: {run_id}"
                )

            time.sleep(3)

        raise TinyFishError(
            "Quá thời gian chờ TinyFish (240 giây). "
            f"Run ID: {run_id}. Hãy thử lại sau."
        )
