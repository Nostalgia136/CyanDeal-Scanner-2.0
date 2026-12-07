
"""CyanDeal Scanner 2.0: controlled-feed runner and scheduled service."""
from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from pathlib import Path
from typing import Callable

from config_store import load_config, save_config
from price_engine import PriceEngine, PriceItem
from marketplace_runner import run_marketplaces
from telegram_sender import send_message
from feed_loader import load_feed
from secret_store import load_secret, save_secret, default_secret_path
from app_paths import user_data_dir

LOG = logging.getLogger("cyandeal")


def _feed(path: Path, market: str) -> Callable[[], list[PriceItem]]:
    def collect() -> list[PriceItem]:
        return load_feed(path, [market]).get(market, [])
    return collect


def _run_once(cfg: dict, base: Path, feed: Path | None, engine: PriceEngine) -> int:
    if feed is None:
        LOG.error("Chưa có nguồn dữ liệu sản phẩm. Hãy cấu hình nguồn feed/API được cấp quyền.")
        return 2

    collectors = {
        m: _feed(feed, m)
        for m in cfg.get("marketplaces", ["shopee", "lazada"])
    }

    results, alerts = run_marketplaces(
        collectors,
        engine,
        min_drop_ratio=float(cfg["deep_ratio"]),
        cooldown_hours=float(cfg["cooldown_hours"]),
        max_alerts=int(cfg["max_alert_per_scan"]),
        min_price=int(cfg["min_price"]),
        error_ratio=float(cfg.get("error_ratio", 0.8)),
    )

    failed = 0

    for r in results:
        line = f"{r.marketplace}: {r.status}; sản phẩm={r.products_seen}; cảnh báo={r.alerts}"

        if r.error:
            failed += 1
            LOG.error("%s; lỗi=%s", line, r.error)
        else:
            LOG.info(line)

    for a in alerts:
        kind = (
            "⚠️ NGHI VẤN LỖI GIÁ"
            if a.get("alert_type") == "price_error_suspected"
            else "🔥 GIẢM SÂU"
        )

        msg = (
            f"{kind}\n"
            f"{a['title']}\n"
            f"{a['old_price']:,} → {a['price']:,} "
            f"({a['drop_ratio']:.0%})\n"
            f"{a['url']}"
        )

        LOG.info("Cảnh báo: %s", msg.replace("\n", " | "))

        if cfg.get("bot_token") and cfg.get("chat_id"):
            try:
                send_message(
                    cfg["bot_token"],
                    cfg["chat_id"],
                    msg,
                    url=a.get("url", ""),
                )
                engine.mark_alert_sent(a)
            except Exception as exc:
                LOG.error("Gửi Telegram thất bại: %s", exc)
                failed += 1

    return 1 if failed else 0


def main() -> int:
    ap = argparse.ArgumentParser(description="CyanDeal Scanner 2.0")
    ap.add_argument("--config", help="Đường dẫn config.json (mặc định cạnh chương trình)")
    ap.add_argument("--feed", help="JSON feed từ nguồn dữ liệu được cấp quyền")
    ap.add_argument("--once", action="store_true", help="Chỉ quét một lần (mặc định nếu có --feed)")
    ap.add_argument("--test-telegram", action="store_true")
    ap.add_argument("--diagnose-html", help="Phân loại file HTML đã lưu, không truy cập sàn")
    args = ap.parse_args()

    app_dir = (
        Path(sys.executable).resolve().parent
        if getattr(sys, "frozen", False)
        else Path(__file__).resolve().parent
    )

    base = user_data_dir()
    config_path = Path(args.config).resolve() if args.config else base / "config.json"

    if args.config:
        base = config_path.parent

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        handlers=[
            logging.StreamHandler(sys.stdout),
            logging.FileHandler(base / "cyandeal.log", encoding="utf-8"),
        ],
    )

    try:
        cfg = load_config(config_path)

        # Migrate any legacy plaintext Telegram token, then load it from DPAPI.
        telegram_secret_path = (
            default_secret_path().parent / "telegram_bot_token.dpapi"
        )

        legacy_token = str(cfg.get("bot_token", "") or "")

        if legacy_token and not telegram_secret_path.exists():
            save_secret(legacy_token, telegram_secret_path)

        cfg["bot_token"] = (
            load_secret(telegram_secret_path) or legacy_token
        )

        # Persist version migration without changing existing user settings.
        if config_path.exists():
            save_config(cfg, config_path)

        if args.diagnose_html:
            from page_diagnostics import diagnose_file

            result = diagnose_file(args.diagnose_html)

            print(
                f"{result.status}: {result.reason}; "
                f"cần thao tác người dùng={result.user_action_required}"
            )

            return 0

        if args.test_telegram:
            send_message(
                cfg.get("bot_token", ""),
                cfg.get("chat_id", ""),
                "CyanDeal Scanner 2.0: kết nối Telegram thành công.",
            )

            print("Đã gửi tin nhắn kiểm tra Telegram.")
            return 0

        feed = Path(args.feed).resolve() if args.feed else None
        engine = PriceEngine(base / "history.db")

        if feed is None:
            LOG.warning(
                "Chế độ chờ: chưa tích hợp nguồn sản phẩm trực tiếp. "
                "Không tự vượt CAPTCHA/trang chặn."
            )
            return 2

        while True:
            code = _run_once(cfg, base, feed, engine)

            if args.once:
                return code

            delay = max(1, int(cfg.get("interval_min", 15))) * 60

            LOG.info(
                "Hoàn tất lượt quét; nghỉ %s phút.",
                delay // 60,
            )

            time.sleep(delay)

    except KeyboardInterrupt:
        LOG.info("Đã dừng theo yêu cầu người dùng.")
        return 130

    except Exception as exc:
        LOG.exception("Không thể khởi động: %s", exc)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
