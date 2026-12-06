"""TinyFish Agent REST client (official API); keeps credentials local."""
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
        "products": {"type": "array", "items": {"type": "object", "properties": {
            "name": {"type": "string"}, "current_price": {"type": "string"},
            "original_price": {"type": "string"}, "discount": {"type": "string"},
            "url": {"type": "string"}
        }, "required": ["name", "current_price", "url"]}}
    }, "required": ["page_status", "products"]
}

class TinyFishError(RuntimeError):
    pass

class TinyFishClient:
    def __init__(self, api_key: str, timeout: int = 45):
        if not api_key or not api_key.strip():
            raise ValueError("Chưa nhập TinyFish API key")
        self.api_key = api_key.strip()
        self.timeout = timeout

    def _request(self, url: str, method: str = "GET", payload: dict | None = None) -> dict:
        data = json.dumps(payload).encode() if payload is not None else None
        req = urllib.request.Request(url, data=data, method=method, headers={
            "X-API-Key": self.api_key, "Content-Type": "application/json", "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as response:
                body = response.read().decode("utf-8", "replace")
                return json.loads(body) if body else {}
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:500]
            if exc.code in (401, 403):
                raise TinyFishError("TinyFish từ chối API key/quyền truy cập (401/403). Kiểm tra key và gói dịch vụ.") from exc
            raise TinyFishError(f"TinyFish HTTP {exc.code}: {detail}") from exc
        except (urllib.error.URLError, TimeoutError) as exc:
            raise TinyFishError(f"Không kết nối được TinyFish: {exc}") from exc
        except json.JSONDecodeError as exc:
            raise TinyFishError("TinyFish trả về dữ liệu không phải JSON hợp lệ") from exc

    def test_connection(self) -> str:
        """Validate API credentials with a tiny, read-only public-page run."""
        payload = {
            "url": "https://example.com",
            "goal": "Read the page title only. Do not click, submit forms, or change anything.",
            "output_schema": {"type": "object", "properties": {"title": {"type": "string"}}, "required": ["title"]},
            "browser_profile": "lite",
        }
        result = self._request(BASE + "/automation/run", "POST", payload)
        status = str(result.get("status", "")).upper()
        if status != "COMPLETED":
            error = (result.get("error") or {}).get("message", "không rõ lỗi")
            raise TinyFishError(f"API đã phản hồi nhưng lượt kiểm tra không hoàn tất: {error}")
        data = result.get("result") or {}
        if isinstance(data, str):
            try:
                data = json.loads(data)
            except json.JSONDecodeError:
                data = {"title": data}
        title = str(data.get("title", "")).strip()
        if not title:
            raise TinyFishError("API đã nhận yêu cầu nhưng không trả tiêu đề trang kiểm tra")
        return title

    def search_products(self, query: str, profile_id: str = "", max_products: int = 10) -> list[dict[str, Any]]:
        query = query.strip()
        if not query:
            raise ValueError("Từ khóa tìm kiếm không được để trống")
        goal = (f"Mở trang tìm kiếm Lazada Việt Nam cho từ khóa {query!r}. "
                f"Chỉ đọc tối đa {max_products} sản phẩm đầu tiên; lấy tên, giá hiện tại, giá gốc nếu hiển thị, "
                "mức giảm nếu hiển thị và URL sản phẩm. Không mua hàng, không thêm giỏ, không gửi biểu mẫu. "
                "Nếu CAPTCHA, xác minh hoặc chặn truy cập thì dừng và đặt page_status tương ứng; không vượt qua.")
        payload: dict[str, Any] = {"url": "https://www.lazada.vn/catalog/?q=" + urllib.parse.quote(query),
                                   "goal": goal, "output_schema": PRODUCT_SCHEMA, "browser_profile": "lite"}
        if profile_id.strip():
            payload.update({"use_profile": True, "profile_id": profile_id.strip()})
        queued = self._request(BASE + "/automation/run-async", "POST", payload)
        run_id = queued.get("run_id")
        if not run_id:
            raise TinyFishError(f"TinyFish không trả run_id: {queued}")
        deadline = time.monotonic() + 240
        while time.monotonic() < deadline:
            result = self._request(BASE + "/runs/" + str(run_id))
            status = str(result.get("status", "")).upper()
            if status == "COMPLETED":
                data = result.get("result") or {}
                if isinstance(data, str):
                    try: data = json.loads(data)
                    except json.JSONDecodeError: raise TinyFishError("Kết quả TinyFish không đúng định dạng sản phẩm")
                page_status = str(data.get("page_status", "")).lower()
                if page_status not in ("success", "completed", "ok"):
                    raise TinyFishError("Trang Lazada không đọc được hoặc đang yêu cầu xác minh: " + str(data.get("page_status", "không rõ trạng thái")))
                products = data.get("products")
                if not isinstance(products, list):
                    raise TinyFishError("TinyFish không trả danh sách sản phẩm")
                return products[:max_products]
            if status in ("FAILED", "CANCELLED"):
                raise TinyFishError("Lượt quét TinyFish " + status + ": " + str((result.get("error") or {}).get("message", "không rõ lỗi")))
            time.sleep(3)
        raise TinyFishError("Quá thời gian chờ TinyFish; hãy thử lại sau.")
