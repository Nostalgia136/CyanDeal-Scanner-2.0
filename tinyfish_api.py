
"""TinyFish Agent REST client (official API); keeps credentials local."""
from __future__ import annotations

import json
import re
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


class TinyFishInsufficientBalance(TinyFishError):
    """Raised when TinyFish refuses a run because the wallet has no funds."""


def _is_insufficient_balance(value: Any) -> bool:
    if isinstance(value, (dict, list)):
        text = json.dumps(value, ensure_ascii=False, default=str).lower()
    else:
        text = str(value or "").lower()
    markers = (
        "insufficient balance",
        "insufficient funds",
        "insufficient credit",
        "not enough credits",
        "not enough funds",
        "no credits",
        "not enough balance",
        "balance too low",
        "wallet is empty",
        "wallet balance",
        "credits exhausted",
        "credit balance",
        "payment required",
        "billing balance",
        "out of credits",
        "no available funds",
    )
    return any(marker in text for marker in markers)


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

            if exc.code == 402 or _is_insufficient_balance(detail):
                raise TinyFishInsufficientBalance(
                    "Ví TinyFish không đủ số dư hoặc tài khoản không còn credits. "
                    "Đã khóa quét TinyFish để tránh phát sinh thêm phí. "
                    f"Chi tiết: {detail}"
                ) from exc

            if exc.code in (401, 403):
                raise TinyFishError(
                    "TinyFish từ chối API key/quyền truy cập "
                    f"(HTTP {exc.code}). Kiểm tra key và gói dịch vụ."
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
                    "Kết quả TinyFish không đúng định dạng JSON."
                ) from exc

        if not isinstance(data, dict):
            raise TinyFishError(
                "Kết quả TinyFish không có cấu trúc object."
            )

        return data

    @staticmethod
    def _page_read_succeeded(page_status: Any) -> bool:
        if not isinstance(page_status, str):
            return False

        status = page_status.strip().lower()

        # Loại bỏ thẻ HTML/XML nếu TinyFish trả về kèm định dạng.
        status = re.sub(r"<[^>]*>", " ", status)

        # Chuẩn hóa khoảng trắng và ký hiệu thừa.
        status = status.replace(">>", " ")
        status = " ".join(status.split()).strip()

        if not status:
            return False

        # Những dấu hiệu thất bại rõ ràng phải được ưu tiên.
        failure_phrases = (
            "captcha detected",
            "captcha required",
            "verification required",
            "access denied",
            "access blocked",
            "blocked by",
            "unable to access",
            "could not access",
            "failed to load",
            "failed to read",
            "page did not load",
            "page unavailable",
            "something went wrong",
            "unable to load",
            "could not load",
            "unable to read",
            "could not read",
            "not accessible",
            "access was blocked",
        )

        if any(phrase in status for phrase in failure_phrases):
            return False

        # Chấp nhận các cách TinyFish diễn đạt thành công.
        success_phrases = (
            "loaded successfully",
            "load successfully",
            "loaded without captcha",
            "loaded without blocking",
            "page loaded",
            "page opened successfully",
            "successfully loaded",
            "successfully opened",
            "search results displayed",
            "read successfully",
            "successfully read",
            "no captcha",
            "no access block",
            "no blocking",
        )

        if any(phrase in status for phrase in success_phrases):
            return True

        # Hỗ trợ các định dạng trạng thái ngắn trước đây.
        first_word = status.split(maxsplit=1)[0]
        first_word = first_word.strip(" :-_\t\r\n>")

        return first_word in {
            "success",
            "successful",
            "completed",
            "ok",
        }

    @staticmethod
    def _error_message(result: dict) -> str:
        error = result.get("error")

        if isinstance(error, dict):
            return str(
                error.get("message")
                or error.get("detail")
                or error
            )

        return str(error or "không rõ lỗi")

    @staticmethod
    def _preview(data: Any, limit: int = 1800) -> str:
        try:
            result = json.dumps(
                data,
                ensure_ascii=False,
                default=str,
            )
        except Exception:
            result = str(data)

        if len(result) > limit:
            return result[:limit] + " ... [đã rút gọn]"

        return result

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
            "và báo trạng thái; không vượt qua."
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

        if _is_insufficient_balance(queued):
            raise TinyFishInsufficientBalance(
                "Ví TinyFish không đủ số dư/credits. Đã khóa quét TinyFish "
                "để tránh phát sinh thêm phí. Chi tiết: " + self._preview(queued)
            )

        run_id = queued.get("run_id")

        if (
            isinstance(run_id, bool)
            or not isinstance(run_id, (str, int))
            or not str(run_id).strip()
        ):
            raise TinyFishError(
                "TinyFish không trả run_id hợp lệ: "
                + self._preview(queued)
            )

        run_id = str(run_id).strip()
        run_url = BASE + "/runs/" + urllib.parse.quote(run_id, safe="")

        deadline = time.monotonic() + 240

        while time.monotonic() < deadline:
            result = self._request(run_url)

            status = str(
                result.get("status", "")
            ).upper()

            if status == "COMPLETED":
                data = self._parse_result_data(result)
                if (
                    _is_insufficient_balance(data.get("page_status"))
                    or _is_insufficient_balance(data.get("error"))
                ):
                    raise TinyFishInsufficientBalance(
                        "Ví TinyFish không đủ số dư/credits. Đã khóa quét TinyFish. "
                        + self._preview(data)
                    )
                page_status = data.get("page_status", "")

                if not self._page_read_succeeded(page_status):
                    raise TinyFishError(
                        "TinyFish hoàn tất lượt chạy nhưng không "
                        "xác nhận đọc trang thành công.\n"
                        f"Run ID: {run_id}\n"
                        f"Page status: {page_status or 'không rõ'}\n"
                        f"Các trường nhận được: {list(data.keys())}\n"
                        "Dữ liệu phản hồi: "
                        + self._preview(data)
                    )

                products = data.get("products")

                if not isinstance(products, list):
                    raise TinyFishError(
                        "Lazada đã mở thành công nhưng TinyFish "
                        "không trả danh sách sản phẩm.\n"
                        f"Run ID: {run_id}\n"
                        "Dữ liệu phản hồi: "
                        + self._preview(data)
                    )

                return [
                    item
                    for item in products
                    if isinstance(item, dict)
                ][:max_products]

            if status in ("FAILED", "CANCELLED", "ERROR", "EXPIRED", "TIMED_OUT"):
                error_message = self._error_message(result)
                if _is_insufficient_balance(error_message):
                    raise TinyFishInsufficientBalance(
                        "Ví TinyFish không đủ số dư/credits. Đã khóa quét TinyFish. "
                        + error_message + f"\nRun ID: {run_id}"
                    )
                raise TinyFishError(
                    f"Lượt quét TinyFish {status}: "
                    + error_message
                    + f"\nRun ID: {run_id}"
                )

            time.sleep(3)

        raise TinyFishError(
            "Quá thời gian chờ TinyFish (240 giây). "
            f"Run ID: {run_id}. Hãy thử lại sau."
        )


    def search_category_products(
        self,
        category_name: str,
        query: str,
        profile_id: str = "",
        max_products: int = 5,
    ) -> list[dict[str, Any]]:
        """Search one rotating category and inspect visible product SKU variants.

        The agent is asked to inspect a small bounded set of product detail pages.
        It must return a variant-specific URL only when the page exposes one.
        """
        category_name = str(category_name).strip()
        query = str(query).strip()
        if not category_name or not query:
            raise ValueError("Danh mục và cụm tìm kiếm không được để trống")

        max_products = max(1, min(int(max_products), 8))
        schema = {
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
                            "url": {"type": "string"},
                            "product_id": {"type": "string"},
                            "image_url": {"type": "string"},
                            "variants": {
                                "type": "array",
                                "items": {
                                    "type": "object",
                                    "properties": {
                                        "sku_id": {"type": "string"},
                                        "variant_name": {"type": "string"},
                                        "current_price": {"type": "string"},
                                        "image_url": {"type": "string"},
                                        "variant_url": {"type": "string"},
                                        "in_stock": {"type": "string"},
                                    },
                                    "required": ["variant_name", "current_price"],
                                },
                            },
                        },
                        "required": ["name", "current_price", "url"],
                    },
                },
            },
            "required": ["page_status", "products"],
        }

        goal = (
            f"Mục tiêu: tìm sản phẩm thuộc phạm vi {category_name!r} "
            f"trên Lazada Việt Nam bằng cụm tìm kiếm {query!r}. "
            f"Lấy tối đa {max_products} sản phẩm đầu tiên từ kết quả tìm kiếm. "
            "Ưu tiên sản phẩm khớp trực tiếp với từ khóa; cũng chấp nhận sản phẩm "
            "cùng thương hiệu, dòng hoặc loại có liên quan rõ ràng. Không lấy "
            "sản phẩm không liên quan chỉ vì tình cờ chứa một phần từ khóa. "
            "Với từng sản phẩm, mở trang chi tiết nếu trang cho phép và đọc "
            "TẤT CẢ mã phân loại/SKU đang hiển thị (màu sắc, dung lượng, "
            "RAM/ROM, kích thước, cấu hình hoặc phiên bản). Trả từng SKU "
            "riêng trong variants, gồm sku_id nếu trang hiển thị, tên lựa chọn, "
            "giá hiện tại đúng SKU, ảnh đúng SKU nếu có, tình trạng còn hàng "
            "nếu hiển thị và variant_url chỉ khi website thực sự cung cấp "
            "đường dẫn mở đúng SKU. Không tự suy đoán SKU ID hoặc tự chế URL. "
            "Nếu không đọc được biến thể thì để variants rỗng, không bịa. "
            "Giữ URL sản phẩm gốc. Chỉ đọc dữ liệu công khai; không đăng nhập, "
            "không mua hàng, không thêm giỏ, không gửi biểu mẫu. Nếu gặp CAPTCHA, "
            "xác minh hoặc chặn truy cập thì dừng, báo trạng thái và không vượt qua."
        )
        payload: dict[str, Any] = {
            "url": "https://www.lazada.vn/catalog/?q=" + urllib.parse.quote(query),
            "goal": goal,
            "output_schema": schema,
            "browser_profile": "lite",
        }
        if profile_id.strip():
            payload.update({"use_profile": True, "profile_id": profile_id.strip()})

        queued = self._request(BASE + "/automation/run-async", "POST", payload)
        if _is_insufficient_balance(queued):
            raise TinyFishInsufficientBalance(
                "Ví TinyFish không đủ số dư/credits. Đã khóa quét TinyFish "
                "để tránh phát sinh thêm phí. Chi tiết: " + self._preview(queued)
            )
        run_id = queued.get("run_id")
        if isinstance(run_id, bool) or not isinstance(run_id, (str, int)) or not str(run_id).strip():
            raise TinyFishError("TinyFish không trả run_id hợp lệ: " + self._preview(queued))

        run_id = str(run_id).strip()
        run_url = BASE + "/runs/" + urllib.parse.quote(run_id, safe="")
        deadline = time.monotonic() + 240

        while time.monotonic() < deadline:
            result = self._request(run_url)
            status = str(result.get("status", "")).upper()
            if status == "COMPLETED":
                data = self._parse_result_data(result)
                if (
                    _is_insufficient_balance(data.get("page_status"))
                    or _is_insufficient_balance(data.get("error"))
                ):
                    raise TinyFishInsufficientBalance(
                        "Ví TinyFish không đủ số dư/credits. Đã khóa quét TinyFish. "
                        + self._preview(data)
                    )
                page_status = data.get("page_status", "")
                if not self._page_read_succeeded(page_status):
                    raise TinyFishError(
                        "TinyFish không xác nhận đọc danh mục thành công. "
                        f"Run ID: {run_id}; trạng thái: {page_status or 'không rõ'}; "
                        "Dữ liệu: " + self._preview(data)
                    )
                products = data.get("products")
                if not isinstance(products, list):
                    raise TinyFishError("TinyFish không trả danh sách sản phẩm hợp lệ.")
                return [item for item in products if isinstance(item, dict)][:max_products]

            if status in ("FAILED", "CANCELLED", "ERROR", "EXPIRED", "TIMED_OUT"):
                error_message = self._error_message(result)
                if _is_insufficient_balance(error_message):
                    raise TinyFishInsufficientBalance(
                        "Ví TinyFish không đủ số dư/credits. Đã khóa quét TinyFish. "
                        + error_message + f"\nRun ID: {run_id}"
                    )
                raise TinyFishError(
                    f"Lượt quét danh mục TinyFish {status}: "
                    + error_message + f"\nRun ID: {run_id}"
                )
            time.sleep(3)

        raise TinyFishError(
            "Quá thời gian chờ TinyFish (240 giây). "
            f"Run ID: {run_id}. Hãy thử lại sau."
        )
