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


def _valid_url(value: object) -> bool:
    text = str(value or "").strip()
    parsed = urlparse(text)
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def _sku_url_is_verified(url: str, sku_id: str) -> bool:
    if not sku_id or not _valid_url(url):
        return False
    parsed = urlparse(url)
    return bool(
        re.search(r"-s" + re.escape(sku_id) + r"(?:\.html|$)", parsed.path, re.I)
        or re.search(r"(?:skuId|sku_id)=" + re.escape(sku_id) + r"(?:&|$)", parsed.query, re.I)
    )


def convert_result(source: dict, marketplace: str = "lazada") -> dict:
    """Flatten products into independent SKU rows while retaining product-level fallback."""
    market = marketplace.strip().lower()
    if market not in {"lazada", "shopee"}:
        raise ValueError("marketplace chỉ nhận lazada hoặc shopee")

    products = source.get("products")
    if products is None and source.get("product_name"):
        products = [{
            "name": source.get("product_name"),
            "current_price": source.get("current_price"),
            "url": source.get("url") or source.get("product_url"),
            "image_url": source.get("image_url"),
        }]
    if not isinstance(products, list):
        raise ValueError("JSON TinyFish cần có danh sách 'products' hoặc một 'product_name'")

    rows, skipped = [], []
    seen = set()

    for index, product in enumerate(products, 1):
        try:
            title = str(product.get("name") or product.get("product_name") or "").strip()
            url = str(product.get("url") or product.get("product_url") or "").strip()
            product_id = str(product.get("product_id") or product_id_from_url(url))
            if not title:
                raise ValueError("thiếu tên sản phẩm")
            if not _valid_url(url):
                raise ValueError("thiếu URL hợp lệ")

            variants = product.get("variants")
            valid_variants = [v for v in variants if isinstance(v, dict)] if isinstance(variants, list) else []
            candidates = valid_variants or [{
                "current_price": product.get("current_price") or product.get("price"),
                "variant_name": "Giá hiển thị chung - chưa xác định SKU",
                "image_url": product.get("image_url") or product.get("image"),
                "variant_url": "",
                "sku_id": "",
            }]

            for variant_index, variant in enumerate(candidates, 1):
                raw_price = variant.get("current_price") or variant.get("price")
                price = parse_vnd(raw_price)
                sku_id = str(variant.get("sku_id") or variant.get("skuId") or variant.get("variant_id") or "").strip()
                variant_name = str(
                    variant.get("variant_name") or variant.get("name")
                    or variant.get("label") or variant.get("attributes") or
                    ("SKU " + sku_id if sku_id else "Phiên bản " + str(variant_index))
                ).strip()
                variant_url = str(variant.get("variant_url") or variant.get("url") or "").strip()
                candidate_url = variant_url or url
                verified = _sku_url_is_verified(candidate_url, sku_id)
                final_url = candidate_url if verified else url
                variant_key = re.sub(r"[^a-z0-9]+", "-", variant_name.lower()).strip("-")[:72]
                if sku_id:
                    row_id = f"{product_id}:{sku_id}"
                elif valid_variants:
                    row_id = f"{product_id}:variant:{variant_key or variant_index}"
                else:
                    row_id = product_id
                if row_id in seen:
                    continue
                seen.add(row_id)
                image_url = str(variant.get("image_url") or product.get("image_url") or product.get("image") or "").strip()
                if image_url and not _valid_url(image_url):
                    image_url = ""
                rows.append({
                    "product_id": row_id,
                    "item_id": product_id,
                    "sku_id": sku_id,
                    "variant_name": variant_name,
                    "sku_url_verified": verified,
                    "title": title,
                    "url": final_url,
                    "price": price,
                    "image_url": image_url,
                })
        except (ValueError, TypeError, AttributeError) as exc:
            skipped.append(f"Sản phẩm {index}: {exc}")

    if not rows:
        detail = "; ".join(skipped[:3])
        raise ValueError("Không có sản phẩm/SKU hợp lệ để nhập. " + detail)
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
