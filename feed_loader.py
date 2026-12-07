"""Load product snapshots from authorized JSON or CSV exports."""
from __future__ import annotations
import csv
import json
from pathlib import Path
from price_engine import PriceItem

MARKETS = ("shopee", "lazada")


def _item(market: str, row: dict, index: int) -> PriceItem:
    try:
        raw_price = row["price"]
        if isinstance(raw_price, bool):
            raise ValueError("giá không được là boolean")
        price = int(str(raw_price).replace(",", "").replace(".", "").strip()) if isinstance(raw_price, str) else int(raw_price)
        item = PriceItem(
            market,
            str(row["product_id"]).strip(),
            str(row["title"]).strip(),
            str(row["url"]).strip(),
            price,
            str(row.get("sku_id", "") or "").strip(),
            str(row.get("variant_name", "") or "").strip(),
            str(row.get("image_url", "") or "").strip(),
            bool(row.get("sku_url_verified", False)),
        )
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"Dòng {index}: thiếu hoặc sai product_id/title/url/price ({exc})") from exc
    if not item.product_id or not item.title:
        raise ValueError(f"Dòng {index}: product_id và title không được để trống")
    if not item.url.startswith(("https://", "http://")):
        raise ValueError(f"Dòng {index}: URL phải bắt đầu bằng http:// hoặc https://")
    if item.price <= 0:
        raise ValueError(f"Dòng {index}: giá phải lớn hơn 0")
    return item


def load_feed(path: str | Path, marketplaces: list[str] | None = None) -> dict[str, list[PriceItem]]:
    """Return a validated snapshot, rejecting duplicate IDs within each market."""
    p = Path(path)
    selected = marketplaces or list(MARKETS)
    if p.suffix.lower() == ".csv":
        with p.open("r", encoding="utf-8-sig", newline="") as stream:
            rows = list(csv.DictReader(stream))
        data: dict[str, list[dict]] = {m: [] for m in selected}
        for row in rows:
            market = str(row.get("marketplace", "")).strip().lower()
            if market in data:
                data[market].append(row)
    else:
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError) as exc:
            raise ValueError(f"Không đọc được feed {p}: {exc}") from exc
        if not isinstance(data, dict):
            raise ValueError("Feed JSON phải là object")
    result: dict[str, list[PriceItem]] = {}
    for market in selected:
        rows = data.get(market, [])
        if not isinstance(rows, list):
            raise ValueError(f"Feed {market} phải là danh sách")
        items = [_item(market, row, i) for i, row in enumerate(rows, 1)]
        ids = [item.product_id for item in items]
        if len(ids) != len(set(ids)):
            raise ValueError(f"Feed {market} có product_id bị trùng trong cùng một lượt quét")
        result[market] = items
    return result
