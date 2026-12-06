"""Convert a TinyFish product-search result JSON into CyanDeal's feed format.

This is an import bridge, not a direct TinyFish API client. Save/export the
structured TinyFish result as JSON, then run this converter locally.
"""
from __future__ import annotations
import argparse
import json
import re
from pathlib import Path
from urllib.parse import urlparse


def parse_vnd(value: object) -> int:
    """Parse common TinyFish/Lazada VND strings such as '₫ 59,160'."""
    if isinstance(value, bool) or value is None:
        raise ValueError("giá trống hoặc không hợp lệ")
    if isinstance(value, (int, float)):
        amount = int(value)
    else:
        digits = re.sub(r"[^0-9]", "", str(value))
        if not digits:
            raise ValueError(f"không tìm thấy số trong giá: {value!r}")
        amount = int(digits)
    if amount <= 0:
        raise ValueError("giá phải lớn hơn 0")
    return amount


def product_id_from_url(url: str) -> str:
    parsed = urlparse(url)
    match = re.search(r"(?:pdp-)?i(\d+)", parsed.path)
    if match:
        return match.group(1)
    raise ValueError(f"không lấy được mã sản phẩm từ URL: {url}")


def convert_result(source: dict, marketplace: str = "lazada") -> dict:
    """Accept either {products:[...]} or a single {product_name,...} result."""
    market = marketplace.strip().lower()
    if market not in {"lazada", "shopee"}:
        raise ValueError("marketplace chỉ nhận lazada hoặc shopee")

    products = source.get("products")
    if products is None and source.get("product_name"):
        products = [{
            "name": source.get("product_name"),
            "current_price": source.get("current_price"),
            "url": source.get("url") or source.get("product_url"),
        }]
    if not isinstance(products, list):
        raise ValueError("JSON TinyFish cần có danh sách 'products' hoặc một 'product_name'")

    rows, skipped = [], []
    seen = set()
    for index, product in enumerate(products, 1):
        try:
            title = str(product.get("name") or product.get("product_name") or "").strip()
            url = str(product.get("url") or product.get("product_url") or "").strip()
            raw_price = product.get("current_price") or product.get("price")
            if not title:
                raise ValueError("thiếu tên sản phẩm")
            if not url.startswith(("https://", "http://")):
                raise ValueError("thiếu URL hợp lệ")
            pid = str(product.get("product_id") or product_id_from_url(url))
            price = parse_vnd(raw_price)
            if pid in seen:
                continue
            seen.add(pid)
            rows.append({"product_id": pid, "title": title, "url": url, "price": price})
        except (ValueError, TypeError, AttributeError) as exc:
            skipped.append(f"Sản phẩm {index}: {exc}")

    if not rows:
        detail = "; ".join(skipped[:3])
        raise ValueError("Không có sản phẩm hợp lệ để nhập. " + detail)
    return {market: rows, "_import_info": {"imported": len(rows), "skipped": skipped}}


def main() -> int:
    parser = argparse.ArgumentParser(description="Chuyển kết quả TinyFish thành feed CyanDeal")
    parser.add_argument("input", help="File JSON kết quả TinyFish")
    parser.add_argument("--market", choices=["lazada", "shopee"], default="lazada")
    parser.add_argument("--output", default="products_tinyfish.json")
    args = parser.parse_args()
    source = json.loads(Path(args.input).read_text(encoding="utf-8"))
    result = convert_result(source, args.market)
    Path(args.output).write_text(json.dumps({args.market: result[args.market]}, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"Đã nhập {len(result[args.market])} sản phẩm vào {args.output}")
    for warning in result["_import_info"]["skipped"]:
        print("Bỏ qua:", warning)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
