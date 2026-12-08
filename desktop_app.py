
"""CyanDeal Scanner 2.0 - Vietnamese desktop control panel."""
from __future__ import annotations

import json
import re
import threading
import sys
import time
import webbrowser
from pathlib import Path
from urllib.parse import urlparse

import tkinter as tk
from tkinter import ttk, filedialog, messagebox, simpledialog

from config_store import load_config, save_config
from feed_loader import load_feed
from marketplace_runner import run_marketplaces
from price_engine import PriceEngine
from telegram_sender import send_message, send_photo
from tinyfish_import import convert_result
from tinyfish_api import TinyFishClient, TinyFishInsufficientBalance
from tinyfish_guard import TinyFishGuard
from category_scanner import (
    CategoryScanner,
    PriorityKeywordScanner,
    parse_priority_keywords,
)
from telegram_channel_watcher import (
    ChannelPost,
    TelegramChannelWatcher,
    voucher_filter_self_test,
)
from secret_store import load_secret, save_secret, default_secret_path
from app_paths import user_data_dir
from product_intelligence import ProductIntelligence, analyze_with_tinyfish, format_analysis
from telegram_product_bot import TelegramProductLinkBot


TELEGRAM_POLL_INTERVAL_SECONDS = 30


APP_DIR = (
    Path(sys.executable).resolve().parent
    if getattr(sys, "frozen", False)
    else Path(__file__).resolve().parent
)
DATA_DIR = user_data_dir()


def validate_start_mode(
    config: dict, feed_path: str | Path, tinyfish_disabled: bool = False
) -> str:
    if not config.get("bot_token") or not config.get("chat_id"):
        raise ValueError(
            "Cần cấu hình Bot Token và Chat ID Telegram trước khi theo dõi."
        )

    if tinyfish_disabled:
        return "telegram_only"

    if config.get("tinyfish_api_key"):
        return "tinyfish"

    load_feed(feed_path, config.get("marketplaces", ["shopee", "lazada"]))
    return "feed"


def valid_http_url(value: str) -> bool:
    parsed = urlparse(str(value).strip())
    return parsed.scheme in ("http", "https") and bool(parsed.netloc)


class CyanDealApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        root.title("CyanDeal Scanner 2.0")
        root.geometry("1180x760")
        root.minsize(900, 600)

        self.config_path = DATA_DIR / "config.json"
        self.cfg = load_config(self.config_path)

        self.secret_path = default_secret_path()
        self.telegram_secret_path = DATA_DIR / "telegram_bot_token.dpapi"

        legacy_token = str(self.cfg.get("bot_token", "") or "")
        if legacy_token:
            if not self.telegram_secret_path.exists():
                save_secret(legacy_token, self.telegram_secret_path)
            save_config(self.cfg, self.config_path)

        self.cfg["bot_token"] = load_secret(self.telegram_secret_path)

        legacy_key = str(self.cfg.pop("tinyfish_api_key", "") or "")
        if legacy_key:
            if not self.secret_path.exists():
                save_secret(legacy_key, self.secret_path)
            save_config(self.cfg, self.config_path)

        stored_key = load_secret(self.secret_path)

        self.running = False
        self.test_running = False
        self.api_test_running = False
        self.stop_event = threading.Event()
        self.worker = None
        self.telegram_worker = None

        self.price_engine = PriceEngine(DATA_DIR / "history.db")
        self.product_intelligence = ProductIntelligence(DATA_DIR / "product_intelligence.db")
        self.product_analysis_running = False
        self.tinyfish_task_lock = threading.Lock()
        self.product_link = tk.StringVar(value="")
        self.product_chat_ids = tk.StringVar(value=str(self.cfg.get("product_chat_ids", "") or ""))
        self.product_bot_worker = None
        self.category_scanner = CategoryScanner(DATA_DIR / "category_cursor.json")
        self.channel_watcher = TelegramChannelWatcher(
            DATA_DIR / "channel_watch_state.json"
        )
        self.channel_check_running = False
        self.channel_test_running = False
        self.tinyfish_guard = TinyFishGuard(DATA_DIR / "tinyfish_guard.json")

        self.feed_path = tk.StringVar(value=str(APP_DIR / "products.csv"))
        self.token = tk.StringVar(value=self.cfg.get("bot_token", ""))
        self.chat = tk.StringVar(value=str(self.cfg.get("chat_id", "")))
        self.error_chat = tk.StringVar(
            value=str(self.cfg.get("error_chat_id", "") or "")
        )
        self.interval = tk.StringVar(
            value=str(self.cfg.get("interval_min", 2))
        )
        self.threshold = tk.StringVar(
            value=str(round(float(self.cfg.get("deep_ratio", 0.6)) * 100))
        )
        self.tf_key = tk.StringVar(value=stored_key)
        self.tf_profile = tk.StringVar(
            value=self.cfg.get("tinyfish_profile_id", "")
        )
        self.priority_keywords_text = tk.StringVar(
            value=str(self.cfg.get("priority_keywords", "") or "")
        )
        self.priority_keywords_lock = threading.Lock()
        self.active_priority_keywords = parse_priority_keywords(
            self.priority_keywords_text.get()
        )
        self.priority_keyword_scanner = PriorityKeywordScanner(
            DATA_DIR / "priority_keyword_cursor.json"
        )
        self.error_threshold = tk.StringVar(
            value=str(round(float(self.cfg.get("error_ratio", 0.8)) * 100))
        )

        self.status = tk.StringVar(
            value="Sẵn sàng. Hãy kiểm tra cấu hình rồi bấm BẮT ĐẦU QUÉT."
        )
        self.product_count = tk.StringVar(value="0 sản phẩm")
        self.scan_button_text = tk.StringVar(value="▶ BẮT ĐẦU QUÉT")
        self.channel_status = tk.StringVar(value="Nguồn Telegram: Chưa kiểm tra")
        self.channel_details = tk.StringVar(
            value="Bấm “Kiểm tra kênh ngay” để kiểm tra các nguồn công khai; thao tác này không gửi tin nhắn."
        )
        self.tinyfish_guard_status = tk.StringVar(
            value=self.tinyfish_guard.status_text()
        )

        self._build()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    # ---------------------------------------------------------
    # Interface
    # ---------------------------------------------------------

    def _build(self):
        pad = {"padx": 12, "pady": 5}

        outer = ttk.Frame(self.root)
        outer.pack(fill="both", expand=True)

        canvas = tk.Canvas(outer, highlightthickness=0, borderwidth=0)
        page_scrollbar = ttk.Scrollbar(
            outer, orient="vertical", command=canvas.yview
        )
        canvas.configure(yscrollcommand=page_scrollbar.set)
        page_scrollbar.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)

        content = ttk.Frame(canvas, padding=(0, 0, 0, 8))
        page_window = canvas.create_window(
            (0, 0), window=content, anchor="nw"
        )

        def update_scroll_region(_event=None):
            canvas.configure(scrollregion=canvas.bbox("all"))

        def update_content_width(event):
            canvas.itemconfigure(page_window, width=event.width)

        content.bind("<Configure>", update_scroll_region)
        canvas.bind("<Configure>", update_content_width)

        def mouse_wheel(event):
            widget = self.root.winfo_containing(event.x_root, event.y_root)
            current = widget
            target = None

            while current is not None:
                if current == self.product_table:
                    target = self.product_table
                    break
                if current == self.log:
                    target = self.log
                    break
                current = getattr(current, "master", None)

            event_num = getattr(event, "num", None)
            if event_num == 4:
                amount = -1
            elif event_num == 5:
                amount = 1
            else:
                amount = -int(getattr(event, "delta", 0) / 120)

            if amount == 0:
                return

            if target == self.product_table:
                self.product_table.yview_scroll(amount, "units")
            elif target == self.log:
                self.log.yview_scroll(amount, "units")
            else:
                canvas.yview_scroll(amount, "units")

        self.root.bind_all("<MouseWheel>", mouse_wheel)
        self.root.bind_all("<Button-4>", mouse_wheel)
        self.root.bind_all("<Button-5>", mouse_wheel)

        ttk.Label(
            content,
            text="CyanDeal Scanner 2.0",
            font=("Segoe UI", 18, "bold")
        ).pack(anchor="w", padx=16, pady=(12, 2))

        ttk.Label(
            content,
            text="Trợ lý săn deal công nghệ · cảnh báo qua Telegram",
            foreground="#555"
        ).pack(anchor="w", padx=16)

        # Telegram
        box = ttk.LabelFrame(content, text="1. Kết nối Telegram")
        box.pack(fill="x", **pad)

        ttk.Label(box, text="Bot Token").grid(
            row=0, column=0, sticky="w", **pad
        )
        ttk.Entry(
            box, textvariable=self.token, show="•", width=64
        ).grid(row=0, column=1, sticky="ew", **pad)

        ttk.Label(box, text="Chat ID").grid(
            row=1, column=0, sticky="w", **pad
        )
        ttk.Entry(box, textvariable=self.chat, width=64).grid(
            row=1, column=1, sticky="ew", **pad
        )

        ttk.Label(box, text="Chat ID nhóm lỗi giá (tùy chọn)").grid(
            row=2, column=0, sticky="w", **pad
        )
        ttk.Entry(box, textvariable=self.error_chat, width=64).grid(
            row=2, column=1, sticky="ew", **pad
        )
        ttk.Button(
            box, text="Lưu & thử nhóm lỗi giá",
            command=self.test_error_telegram
        ).grid(row=3, column=0, sticky="w", **pad)
        ttk.Button(
            box, text="Lưu & gửi tin nhắn thử nhóm chính",
            command=self.test_telegram
        ).grid(row=3, column=1, sticky="e", **pad)
        ttk.Label(
            box,
            text=(
                "Thêm bot vào nhóm riêng và nhập Chat ID nhóm (thường bắt đầu bằng -100). "
                "Để trống nếu muốn tin nghi vấn lỗi giá gửi chung nhóm chính."
            ),
            foreground="#555", wraplength=760
        ).grid(row=4, column=0, columnspan=2, sticky="w", **pad)
        ttk.Label(box, text="Chat ID nhận link phân tích").grid(
            row=5, column=0, sticky="w", **pad
        )
        ttk.Entry(box, textvariable=self.product_chat_ids, width=64).grid(
            row=5, column=1, sticky="ew", **pad
        )
        ttk.Label(
            box,
            text="Nhập Chat ID Telegram cá nhân được phép gửi link (nhiều ID cách nhau bằng dấu phẩy). Gửi /start cho bot để lấy ID. Có thể dùng Chat ID nhóm chính/nhóm lỗi đã cấu hình.",
            foreground="#555", wraplength=760
        ).grid(row=6, column=0, columnspan=2, sticky="w", **pad)
        ttk.Button(
            box, text="Lưu Chat ID phân tích",
            command=self.save_product_chat_ids
        ).grid(row=7, column=1, sticky="e", **pad)
        box.columnconfigure(1, weight=1)

        # Feed
        feed = ttk.LabelFrame(content, text="2. Nguồn dữ liệu sản phẩm")
        feed.pack(fill="x", **pad)

        ttk.Entry(feed, textvariable=self.feed_path).grid(
            row=0, column=0, sticky="ew", **pad
        )
        ttk.Button(
            feed, text="Chọn file…", command=self.choose_feed
        ).grid(row=0, column=1, **pad)
        ttk.Button(
            feed, text="Nhập kết quả TinyFish…",
            command=self.import_tinyfish
        ).grid(row=0, column=2, **pad)

        ttk.Label(
            feed,
            text=(
                "Hỗ trợ CSV/JSON; hoặc dùng mục 3 để ứng dụng tự lấy "
                "dữ liệu Lazada qua TinyFish API."
            ),
            foreground="#315b36",
            wraplength=760
        ).grid(row=1, column=0, columnspan=3, sticky="w", **pad)
        feed.columnconfigure(0, weight=1)

        # TinyFish
        live = ttk.LabelFrame(
            content, text="3. Quét Lazada tự động qua TinyFish API"
        )
        live.pack(fill="x", **pad)

        ttk.Label(live, text="TinyFish API Key").grid(
            row=0, column=0, sticky="w", **pad
        )
        ttk.Entry(
            live, textvariable=self.tf_key, show="•", width=48
        ).grid(row=0, column=1, sticky="ew", **pad)

        ttk.Label(live, text="Profile ID đã lưu").grid(
            row=1, column=0, sticky="w", **pad
        )
        ttk.Entry(live, textvariable=self.tf_profile, width=48).grid(
            row=1, column=1, sticky="ew", **pad
        )

        ttk.Label(live, text="Phạm vi quét").grid(
            row=2, column=0, sticky="w", **pad
        )
        ttk.Label(
            live,
            text="8 danh mục mặc định; ưu tiên từ khóa tùy chỉnh nếu có",
            foreground="#174a75",
        ).grid(row=2, column=1, sticky="w", **pad)

        ttk.Label(live, text="Từ khóa ưu tiên (cách nhau bằng dấu phẩy)").grid(
            row=3, column=0, sticky="w", **pad
        )
        ttk.Entry(
            live, textvariable=self.priority_keywords_text, width=64
        ).grid(row=3, column=1, sticky="ew", **pad)
        ttk.Button(
            live, text="Áp dụng từ khóa",
            command=self.apply_priority_keywords
        ).grid(row=4, column=1, sticky="e", **pad)

        ttk.Button(
            live, text="Kiểm tra API key",
            command=self.test_tinyfish_api
        ).grid(row=5, column=0, sticky="w", **pad)

        ttk.Button(
            live, text="Lưu & quét thử Lazada",
            command=self.live_lazada_test
        ).grid(row=5, column=1, sticky="e", **pad)

        ttk.Label(
            live,
            text=(
                "Để trống để quét luân phiên 8 danh mục mặc định. "
                "Khi có từ khóa, ứng dụng ưu tiên quét lần lượt từng từ; "
                "bấm “Áp dụng từ khóa” để cập nhật ngay cả khi đang chạy. "
                "Mỗi lượt lấy tối đa 5 sản phẩm. Quét thử gửi tối đa 3 mẫu lên Telegram."
            ),
            foreground="#8a4b08",
            wraplength=760
        ).grid(row=6, column=0, columnspan=2, sticky="w", **pad)

        ttk.Label(
            live, textvariable=self.tinyfish_guard_status,
            foreground="#8a4b08", wraplength=760
        ).grid(row=7, column=0, columnspan=2, sticky="w", **pad)
        ttk.Button(
            live, text="Mở khóa TinyFish (sau khi nạp tiền)",
            command=self.reenable_tinyfish
        ).grid(row=8, column=1, sticky="e", **pad)
        live.columnconfigure(1, weight=1)

        # Price rules
        rules = ttk.LabelFrame(content, text="4. Quy tắc cảnh báo")
        rules.pack(fill="x", **pad)

        ttk.Label(rules, text="Giảm sâu từ (%)").grid(
            row=0, column=0, sticky="w", **pad
        )
        ttk.Entry(rules, textvariable=self.threshold, width=8).grid(
            row=0, column=1, sticky="w", **pad
        )

        ttk.Label(rules, text="Nghi vấn lỗi giá từ (%)").grid(
            row=0, column=2, sticky="w", **pad
        )
        ttk.Entry(rules, textvariable=self.error_threshold, width=8).grid(
            row=0, column=3, sticky="w", **pad
        )

        ttk.Label(rules, text="Chu kỳ quét (phút)").grid(
            row=1, column=0, sticky="w", **pad
        )
        ttk.Entry(rules, textvariable=self.interval, width=8).grid(
            row=1, column=1, sticky="w", **pad
        )

        ttk.Label(
            rules,
            text=(
                "Mặc định: quét mỗi 2 phút, giảm sâu từ 60%, "
                "nghi vấn lỗi giá từ 80%. Giá tham chiếu là trung vị "
                "tối đa 10 lần ghi nhận trước đó."
            ),
            foreground="#555",
            wraplength=760
        ).grid(row=2, column=0, columnspan=4, sticky="w", **pad)

        # Product intelligence
        product_box = ttk.LabelFrame(content, text="5. Phân tích link sản phẩm Shopee / Lazada")
        product_box.pack(fill="x", **pad)
        ttk.Label(product_box, text="Dán link sản phẩm").grid(
            row=0, column=0, sticky="w", **pad
        )
        ttk.Entry(product_box, textvariable=self.product_link, width=78).grid(
            row=0, column=1, sticky="ew", **pad
        )
        self.product_analyze_button = ttk.Button(
            product_box, text="Phân tích sản phẩm + voucher",
            command=self.analyze_product_link
        )
        self.product_analyze_button.grid(row=0, column=2, sticky="e", **pad)
        self.product_result = tk.Text(
            product_box, height=9, wrap="word", state="disabled",
            font=("Segoe UI", 9)
        )
        self.product_result.grid(row=1, column=0, columnspan=3, sticky="ew", padx=12, pady=(0, 8))
        ttk.Label(
            product_box,
            text="Lưu lịch sử giá từ thời điểm bắt đầu theo dõi. Voucher tìm thấy được đánh dấu chưa xác minh cho đến khi sàn cho phép kiểm tra áp dụng thực tế.",
            foreground="#555", wraplength=850
        ).grid(row=2, column=0, columnspan=3, sticky="w", **pad)
        product_box.columnconfigure(1, weight=1)

        # Controls
        controls = ttk.LabelFrame(content, text="6. Điều khiển quét")
        controls.pack(fill="x", **pad)

        control_row = ttk.Frame(controls)
        control_row.pack(fill="x", padx=10, pady=8)

        self.scan_button = ttk.Button(
            control_row,
            textvariable=self.scan_button_text,
            command=self.toggle_scan
        )
        self.scan_button.pack(side="left", padx=5)

        ttk.Button(
            control_row, text="Kiểm tra file dữ liệu",
            command=self.check_feed
        ).pack(side="left", padx=5)

        self.progress = ttk.Progressbar(
            controls, mode="indeterminate", length=400
        )
        self.progress.pack(fill="x", padx=15, pady=(3, 8))

        status_frame = ttk.Frame(controls)
        status_frame.pack(fill="x", padx=12, pady=(0, 8))

        ttk.Label(
            status_frame,
            textvariable=self.status,
            foreground="#174a75",
            wraplength=760        ).pack(side="left", fill="x", expand=True)

        ttk.Label(
            status_frame,            textvariable=self.product_count,
            font=("Segoe UI", 10, "bold")
        ).pack(side="right", padx=8)

        channel_frame = ttk.LabelFrame(
            controls, text="Theo dõi song song 7 nguồn Telegram (kiểm tra khoảng 30 giây/lần)"
        )
        channel_frame.pack(fill="x", padx=12, pady=(0, 8))
        channel_text = ttk.Frame(channel_frame)
        channel_text.pack(side="left", fill="x", expand=True, padx=8, pady=5)
        ttk.Label(
            channel_text, textvariable=self.channel_status,
            font=("Segoe UI", 9, "bold")
        ).pack(anchor="w")
        ttk.Label(
            channel_text, textvariable=self.channel_details,
            wraplength=760, foreground="#555"
        ).pack(anchor="w")
        self.channel_test_button = ttk.Button(
            channel_frame, text="Kiểm thử lọc + gửi mẫu",
            command=self.test_channel_filter_and_push
        )
        self.channel_test_button.pack(side="right", padx=8, pady=6)
        self.channel_check_button = ttk.Button(
            channel_frame, text="Kiểm tra kênh ngay",
            command=self.check_channel_now
        )
        self.channel_check_button.pack(side="right", padx=8, pady=6)
        self._restore_channel_diagnostics()

        # Product table
        products_box = ttk.LabelFrame(
            content,
            text="6. Danh sách sản phẩm (nhấp đúp để mở link)"
        )
        products_box.pack(fill="both", expand=True, padx=12, pady=6)

        columns = (
            "market", "title", "price", "reference",
            "drop", "assessment", "url"
        )

        self.product_table = ttk.Treeview(
            products_box,
            columns=columns,
            show="headings",
            height=12
        )

        headings = {
            "market": "Sàn",
            "title": "Tên sản phẩm",
            "price": "Giá hiện tại",
            "reference": "Giá tham chiếu",
            "drop": "Mức giảm",
            "assessment": "Nhận định",
            "url": "Đường dẫn",
        }

        widths = {
            "market": 75,
            "title": 260,
            "price": 105,
            "reference": 115,
            "drop": 85,
            "assessment": 135,
            "url": 260,
        }

        for column in columns:
            self.product_table.heading(column, text=headings[column])
            self.product_table.column(
                column,
                width=widths[column],
                anchor="w" if column in ("title", "url", "assessment")
                else "center"
            )

        product_scrollbar = ttk.Scrollbar(
            products_box,
            orient="vertical",
            command=self.product_table.yview
        )
        self.product_table.configure(
            yscrollcommand=product_scrollbar.set
        )
        self.product_table.pack(side="left", fill="both", expand=True)
        product_scrollbar.pack(side="right", fill="y")

        self.product_table.bind(
            "<Double-1>", self.open_selected_product
        )

        # Activity log
        log_box = ttk.LabelFrame(content, text="7. Nhật ký hoạt động")
        log_box.pack(fill="both", expand=True, padx=12, pady=6)

        log_frame = ttk.Frame(log_box)
        log_frame.pack(fill="both", expand=True, padx=8, pady=8)

        self.log = tk.Text(
            log_frame, height=6, wrap="word", state="disabled"
        )
        log_scrollbar = ttk.Scrollbar(
            log_frame, orient="vertical", command=self.log.yview
        )
        self.log.configure(yscrollcommand=log_scrollbar.set)
        self.log.pack(side="left", fill="both", expand=True)
        log_scrollbar.pack(side="right", fill="y")

        self._log("CyanDeal đã khởi động.")
        self._log(
            "TinyFish hiện quét Lazada tự động. "
            "Shopee chỉ đọc được khi có nguồn feed phù hợp."
        )

    # ---------------------------------------------------------
    # UI helpers
    # ---------------------------------------------------------

    def _post(self, callback, *args):
        try:
            self.root.after(0, callback, *args)
        except (tk.TclError, RuntimeError):
            pass

    def _set_status(self, message: str):
        self.status.set(message)

    def _restore_channel_diagnostics(self):
        try:
            diagnostic = self.channel_watcher.get_diagnostics()
            if diagnostic:
                self._update_channel_status(diagnostic)
        except Exception as exc:
            self.channel_status.set("Kênh Telegram: Chưa đọc được trạng thái đã lưu")
            self.channel_details.set(str(exc))

    def _update_channel_status(self, diagnostic: dict):
        checked_at = str(diagnostic.get("checked_at", "") or "")
        if checked_at:
            try:
                checked_at = __import__("datetime").datetime.fromisoformat(
                    checked_at
                ).astimezone().strftime("%d/%m/%Y %H:%M:%S")
            except (TypeError, ValueError):
                pass
        else:
            checked_at = "không rõ thời điểm"

        channels = diagnostic.get("channels", [])
        if not channels and diagnostic.get("mode"):
            channels = [{
                "username": "cuongtruewireless",
                "ok": bool(diagnostic.get("ok")),
                "posts_read": diagnostic.get("posts_read", 0),
                "error": diagnostic.get("error", ""),
            }]
        total = diagnostic.get("channels_total", len(channels))
        ok_count = diagnostic.get(
            "channels_ok", sum(1 for item in channels if item.get("ok"))
        )
        if diagnostic.get("ok"):
            state = "ĐỌC ĐƯỢC" if ok_count == total else "ĐỌC ĐƯỢC MỘT PHẦN"
            self.channel_status.set(
                f"Nguồn Telegram: {state} · {ok_count}/{total} kênh · {checked_at}"
            )
            details = (
                f"Tổng {diagnostic.get('posts_read', 0)} bài"
                f" · Có deal phù hợp: {diagnostic.get('matched_visible', 0)}"
            )
            if diagnostic.get("mode") == "manual":
                details += f" · Ảnh đọc được: {diagnostic.get('images_visible', 0)}"
            if diagnostic.get("mode") == "automatic":
                details += (
                    f" · Bài mới: {diagnostic.get('new_posts', 0)}"
                    f" · Khớp: {diagnostic.get('matched_new', 0)}"
                    f" · Đã gửi: {diagnostic.get('sent', 0)}"
                    f" · Trùng đã bỏ: {diagnostic.get('duplicates', 0)}"
                    f" · Ảnh gửi: {diagnostic.get('images_sent', 0)}"
                    f" · Thiếu ảnh: {diagnostic.get('images_missing', 0)}"
                    f" · Lỗi gửi ảnh: {diagnostic.get('image_send_failures', 0)}"
                )
                warnings = diagnostic.get("image_warnings", [])
                if warnings:
                    details += " · Chi tiết ảnh: " + " | ".join(warnings[:3])
            channel_lines = []
            for item in channels:
                username = item.get("username", "?")
                if item.get("ok"):
                    channel_lines.append(
                        f"✓ @{username}: {item.get('posts_read', 0)} bài, "
                        f"{item.get('matched_visible', 0)} deal khớp"
                    )
                else:
                    channel_lines.append(f"✗ @{username}: {item.get('error', 'không đọc được')}")
            if channel_lines:
                details += " · " + " | ".join(channel_lines)
            details += " · Kiểm tra thủ công chỉ đọc, không gửi tin và không đổi mốc."
            self.channel_details.set(details)
        else:
            self.channel_status.set(
                f"Nguồn Telegram: KHÔNG ĐỌC ĐƯỢC · 0/{total} · {checked_at}"
            )
            errors = diagnostic.get("errors", [])
            self.channel_details.set(
                " | ".join(
                    f"@{item.get('username', '?')}: {item.get('error', 'lỗi')}"
                    for item in errors
                ) or str(diagnostic.get("error") or diagnostic.get("message") or "Lỗi chưa xác định")
            )

    def test_channel_filter_and_push(self):
        """Run local voucher checks, then send two clearly labelled test alerts."""
        if self.channel_test_running:
            return
        if not self._save():
            return
        if not messagebox.askyesno(
            "Kiểm thử CyanDeal",
            "Bé sẽ kiểm tra 5 tình huống phân loại và gửi 2 tin giả lập lên Telegram:\n"
            "• Một tin deal 35% vào nhóm chính\n"
            "• Một tin lỗi giá 50% vào nhóm lỗi giá (nếu đã cấu hình)\n\n"
            "Đây là tin kiểm thử, không phải deal thật. Anh đồng ý gửi chứ?"
        ):
            return

        self.channel_test_running = True
        self.channel_test_button.configure(state="disabled")
        self.channel_status.set("ĐANG KIỂM THỬ BỘ LỌC VÀ TELEGRAM…")

        def worker():
            try:
                results = voucher_filter_self_test()
                for item in results:
                    status = "ĐẠT" if item["passed"] else "LỖI"
                    actual = item["actual"] or "không phân loại theo voucher"
                    self._post(
                        self._log,
                        f"[TEST {status}] {item['label']}: {actual}"
                    )
                if not all(item["passed"] for item in results):
                    raise RuntimeError(
                        "Bộ lọc voucher chưa vượt qua toàn bộ 5 tình huống. "
                        "Bé đã không gửi tin mẫu để tránh kiểm thử sai."
                    )

                source = self.channel_watcher.channels[0]
                deal_post = ChannelPost(
                    post_id=0,
                    text="🧪 KIỂM THỬ NỘI BỘ — Tai nghe Bluetooth giảm 35%",
                    channel_username=source.username,
                    channel_label="KIỂM THỬ NỘI BỘ",
                )
                error_post = ChannelPost(
                    post_id=0,
                    text="🧪 KIỂM THỬ NỘI BỘ — Tai nghe Bluetooth giảm 50%",
                    channel_username=source.username,
                    channel_label="KIỂM THỬ NỘI BỘ",
                )
                deal_match = self.channel_watcher._source_match(deal_post, source)
                error_match = self.channel_watcher._source_match(error_post, source)
                if not deal_match or deal_match[0] != "deal":
                    raise RuntimeError("Bài mẫu 35% không được định tuyến vào nhóm deal.")
                if not error_match or error_match[0] != "error":
                    raise RuntimeError("Bài mẫu 50% không được định tuyến vào nhóm lỗi giá.")

                TelegramChannelWatcher._relay_post(
                    deal_post,
                    self.cfg["bot_token"],
                    self.cfg["chat_id"],
                    kind=deal_match[0],
                    error_chat_id=self.cfg.get("error_chat_id", ""),
                )
                self._post(self._log, "ĐÃ GỬI TIN TEST DEAL vào nhóm chính.")

                TelegramChannelWatcher._relay_post(
                    error_post,
                    self.cfg["bot_token"],
                    self.cfg["chat_id"],
                    kind=error_match[0],
                    error_chat_id=self.cfg.get("error_chat_id", ""),
                )
                destination = (
                    "nhóm lỗi giá riêng"
                    if self.cfg.get("error_chat_id")
                    else "nhóm chính (chưa cấu hình nhóm lỗi giá riêng)"
                )
                self._post(
                    self._log,
                    f"ĐÃ GỬI TIN TEST LỖI GIÁ vào {destination}."
                )
                self._post(
                    self._set_status,
                    "Kiểm thử đạt: 5/5 quy tắc đúng, 2 tin mẫu đã gửi Telegram."
                )
                self._post(
                    messagebox.showinfo,
                    "Kiểm thử hoàn tất",
                    "Bộ lọc đạt 5/5 tình huống và đã gửi 2 tin mẫu. "
                    "Anh mở Telegram kiểm tra nhóm chính và nhóm lỗi giá nhé."
                )
            except Exception as exc:
                self._post(self._log, f"KIỂM THỬ CYANDEAL THẤT BẠI: {exc}")
                self._post(
                    self._set_status,
                    "Kiểm thử chưa hoàn tất. Xem nhật ký để biết chi tiết."
                )
                self._post(
                    messagebox.showerror,
                    "Kiểm thử thất bại",
                    str(exc)
                )
            finally:
                self._post(self._finish_channel_test)

        threading.Thread(target=worker, daemon=True).start()

    def _finish_channel_test(self):
        self.channel_test_running = False
        self.channel_test_button.configure(state="normal")

    def check_channel_now(self):
        if self.channel_check_running:
            return
        self.channel_check_running = True
        self.channel_check_button.configure(state="disabled")
        self.channel_status.set("Kênh Telegram: ĐANG KIỂM TRA…")
        self.channel_details.set(
            "Đang tải trang công khai; không gửi tin nhắn và không thay đổi mốc bài đã đọc."
        )

        def worker():
            try:
                diagnostic = self.channel_watcher.check_now()
                self._post(self._update_channel_status, diagnostic)
                self._post(
                    self._log,
                    (
                        "Kiểm tra thủ công các nguồn Telegram: "
                        f"đọc được {diagnostic.get('channels_ok', 0)}/{diagnostic.get('channels_total', 0)} kênh, "
                        f"đọc {diagnostic['posts_read']} bài, "
                        f"{diagnostic['matched_visible']} bài phù hợp. "
                        "Không gửi tin nhắn và không thay đổi mốc theo dõi."
                    )
                )
            except Exception as exc:
                diagnostic = self.channel_watcher.get_diagnostics()
                self._post(self._update_channel_status, diagnostic)
                self._post(self._log, f"Kiểm tra thủ công kênh Telegram thất bại: {exc}")
            finally:
                self._post(self._finish_channel_check)

        threading.Thread(target=worker, daemon=True).start()

    def _finish_channel_check(self):
        self.channel_check_running = False
        self.channel_check_button.configure(state="normal")

    def _log(self, text: str):
        self.log.configure(state="normal")
        self.log.insert("end", str(text) + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def _refresh_tinyfish_guard_status(self):
        self.tinyfish_guard_status.set(self.tinyfish_guard.status_text())

    def _trip_tinyfish_guard(self, reason: str):
        self.tinyfish_guard.disable(reason)
        self.scan_mode = "telegram_only"
        self._post(self._refresh_tinyfish_guard_status)
        self._post(
            self._log,
            "ĐÃ TẠM KHÓA TINYFISH: " + str(reason)
            + " · Theo dõi Telegram vẫn tiếp tục; không gọi TinyFish nữa."
        )
        self._post(
            self._set_status,
            "TinyFish đã tạm khóa để bảo vệ số dư. CyanDeal vẫn theo dõi các kênh Telegram."
        )

    def _record_tinyfish_failure(self, exc: Exception):
        reason = str(exc)
        lowered = reason.lower()
        # A timed-out run may still be executing and consuming credits.
        # Fail closed immediately instead of launching another run.
        if "quá thời gian chờ" in lowered or "timed out" in lowered:
            self._trip_tinyfish_guard(
                "Lượt TinyFish bị timeout; không thể xác nhận đã dừng phía máy chủ. "
                + reason
            )
            return
        if self.tinyfish_guard.record_failure(reason):
            self._trip_tinyfish_guard(
                "Nhiều lượt quét TinyFish liên tiếp gặp lỗi. " + reason
            )
        else:
            self._post(self._refresh_tinyfish_guard_status)
            self._post(
                self._log,
                "TinyFish gặp lỗi; bộ bảo vệ đã ghi nhận "
                f"{self.tinyfish_guard.state.get('error_streak', 0)}/"
                f"{self.tinyfish_guard.ERROR_LIMIT} lượt lỗi liên tiếp."
            )

    def _search_tinyfish_guarded(self, client, *args, **kwargs):
        try:
            with self.tinyfish_task_lock:
                return client.search_category_products(*args, **kwargs)
        except TinyFishInsufficientBalance as exc:
            self._trip_tinyfish_guard(str(exc))
            raise
        except Exception as exc:
            self._record_tinyfish_failure(exc)
            raise

    def _record_tinyfish_empty_result(self):
        if self.tinyfish_guard.record_empty():
            self._trip_tinyfish_guard(
                "TinyFish liên tiếp không trả về sản phẩm phù hợp."
            )
        else:
            self._post(self._refresh_tinyfish_guard_status)
            self._post(
                self._log,
                "TinyFish không tìm thấy sản phẩm trong lượt này; "
                f"bộ bảo vệ ghi nhận "
                f"{self.tinyfish_guard.state.get('empty_streak', 0)}/"
                f"{self.tinyfish_guard.EMPTY_LIMIT} lượt rỗng liên tiếp."
            )

    def reenable_tinyfish(self):
        if self.running or self.test_running or self.api_test_running:
            messagebox.showwarning(
                "Đang theo dõi",
                "Hãy dừng tác vụ hiện tại trước khi mở khóa TinyFish."
            )
            return
        if not self.tinyfish_guard.disabled:
            messagebox.showinfo(
                "TinyFish chưa bị khóa",
                "TinyFish hiện không bị bộ bảo vệ khóa."
            )
            return
        if not messagebox.askyesno(
            "Mở khóa TinyFish",
            "Chỉ xác nhận nếu anh đã nạp thêm tiền hoặc đã xử lý xong nguyên nhân lỗi. "
            "Sau khi mở khóa, các lượt quét TinyFish có thể tiếp tục phát sinh phí. "
            "Anh muốn mở khóa chứ?"
        ):
            return
        self.tinyfish_guard.reenable()
        self._refresh_tinyfish_guard_status()
        self._log("Anh đã mở khóa TinyFish thủ công. Hãy kiểm tra số dư trước khi quét.")
        self.status.set("TinyFish đã mở khóa theo yêu cầu. Chưa tự chạy; chờ anh bấm BẮT ĐẦU QUÉT.")

    @staticmethod
    def _format_price(value):
        try:
            return f"{float(value):,.0f} đ"
        except (TypeError, ValueError):
            return "Không rõ"

    def _product_assessment(self, price, reference):
        if reference is None or reference <= 0:
            return "Đang thu thập", ""

        if price >= reference:
            return "Không giảm", "0.0%"

        drop = (reference - price) / reference
        percent = f"{drop:.1%}"

        if drop >= float(self.cfg.get("error_ratio", 0.8)):
            return "Nghi vấn lỗi giá", percent

        if drop >= float(self.cfg.get("deep_ratio", 0.6)):
            return "Có dấu hiệu sale", percent

        return "Giảm nhẹ", percent

    def _show_products(self, data: dict):
        """Show products/SKUs and their historical median reference prices."""
        for item in self.product_table.get_children():
            self.product_table.delete(item)

        def field(product, name, default=None):
            if isinstance(product, dict):
                return product.get(name, default)
            return getattr(product, name, default)

        count = 0
        for marketplace, products in data.items():
            for product in products:
                base_title = str(field(product, "title", "Không có tên"))
                variant = str(field(product, "variant_name", "") or "")
                title = f"{base_title} — {variant}" if variant else base_title
                price = field(product, "price", 0)
                url = str(field(product, "url", ""))
                product_id = str(field(product, "product_id", "") or "")

                try:
                    numeric_price = int(float(price))
                except (TypeError, ValueError):
                    numeric_price = 0

                reference = None
                if product_id:
                    try:
                        reference = self.price_engine.get_reference(
                            marketplace, product_id, limit=10
                        )
                    except Exception as exc:
                        self._log(f"Không đọc được giá tham chiếu {title}: {exc}")

                assessment, drop_text = self._product_assessment(numeric_price, reference)
                self.product_table.insert(
                    "",
                    "end",
                    values=(
                        marketplace.upper(), title, self._format_price(numeric_price),
                        self._format_price(reference) if reference is not None else "Đang thu thập",
                        drop_text or "—", assessment, url,
                    )
                )
                count += 1

        self.product_count.set(f"{count} mã phân loại/sản phẩm")

    def open_selected_product(self, _event=None):
        selected = self.product_table.selection()
        if not selected:
            return

        values = self.product_table.item(selected[0], "values")
        if len(values) < 7:
            return

        url = str(values[6]).strip()
        if not valid_http_url(url):
            messagebox.showwarning(
                "Link không hợp lệ",
                "Sản phẩm này không có đường dẫn HTTP/HTTPS hợp lệ."
            )
            return

        webbrowser.open(url)

    # ---------------------------------------------------------
    # Configuration
    # ---------------------------------------------------------

    def save_product_chat_ids(self):
        """Persist the Telegram user IDs allowed to submit product links."""
        raw_ids = self.product_chat_ids.get().strip()
        ids = [item.strip() for item in raw_ids.replace(";", ",").split(",") if item.strip()]
        invalid = [item for item in ids if not item.lstrip("-").isdigit()]
        if invalid:
            messagebox.showerror(
                "Chat ID không hợp lệ",
                "Chat ID phải là dãy số. Nếu có nhiều ID, hãy ngăn cách bằng dấu phẩy."
            )
            return
        self.cfg["product_chat_ids"] = ", ".join(ids)
        try:
            save_config(self.cfg, self.config_path)
        except Exception as exc:
            messagebox.showerror("Không lưu được Chat ID", str(exc))
            return
        self.status.set("Đã lưu Chat ID nhận link phân tích.")
        self._log("Đã lưu danh sách Chat ID được phép gửi link phân tích.")
        messagebox.showinfo(
            "Đã lưu",
            "Đã lưu Chat ID nhận link phân tích. Nếu CyanDeal đang chạy, anh dừng rồi bật quét lại để áp dụng danh sách mới."
        )

    def _save(self):
        try:
            deep = float(self.threshold.get()) / 100
            err = float(self.error_threshold.get()) / 100
            interval = int(self.interval.get())

            if not (0 < deep <= 1 and 0 < err <= 1 and interval >= 1):
                raise ValueError(
                    "Tỷ lệ phải từ 1–100%, chu kỳ tối thiểu 1 phút."
                )

            key_value = self.tf_key.get().strip()
            if key_value:
                save_secret(key_value, self.secret_path)

            token_value = self.token.get().strip()
            if token_value:
                save_secret(token_value, self.telegram_secret_path)

            self.cfg.update({
                "bot_token": (
                    token_value or load_secret(self.telegram_secret_path)
                ),
                "chat_id": self.chat.get().strip(),
                "error_chat_id": self.error_chat.get().strip(),
                "product_chat_ids": self.product_chat_ids.get().strip(),
                "deep_ratio": deep,
                "error_ratio": err,
                "interval_min": interval,
                "tinyfish_profile_id": self.tf_profile.get().strip(),
                "priority_keywords": self.priority_keywords_text.get().strip(),
            })

            self.cfg["tinyfish_api_key"] = (
                key_value or load_secret(self.secret_path)
            )

            save_config(self.cfg, self.config_path)
            return True

        except Exception as exc:
            messagebox.showerror("Cấu hình chưa hợp lệ", str(exc))
            return False

    def apply_priority_keywords(self):
        if not self._save():
            return

        keywords = parse_priority_keywords(
            self.priority_keywords_text.get()
        )
        with self.priority_keywords_lock:
            self.active_priority_keywords = keywords

        if keywords:
            self._log(
                "Đã áp dụng từ khóa ưu tiên: "
                + ", ".join(keywords)
                + ". Từ lượt tiếp theo, ứng dụng sẽ quét lần lượt từng từ khóa."
            )
            self.status.set(
                f"Đã áp dụng {len(keywords)} từ khóa ưu tiên."
            )
        else:
            self._log(
                "Đã xóa toàn bộ từ khóa ưu tiên. "
                "Ứng dụng sẽ trở về luân phiên 8 danh mục mặc định từ lượt tiếp theo."
            )
            self.status.set("Đã tắt chế độ từ khóa ưu tiên.")

    def _get_active_priority_keywords(self):
        with self.priority_keywords_lock:
            return list(self.active_priority_keywords)

    def test_telegram(self):
        if not self._save():
            return

        try:
            send_message(
                self.cfg["bot_token"],
                self.cfg["chat_id"],
                "✅ CyanDeal Scanner 2.0: kết nối Telegram thành công."
            )
            self.status.set(
                "Telegram kết nối thành công. Đã nhận tin nhắn thử."
            )
            self._log("Đã gửi tin nhắn thử Telegram thành công.")
            messagebox.showinfo("Thành công", "Anh kiểm tra Telegram nhé.")

        except Exception as exc:
            self._log(f"Telegram lỗi: {exc}")
            messagebox.showerror("Không gửi được", str(exc))

    def test_error_telegram(self):
        if not self._save():
            return
        error_chat_id = self.error_chat.get().strip()
        if not error_chat_id:
            messagebox.showwarning(
                "Chưa có nhóm lỗi giá",
                "Anh nhập Chat ID của nhóm Telegram riêng trước nhé."
            )
            return
        try:
            send_message(
                self.cfg["bot_token"],
                error_chat_id,
                "🚨 CyanDeal Scanner 2.0: kết nối nhóm thông báo nghi vấn lỗi giá thành công."
            )
            self.status.set("Nhóm Telegram lỗi giá kết nối thành công.")
            self._log("Đã gửi tin nhắn thử vào nhóm riêng lỗi giá.")
            messagebox.showinfo(
                "Thành công",
                "Đã gửi tin thử vào nhóm lỗi giá. Anh kiểm tra nhóm nhé."
            )
        except Exception as exc:
            self._log(f"Gửi tin thử nhóm lỗi giá thất bại: {exc}")
            messagebox.showerror("Không gửi được nhóm lỗi giá", str(exc))

    # ---------------------------------------------------------
    # Product intelligence
    # ---------------------------------------------------------

    def analyze_product_link(self):
        if self.product_analysis_running:
            return
        url = self.product_link.get().strip()
        if not url:
            messagebox.showwarning("Thiếu link", "Anh dán link Shopee hoặc Lazada trước nhé.")
            return
        self.product_analysis_running = True
        self.product_analyze_button.configure(state="disabled")
        self.status.set("Đang phân tích sản phẩm và tìm voucher…")
        self._log("Bắt đầu phân tích link sản phẩm.")

        def worker():
            try:
                result = self.product_intelligence.analyze_public(url)
                # Prefer the existing TinyFish browser profile when configured.
                # This can incur one TinyFish automation run; never retry on timeout.
                if self.cfg.get("tinyfish_api_key") and not self.tinyfish_guard.disabled:
                    try:
                        client = TinyFishClient(self.cfg["tinyfish_api_key"], timeout=60)
                        with self.tinyfish_task_lock:
                            result = analyze_with_tinyfish(
                                self.product_intelligence,
                                client,
                                url,
                                self.cfg.get("tinyfish_profile_id", ""),
                            )
                    except Exception as agent_error:
                        result.notes.append(
                            "Không hoàn tất phân tích bằng trình duyệt TinyFish: "
                            + str(agent_error)
                        )
                formatted = format_analysis(result)
                self._post(self._show_product_analysis, formatted)
                self._post(self._set_status, "Đã phân tích xong link sản phẩm.")
                self._post(self._log, "Hoàn tất phân tích sản phẩm: " + (result.title or result.product_url))
            except Exception as exc:
                self._post(self._show_product_analysis, "Không phân tích được link: " + str(exc))
                self._post(self._set_status, "Phân tích sản phẩm chưa thành công.")
                self._post(self._log, "Phân tích link thất bại: " + str(exc))
            finally:
                self._post(self._finish_product_analysis)

        threading.Thread(target=worker, daemon=True).start()

    def _show_product_analysis(self, value: str):
        self.product_result.configure(state="normal")
        self.product_result.delete("1.0", "end")
        self.product_result.insert("1.0", str(value))
        self.product_result.configure(state="disabled")

    def _finish_product_analysis(self):
        self.product_analysis_running = False
        self.product_analyze_button.configure(state="normal")

    # ---------------------------------------------------------
    # Feed and TinyFish
    # ---------------------------------------------------------

    def choose_feed(self):
        path = filedialog.askopenfilename(
            filetypes=[
                ("Dữ liệu sản phẩm", "*.csv *.json"),
                ("Tất cả", "*.*")
            ]
        )
        if path:
            self.feed_path.set(path)

    def import_tinyfish(self):
        path = filedialog.askopenfilename(
            filetypes=[
                ("TinyFish JSON", "*.json"),
                ("Tất cả", "*.*")
            ]
        )
        if not path:
            return

        market = simpledialog.askstring(
            "Chọn sàn",
            "Kết quả này thuộc sàn nào? Nhập lazada hoặc shopee:",
            initialvalue="lazada",
            parent=self.root
        )
        if not market:
            return

        try:
            source = json.loads(
                Path(path).read_text(encoding="utf-8")
            )
            converted = convert_result(source, market)
            market = market.lower()

            output = DATA_DIR / "products_tinyfish.json"
            output.write_text(
                json.dumps(
                    {market: converted[market]},
                    ensure_ascii=False,
                    indent=2
                ),
                encoding="utf-8"
            )

            self.feed_path.set(str(output))
            self._show_products({market: converted[market]})

            info = converted["_import_info"]
            self.status.set(
                f"Đã nhập {info['imported']} sản phẩm TinyFish vào feed."
            )
            self._log(self.status.get())

            for warning in info["skipped"]:
                self._log("Bỏ qua: " + warning)

            messagebox.showinfo(
                "Nhập TinyFish thành công",
                f"Đã nhập {info['imported']} sản phẩm. "
                "File đã được chọn làm nguồn dữ liệu."
            )

        except Exception as exc:
            messagebox.showerror("Không nhập được TinyFish", str(exc))

    def test_tinyfish_api(self):
        if self.api_test_running:
            return
        if not self._save():
            return

        if self.tinyfish_guard.disabled:
            messagebox.showwarning(
                "TinyFish đang bị khóa",
                "Bộ bảo vệ đã khóa TinyFish. Nếu đã nạp tiền, hãy bấm “Mở khóa TinyFish” trước."
            )
            return

        if not self.cfg.get("tinyfish_api_key"):
            messagebox.showwarning(
                "Thiếu API key",
                "Anh nhập TinyFish API key tại máy này trước nhé."
            )
            return

        self.api_test_running = True
        self.status.set("Đang kiểm tra API TinyFish…")
        self.progress.start(10)
        self._log("Đang kiểm tra API TinyFish.")

        def worker():
            try:
                title = TinyFishClient(
                    self.cfg["tinyfish_api_key"], timeout=60
                ).test_connection()

                self._post(
                    self._set_status,
                    "TinyFish API hoạt động. Đọc được: " + title
                )
                self._post(
                    self._log, "Kiểm tra API TinyFish thành công."
                )
                self._post(
                    messagebox.showinfo,
                    "Kết nối thành công",
                    "TinyFish API hoạt động. Đã đọc được trang thử: " + title
                )

            except Exception as exc:
                if isinstance(exc, TinyFishInsufficientBalance):
                    self._trip_tinyfish_guard(str(exc))
                self._post(
                    self._set_status, "Kiểm tra TinyFish API thất bại."
                )
                self._post(
                    self._log, "Kiểm tra TinyFish API: " + str(exc)
                )
                self._post(
                    messagebox.showerror,
                    "Kiểm tra API thất bại", str(exc)
                )

            finally:
                self._post(self._finish_api_test)

        threading.Thread(target=worker, daemon=True).start()

    def _finish_api_test(self):
        self.api_test_running = False
        self.progress.stop()

    def live_lazada_test(self):
        if self.running:
            messagebox.showwarning(
                "Đang theo dõi",
                "Anh hãy dừng lượt theo dõi trước khi chạy thử riêng."
            )
            return

        if self.test_running:
            messagebox.showinfo(
                "Đang quét thử", "Lượt quét thử Lazada đang chạy."
            )
            return

        if not self._save():
            return

        if self.tinyfish_guard.disabled:
            messagebox.showwarning(
                "TinyFish đang bị khóa",
                "Bộ bảo vệ đã khóa TinyFish. Nếu đã nạp tiền, hãy bấm “Mở khóa TinyFish” trước."
            )
            return

        if not self.cfg.get("tinyfish_api_key"):
            messagebox.showwarning(
                "Thiếu API key",
                "Anh cần nhập TinyFish API key tại máy này."
            )
            return

        priority_keywords = self._get_active_priority_keywords()
        if priority_keywords:
            keyword = self.priority_keyword_scanner.take_next(priority_keywords)
            category_name = f"Từ khóa ưu tiên: {keyword}"
            category_query = keyword
        else:
            category_name, category_query = self.category_scanner.current()

        self.test_running = True
        self.status.set("Đang kết nối TinyFish và quét Lazada…")
        self.progress.start(10)
        self._log(f"Bắt đầu quét thử: {category_name}")

        # Chụp cấu hình trước khi chạy luồng nền.
        api_key = self.cfg["tinyfish_api_key"]
        profile_id = self.cfg.get("tinyfish_profile_id", "")
        bot_token = self.cfg.get("bot_token", "")
        chat_id = self.cfg.get("chat_id", "")

        def worker():
            try:
                client = TinyFishClient(api_key)
                if priority_keywords:
                    products = self._search_tinyfish_guarded(
                        client,
                        "sản phẩm liên quan đến từ khóa tùy chỉnh",
                        category_query, profile_id, 5
                    )
                else:
                    # Advance before the request so a failed test also skips
                    # this category instead of retrying it forever.
                    self.category_scanner.advance()
                    products = self._search_tinyfish_guarded(
                        client, category_name, category_query, profile_id, 5
                    )

                try:
                    converted = convert_result({"products": products}, "lazada")
                except Exception as exc:
                    self._record_tinyfish_failure(exc)
                    raise
                rows = converted["lazada"]
                if rows:
                    self.tinyfish_guard.record_success()
                else:
                    self._record_tinyfish_empty_result()

                output = DATA_DIR / "products_tinyfish.json"
                output.write_text(
                    json.dumps(
                        {"lazada": rows},
                        ensure_ascii=False,
                        indent=2
                    ),
                    encoding="utf-8"
                )

                self._post(self.feed_path.set, str(output))
                self._post(self._show_products, {"lazada": rows})

                self._post(
                    self._log,
                    f"Quét thử tìm thấy {len(rows)} sản phẩm Lazada."
                )

                for warning in converted["_import_info"]["skipped"]:
                    self._post(self._log, "Bỏ qua: " + warning)

                # Gửi tối đa 3 mẫu có URL hợp lệ lên Telegram.
                samples = [
                    item for item in rows
                    if valid_http_url(item.get("url", ""))
                ][:3]
                sent = 0
                failed = 0

                for item in samples:
                    message = (
                        "🧪 QUÉT THỬ LAZADA\n"
                        f"{item['title']}\n"
                        f"Phân loại: {item.get('variant_name') or 'Chưa xác định SKU'}\n"
                        f"Giá hiện tại: {item['price']:,}đ\n"
                        "Đây là tin nhắn thử, không phải cảnh báo sale."
                    )

                    try:
                        if item.get("image_url"):
                            try:
                                send_photo(
                                    bot_token, chat_id, item["image_url"], message,
                                    url=item["url"]
                                )
                            except Exception as photo_error:
                                self._post(self._log, f"Không gửi được ảnh, chuyển sang tin chữ: {photo_error}")
                                send_message(bot_token, chat_id, message, url=item["url"])
                        else:
                            send_message(bot_token, chat_id, message, url=item["url"])
                        sent += 1
                        self._post(
                            self._log,
                            "ĐÃ GỬI TELEGRAM MẪU: " + item["title"]
                        )
                    except Exception as exc:
                        failed += 1
                        self._post(
                            self._log,
                            f"GỬI MẪU THẤT BẠI ({item['title']}): {exc}"
                        )

                self._post(
                    self._set_status,
                    (
                        f"Quét thử xong danh mục {category_name}: {len(rows)} SKU/sản phẩm; "
                        f"Telegram gửi {sent}/{len(samples)} mẫu."
                    )
                )
                self._post(
                    self._log,
                    (
                        f"Hoàn tất quét thử. Gửi Telegram thành công: "
                        f"{sent}; thất bại: {failed}. "
                        "Không ghi lịch sử giá và không kích hoạt cảnh báo thật."
                    )
                )

            except Exception as exc:
                self._post(
                    self._set_status, "Quét thử Lazada thất bại."
                )
                self._post(self._log, f"Lỗi TinyFish: {exc}")
                self._post(
                    messagebox.showerror,
                    "Không quét được Lazada", str(exc)
                )

            finally:
                self._post(self._finish_lazada_test)

        threading.Thread(target=worker, daemon=True).start()

    def _finish_lazada_test(self):
        self.test_running = False
        self.progress.stop()

    # ---------------------------------------------------------
    # Feed check
    # ---------------------------------------------------------

    def check_feed(self):
        try:
            data = load_feed(
                self.feed_path.get(),
                self.cfg.get("marketplaces", ["shopee", "lazada"])
            )
            counts = ", ".join(
                f"{market}: {len(items)} sản phẩm"
                for market, items in data.items()
            )
            self._show_products(data)
            self.status.set("Đọc dữ liệu thành công: " + counts)
            self._log(self.status.get())

        except Exception as exc:
            messagebox.showerror("File dữ liệu có lỗi", str(exc))

    # ---------------------------------------------------------
    # Start / stop
    # ---------------------------------------------------------

    def toggle_scan(self):
        if self.running:
            self.stop()
        else:
            self.start()

    def start(self):
        if self.running:
            return

        if self.test_running or self.api_test_running:
            messagebox.showwarning(
                "Đang xử lý",
                "Anh chờ tác vụ hiện tại hoàn tất rồi hãy bắt đầu quét."
            )
            return

        if not self._save():
            return

        try:
            mode = validate_start_mode(
                self.cfg, self.feed_path.get(),
                tinyfish_disabled=self.tinyfish_guard.disabled
            )
        except Exception as exc:
            messagebox.showerror(
                "Chưa đủ điều kiện theo dõi",
                (
                    f"{exc}\n\n"
                    "Hãy cấu hình Telegram và chọn CSV/JSON, "
                    "hoặc nhập API key TinyFish để quét Lazada."
                )
            )
            return

        self.running = True
        self.stop_event.clear()

        self.scan_feed_path = self.feed_path.get()
        self.scan_config = dict(self.cfg)
        self.scan_mode = mode
        with self.priority_keywords_lock:
            self.active_priority_keywords = parse_priority_keywords(
                self.scan_config.get("priority_keywords", "")
            )

        self.scan_button_text.set("■ DỪNG QUÉT")
        self.status.set("Đang khởi động lượt quét đầu tiên…")
        self.progress.start(10)

        self._log("----------------------------------------")
        self._log("ĐÃ BẮT ĐẦU THEO DÕI.")
        self._log(
            "Theo dõi đồng thời 7 nguồn Telegram; kênh nào có bài mới trước "
            "sẽ được xử lý trước. Chu kỳ kiểm tra khoảng 30 giây."
        )
        self._log(f"Chế độ dữ liệu: {mode.upper()}")

        if mode == "tinyfish":
            keywords = self._get_active_priority_keywords()
            if keywords:
                self._log(
                    f"Chế độ từ khóa ưu tiên: {len(keywords)} từ khóa; "
                    "mỗi lượt quét một từ, tối đa 5 sản phẩm."
                )
            else:
                category_name, _ = self.category_scanner.current()
                self._log("Quét luân phiên danh mục Công nghệ – Điện tử.")
                self._log(
                    f"Danh mục kế tiếp: {category_name}; tối đa 5 sản phẩm mỗi lượt."
                )
        elif mode == "feed":
            self._log(f"Đọc feed: {self.scan_feed_path}")
        else:
            self._log(
                "Chỉ theo dõi các kênh Telegram; TinyFish đang bị khóa. "
                "Không gọi API quét sản phẩm."
            )

        self.telegram_worker = threading.Thread(
            target=self._telegram_loop,
            args=(dict(self.scan_config),),
            daemon=True,
        )
        self.telegram_worker.start()
        self.product_bot_worker = threading.Thread(
            target=self._product_bot_loop,
            args=(dict(self.scan_config),),
            daemon=True,
        )
        self.product_bot_worker.start()
        self.worker = threading.Thread(
            target=self._loop, daemon=True
        )
        self.worker.start()

    def stop(self):
        if not self.running:
            return

        self.stop_event.set()
        self.scan_button_text.set("ĐANG DỪNG…")
        self.scan_button.configure(state="disabled")
        self.status.set(
            "Đang yêu cầu dừng. Sẽ dừng sau khi lượt xử lý hiện tại kết thúc."
        )
        self._log("Đã nhận yêu cầu dừng quét.")

    def _finish_run(self):
        self.running = False
        self.progress.stop()
        self.scan_button.configure(state="normal")
        self.scan_button_text.set("▶ BẮT ĐẦU QUÉT")
        self.status.set("Đã dừng theo dõi. Anh có thể bắt đầu lượt mới.")
        self._log("ĐÃ DỪNG THEO DÕI.")
        self._log("----------------------------------------")

    # ---------------------------------------------------------
    # Independent Telegram watcher
    # ---------------------------------------------------------

    def _telegram_loop(self, cfg: dict):
        previous_errors = None
        first_poll = True
        while not self.stop_event.is_set():
            started = time.monotonic()
            try:
                result = self.channel_watcher.poll(
                    cfg["bot_token"], cfg["chat_id"],
                    cfg.get("error_chat_id", ""),
                )
                diagnostic = self.channel_watcher.get_diagnostics()
                self._post(self._update_channel_status, diagnostic)

                if first_poll and result.get("baseline"):
                    self._post(
                        self._log,
                        "Đã ghi nhận mốc mới nhất của cả 7 kênh. "
                        "Bài đã tồn tại trước khi bật theo dõi được bỏ qua, không gửi và không tính spam."
                    )
                first_poll = False

                if (
                    result.get("new_posts")
                    or result.get("sent")
                    or result.get("duplicates")
                    or result.get("images_missing")
                    or result.get("image_send_failures")
                ):
                    self._post(
                        self._log,
                        (
                            "Telegram realtime: "
                            f"{result.get('channels_ok', 0)}/{result.get('channels_total', 0)} kênh đọc được; "
                            f"{result.get('new_posts', 0)} bài mới, "
                            f"{result.get('sent', 0)} tin đã gửi, "
                            f"{result.get('duplicates', 0)} deal trùng đã bỏ; "
                            f"ảnh gửi {result.get('images_sent', 0)}, "
                            f"thiếu ảnh {result.get('images_missing', 0)}, "
                            f"lỗi gửi ảnh {result.get('image_send_failures', 0)}."
                        )
                    )

                errors = tuple(
                    (item.get("username"), item.get("error"))
                    for item in result.get("errors", [])
                )
                if errors and errors != previous_errors:
                    self._post(
                        self._log,
                        "Một số kênh Telegram chưa đọc được: "
                        + " | ".join(f"@{name}: {error}" for name, error in errors)
                    )
                previous_errors = errors
            except Exception as exc:
                self._post(self._log, f"Theo dõi Telegram gặp lỗi: {exc}")
                try:
                    self._post(
                        self._update_channel_status,
                        self.channel_watcher.get_diagnostics()
                    )
                except Exception:
                    pass

            elapsed = time.monotonic() - started
            wait_seconds = max(0, TELEGRAM_POLL_INTERVAL_SECONDS - elapsed)
            if self.stop_event.wait(wait_seconds):
                break

    # ---------------------------------------------------------
    # Telegram product-link intake
    # ---------------------------------------------------------

    def _product_bot_loop(self, cfg: dict):
        allowed = {
            item.strip()
            for item in re.split(r"[,;\s]+", str(cfg.get("product_chat_ids", "")))
            if item.strip()
        }
        allowed.discard("")
        bot = TelegramProductLinkBot(
            DATA_DIR / "telegram_product_updates.json",
            sorted(allowed),
        )

        def analyze(url: str) -> str:
            result = self.product_intelligence.analyze_public(url)
            if cfg.get("tinyfish_api_key") and not self.tinyfish_guard.disabled:
                try:
                    with self.tinyfish_task_lock:
                        result = analyze_with_tinyfish(
                            self.product_intelligence,
                            TinyFishClient(cfg["tinyfish_api_key"], timeout=60),
                            url,
                            cfg.get("tinyfish_profile_id", ""),
                        )
                except Exception as exc:
                    result.notes.append("TinyFish chưa đọc được trang/voucher: " + str(exc))
            return format_analysis(result)

        def log_error(message: str):
            self._post(self._log, "Telegram nhận link sản phẩm: " + message)

        if not allowed:
            self._post(
                self._log,
                "Chưa có Chat ID được cấp quyền nhận link phân tích. Gửi /start cho bot để lấy ID, sau đó nhập vào cấu hình."
            )
        bot.run(cfg.get("bot_token", ""), analyze, self.stop_event, on_error=log_error)

    # ---------------------------------------------------------
    # Background scan loop
    # ---------------------------------------------------------

    def _loop(self):
        try:
            engine = PriceEngine(DATA_DIR / "history.db")
            cfg = self.scan_config

            while not self.stop_event.is_set():
                try:
                    if self.scan_mode == "tinyfish" and self.tinyfish_guard.disabled:
                        self.scan_mode = "telegram_only"

                    if self.scan_mode == "tinyfish":
                        client = TinyFishClient(cfg["tinyfish_api_key"])
                        priority_keywords = self._get_active_priority_keywords()

                        if priority_keywords:
                            keyword = self.priority_keyword_scanner.take_next(
                                priority_keywords
                            )
                            category_name = f"Từ khóa ưu tiên: {keyword}"
                            self._post(
                                self._set_status,
                                f"Đang quét Lazada theo từ khóa ưu tiên: {keyword}…"
                            )
                            self._post(
                                self._log,
                                f"Đang quét từ khóa ưu tiên Lazada: {keyword}."
                            )
                            # Advance before the request so a timeout/failure
                            # cannot trap the scanner on the same keyword.
                            products = self._search_tinyfish_guarded(
                                client,
                                "sản phẩm liên quan đến từ khóa tùy chỉnh",
                                keyword,
                                cfg.get("tinyfish_profile_id", ""),
                                5
                            )
                        else:
                            category_name, category_query = self.category_scanner.current()
                            self.category_scanner.advance()
                            self._post(
                                self._set_status,
                                "Đang kết nối TinyFish, quét danh mục Công nghệ – Điện tử…"
                            )
                            self._post(
                                self._log,
                                f"Đang quét danh mục Lazada: {category_name}."
                            )
                            # Advance before the request so a timeout/failure
                            # cannot trap the scanner on the same category.
                            products = self._search_tinyfish_guarded(
                                client,
                                category_name,
                                category_query,
                                cfg.get("tinyfish_profile_id", ""),
                                5
                            )

                        if self.stop_event.is_set():
                            break

                        try:
                            converted = convert_result({"products": products}, "lazada")
                        except Exception as exc:
                            self._record_tinyfish_failure(exc)
                            raise
                        if converted["lazada"]:
                            self.tinyfish_guard.record_success()
                            self._post(self._refresh_tinyfish_guard_status)
                        else:
                            self._record_tinyfish_empty_result()
                            if self.tinyfish_guard.disabled:
                                self.scan_mode = "telegram_only"

                        live_path = DATA_DIR / "products_tinyfish.json"
                        live_path.write_text(
                            json.dumps(
                                {"lazada": converted["lazada"]},
                                ensure_ascii=False,
                                indent=2
                            ),
                            encoding="utf-8"
                        )

                        data = {
                            "lazada": load_feed(
                                live_path, ["lazada"]
                            ).get("lazada", [])
                        }
                        self._post(self.feed_path.set, str(live_path))
                        self._post(
                            self._log,
                            f"Danh mục {category_name}: tìm thấy {len(data['lazada'])} SKU/sản phẩm."
                        )

                    elif self.scan_mode == "feed":
                        self._post(
                            self._set_status,
                            "Đang đọc file dữ liệu sản phẩm…"
                        )
                        data = load_feed(
                            self.scan_feed_path,
                            cfg.get("marketplaces", ["shopee", "lazada"])
                        )
                    else:
                        self._post(
                            self._set_status,
                            "Chỉ theo dõi các kênh Telegram; TinyFish đang tạm khóa."
                        )
                        data = {}

                    if self.stop_event.is_set():
                        break

                    # Hiển thị giá tham chiếu trước khi lượt này ghi giá mới.
                    self._post(self._show_products, data)

                    total_products = sum(
                        len(items) for items in data.values()
                    )
                    self._post(
                        self._set_status,
                        f"Đã lấy dữ liệu. Đang phân tích {total_products} sản phẩm…"
                    )

                    collectors = {
                        market: (lambda items=items: items)
                        for market, items in data.items()
                    }

                    results, alerts = run_marketplaces(
                        collectors,
                        engine,
                        min_drop_ratio=cfg["deep_ratio"],
                        error_ratio=cfg["error_ratio"],
                        cooldown_hours=cfg["cooldown_hours"],
                        max_alerts=cfg["max_alert_per_scan"],
                        min_price=cfg["min_price"]
                    )

                    total_alerts = 0

                    for result in results:
                        self._post(
                            self._log,
                            (
                                f"{result.marketplace.upper()}: "
                                f"{result.status}, "
                                f"{result.products_seen} sản phẩm, "
                                f"{result.alerts} cảnh báo"
                            )
                        )

                    if not alerts:
                        self._post(
                            self._log,
                            "Lượt này chưa có sản phẩm đạt điều kiện cảnh báo."
                        )

                    for alert in alerts:
                        if self.stop_event.is_set():
                            break

                        kind = (
                            "⚠️ NGHI VẤN LỖI GIÁ"
                            if alert["alert_type"] == "price_error_suspected"
                            else "🔥 GIẢM SÂU"
                        )

                        variant = str(alert.get("variant_name") or "Chưa xác định mã phân loại")
                        sku = str(alert.get("sku_id") or "")
                        link_note = (
                            "Link đã xác minh đúng SKU."
                            if alert.get("sku_url_verified")
                            else "Lưu ý: link mở sản phẩm chung, chưa xác minh mở đúng SKU."
                        )
                        message = (
                            f"{kind}\n"
                            f"{alert['title']}\n"
                            f"Phân loại: {variant}\n"
                            + (f"SKU: {sku}\n" if sku else "")
                            + f"Giá tham chiếu: {alert['old_price']:,}đ\n"
                            + f"Giá hiện tại: {alert['price']:,}đ\n"
                            + f"Giảm: {alert['drop_ratio']:.1%}\n"
                            + link_note
                        )

                        try:
                            if alert.get("image_url"):
                                try:
                                    send_photo(
                                        cfg["bot_token"], cfg["chat_id"],
                                        alert["image_url"], message,
                                        url=alert.get("url", "")
                                    )
                                except Exception as photo_error:
                                    self._post(self._log, f"Không gửi được ảnh SKU, chuyển sang tin chữ: {photo_error}")
                                    send_message(cfg["bot_token"], cfg["chat_id"], message, url=alert.get("url", ""))
                            else:
                                send_message(
                                    cfg["bot_token"],
                                    cfg["chat_id"],
                                    message,
                                    url=alert.get("url", "")
                                )
                            engine.mark_alert_sent(alert)
                            total_alerts += 1
                            self._post(
                                self._log,
                                "ĐÃ GỬI TELEGRAM: " + alert["title"]
                            )
                        except Exception as exc:
                            self._post(
                                self._log,
                                f"GỬI TELEGRAM THẤT BẠI: {exc}"
                            )

                    self._post(
                        self._set_status,
                        (
                            f"Hoàn tất lượt quét: {total_products} sản phẩm, "
                            f"{total_alerts} cảnh báo đã gửi Telegram."
                        )
                    )
                    self._post(
                        self._log,
                        (
                            f"Kết thúc lượt quét: {total_products} sản phẩm; "
                            f"{total_alerts} tin Telegram gửi thành công."
                        )
                    )

                except Exception as exc:
                    self._post(
                        self._set_status,
                        "Lượt quét gặp lỗi. Xem nhật ký để biết chi tiết."
                    )
                    self._post(self._log, f"LỖI LƯỢT QUÉT: {exc}")

                if self.stop_event.is_set():
                    break

                interval_seconds = max(
                    60, int(cfg["interval_min"]) * 60
                )
                interval_minutes = int(interval_seconds / 60)

                self._post(
                    self._log,
                    f"Chờ {interval_minutes} phút sau khi hoàn tất lượt quét."
                )
                self._post(
                    self._set_status,
                    (
                        f"Đã hoàn tất lượt quét. "
                        f"Chờ {interval_minutes} phút để quét tiếp."
                    )
                )

                # Chỉ bắt đầu lượt mới sau khi lượt trước đã kết thúc.
                if self.stop_event.wait(interval_seconds):
                    break

        except Exception as exc:
            self._post(self._log, f"LỖI CHƯƠNG TRÌNH: {exc}")

        finally:
            self.stop_event.set()
            telegram_worker = self.telegram_worker
            if telegram_worker and telegram_worker.is_alive():
                telegram_worker.join()
            product_worker = self.product_bot_worker
            if product_worker and product_worker.is_alive():
                product_worker.join(timeout=7)
                if product_worker.is_alive():
                    self._post(self._log, "Bộ nhận link Telegram chưa thoát sau 7 giây; có thể mạng đang treo. Hãy kiểm tra kết nối rồi đóng ứng dụng nếu cần.")
            self._post(self._finish_run)

    # ---------------------------------------------------------
    # Application close
    # ---------------------------------------------------------

    def _on_close(self):
        if self.running:
            answer = messagebox.askyesno(
                "Đang theo dõi",
                "Bot đang chạy. Anh muốn dừng và đóng chương trình?"
            )
            if not answer:
                return
            self.stop_event.set()

        self.root.destroy()


if __name__ == "__main__":
    root = tk.Tk()
    CyanDealApp(root)
    root.mainloop()