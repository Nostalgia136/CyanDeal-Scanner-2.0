
"""Simple Vietnamese desktop setup and control panel for CyanDeal Scanner."""
from __future__ import annotations

import json
import logging
import threading
import time
import sys
from pathlib import Path

import tkinter as tk
from tkinter import ttk, filedialog, messagebox, simpledialog

from config_store import load_config, save_config
from feed_loader import load_feed
from marketplace_runner import run_marketplaces
from price_engine import PriceEngine
from telegram_sender import send_message
from tinyfish_import import convert_result
from tinyfish_api import TinyFishClient
from secret_store import load_secret, save_secret, default_secret_path
from app_paths import user_data_dir


APP_DIR = (
    Path(sys.executable).resolve().parent
    if getattr(sys, "frozen", False)
    else Path(__file__).resolve().parent
)

DATA_DIR = user_data_dir()


def validate_start_mode(config: dict, feed_path: str | Path) -> str:
    """Validate prerequisites and choose live TinyFish or local-feed mode."""
    if not config.get("bot_token") or not config.get("chat_id"):
        raise ValueError(
            "Cần cấu hình Bot Token và Chat ID Telegram trước khi theo dõi."
        )

    if config.get("tinyfish_api_key"):
        return "tinyfish"

    load_feed(feed_path, config.get("marketplaces", ["shopee", "lazada"]))
    return "feed"


class CyanDealApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        root.title("CyanDeal Scanner 2.0")
        root.geometry("900x800")
        root.minsize(680, 560)

        self.config_path = DATA_DIR / "config.json"
        self.cfg = load_config(self.config_path)

        self.secret_path = default_secret_path()
        self.telegram_secret_path = DATA_DIR / "telegram_bot_token.dpapi"

        legacy_token = str(self.cfg.get("bot_token", "") or "")

        if legacy_token:
            if not self.telegram_secret_path.exists():
                save_secret(legacy_token, self.telegram_secret_path)

            # Remove any legacy plaintext Telegram token from config.json.
            save_config(self.cfg, self.config_path)

        self.cfg["bot_token"] = load_secret(self.telegram_secret_path)

        legacy_key = str(self.cfg.pop("tinyfish_api_key", "") or "")

        if legacy_key:
            # One-time migration from older plaintext config to Windows DPAPI.
            if not self.secret_path.exists():
                save_secret(legacy_key, self.secret_path)

            # Remove any legacy plaintext copy even when a DPAPI secret already exists.
            save_config(self.cfg, self.config_path)

        stored_key = load_secret(self.secret_path)

        self.running = False
        self.worker = None

        self.feed_path = tk.StringVar(
            value=str(APP_DIR / "products.csv")
        )
        self.token = tk.StringVar(
            value=self.cfg.get("bot_token", "")
        )
        self.chat = tk.StringVar(
            value=str(self.cfg.get("chat_id", ""))
        )
        self.interval = tk.StringVar(
            value=str(self.cfg.get("interval_min", 15))
        )
        self.threshold = tk.StringVar(
            value=str(round(float(self.cfg.get("deep_ratio", 0.6)) * 100))
        )
        self.tf_key = tk.StringVar(value=stored_key)
        self.tf_profile = tk.StringVar(
            value=self.cfg.get("tinyfish_profile_id", "")
        )
        self.tf_query = tk.StringVar(value="tai nghe")
        self.error_threshold = tk.StringVar(
            value=str(round(float(self.cfg.get("error_ratio", 0.8)) * 100))
        )

        self.status = tk.StringVar(
            value="Chưa chạy. Hãy cấu hình Telegram và chọn nguồn dữ liệu."
        )

        self._build()

    def _build(self):
        pad = {"padx": 12, "pady": 6}

        title = ttk.Label(
            self.root,
            text="CyanDeal Scanner 2.0",
            font=("Segoe UI", 18, "bold")
        )
        title.pack(anchor="w", padx=16, pady=(14, 2))

        ttk.Label(
            self.root,
            text="Trợ lý săn deal công nghệ · cảnh báo qua Telegram",
            foreground="#555"
        ).pack(anchor="w", padx=16)

        # 1. Telegram
        box = ttk.LabelFrame(
            self.root,
            text="1. Kết nối Telegram (nhập trên máy anh, không gửi cho Bé)"
        )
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
        ttk.Entry(
            box, textvariable=self.chat, width=64
        ).grid(row=1, column=1, sticky="ew", **pad)

        ttk.Button(
            box,
            text="Lưu & gửi tin nhắn thử",
            command=self.test_telegram
        ).grid(row=2, column=1, sticky="e", **pad)

        box.columnconfigure(1, weight=1)

        # 2. Feed
        feed = ttk.LabelFrame(
            self.root,
            text="2. Nguồn dữ liệu sản phẩm"
        )
        feed.pack(fill="x", **pad)

        ttk.Entry(
            feed, textvariable=self.feed_path
        ).grid(row=0, column=0, sticky="ew", **pad)

        ttk.Button(
            feed,
            text="Chọn file…",
            command=self.choose_feed
        ).grid(row=0, column=1, **pad)

        ttk.Button(
            feed,
            text="Nhập kết quả TinyFish…",
            command=self.import_tinyfish
        ).grid(row=0, column=2, **pad)

        ttk.Label(
            feed,
            text=(
                "Hỗ trợ CSV/JSON; hoặc dùng mục 3 để ứng dụng tự lấy "
                "dữ liệu Lazada qua TinyFish API."
            ),
            foreground="#315b36",
            wraplength=680
        ).grid(
            row=1, column=0, columnspan=3, sticky="w", **pad
        )

        feed.columnconfigure(0, weight=1)

        # 3. TinyFish
        live = ttk.LabelFrame(
            self.root,
            text="3. Quét Lazada tự động qua TinyFish API"
        )
        live.pack(fill="x", **pad)

        ttk.Label(
            live,
            text="TinyFish API Key (nhập tại máy anh)"
        ).grid(row=0, column=0, sticky="w", **pad)

        ttk.Entry(
            live, textvariable=self.tf_key, show="•", width=48
        ).grid(row=0, column=1, sticky="ew", **pad)

        ttk.Label(
            live, text="Profile ID đã lưu"
        ).grid(row=1, column=0, sticky="w", **pad)

        ttk.Entry(
            live, textvariable=self.tf_profile, width=48
        ).grid(row=1, column=1, sticky="ew", **pad)

        ttk.Label(
            live, text="Từ khóa Lazada"
        ).grid(row=2, column=0, sticky="w", **pad)

        ttk.Entry(
            live, textvariable=self.tf_query, width=48
        ).grid(row=2, column=1, sticky="ew", **pad)

        ttk.Button(
            live,
            text="Kiểm tra API key",
            command=self.test_tinyfish_api
        ).grid(row=3, column=0, sticky="w", **pad)

        ttk.Button(
            live,
            text="Lưu & quét thử Lazada",
            command=self.live_lazada_test
        ).grid(row=3, column=1, sticky="e", **pad)

        ttk.Label(
            live,
            text=(
                "Cần API key TinyFish riêng; không dùng được kết nối "
                "plugin ChatGPT thay cho API key. Không dán key vào chat."
            ),
            foreground="#8a4b08",
            wraplength=680
        ).grid(
            row=4, column=0, columnspan=2, sticky="w", **pad
        )

        live.columnconfigure(1, weight=1)

        # 4. Price rules
        rules = ttk.LabelFrame(
            self.root,
            text="4. Quy tắc cảnh báo"
        )
        rules.pack(fill="x", **pad)

        ttk.Label(
            rules, text="Giảm sâu từ (%)"
        ).grid(row=0, column=0, sticky="w", **pad)

        ttk.Entry(
            rules, textvariable=self.threshold, width=8
        ).grid(row=0, column=1, sticky="w", **pad)

        ttk.Label(
            rules, text="Nghi vấn lỗi giá từ (%)"
        ).grid(row=0, column=2, sticky="w", **pad)

        ttk.Entry(
            rules, textvariable=self.error_threshold, width=8
        ).grid(row=0, column=3, sticky="w", **pad)

        ttk.Label(
            rules, text="Chu kỳ quét (phút)"
        ).grid(row=1, column=0, sticky="w", **pad)

        ttk.Entry(
            rules, textvariable=self.interval, width=8
        ).grid(row=1, column=1, sticky="w", **pad)

        ttk.Label(
            rules,
            text=(
                "Mặc định: giảm sâu 60%, nghi vấn lỗi giá 80%. "
                "Cần ít nhất 3 lần ghi nhận trước khi cảnh báo."
            ),
            foreground="#555"
        ).grid(
            row=2, column=0, columnspan=4, sticky="w", **pad
        )

        # Controls
        controls = ttk.Frame(self.root)
        controls.pack(fill="x", **pad)

        ttk.Button(
            controls,
            text="Kiểm tra file dữ liệu",
            command=self.check_feed
        ).pack(side="left", padx=5)

        ttk.Button(
            controls,
            text="Bắt đầu theo dõi",
            command=self.start
        ).pack(side="left", padx=5)

        ttk.Button(
            controls,
            text="Dừng",
            command=self.stop
        ).pack(side="left", padx=5)

        # 5. Product list
        products_box = ttk.LabelFrame(
            self.root,
            text="5. Danh sách sản phẩm tìm được"
        )
        products_box.pack(
            fill="both",
            expand=True,
            padx=12,
            pady=6
        )

        columns = ("title", "price", "url")

        self.product_table = ttk.Treeview(
            products_box,
            columns=columns,
            show="headings",
            height=8
        )

        self.product_table.heading(
            "title", text="Tên sản phẩm"
        )
        self.product_table.heading(
            "price", text="Giá"
        )
        self.product_table.heading(
            "url", text="Đường dẫn"
        )

        self.product_table.column(
            "title", width=350, anchor="w"
        )
        self.product_table.column(
            "price", width=110, anchor="e"
        )
        self.product_table.column(
            "url", width=250, anchor="w"
        )

        scrollbar = ttk.Scrollbar(
            products_box,
            orient="vertical",
            command=self.product_table.yview
        )

        self.product_table.configure(
            yscrollcommand=scrollbar.set
        )

        self.product_table.pack(
            side="left",
            fill="both",
            expand=True
        )
        scrollbar.pack(
            side="right",
            fill="y"
        )

        ttk.Label(
            self.root,
            textvariable=self.status,
            wraplength=850,
            foreground="#174a75"
        ).pack(
            anchor="w",
            padx=18,
            pady=6
        )

        self.log = tk.Text(
            self.root,
            height=7,
            wrap="word",
            state="disabled"
        )
        self.log.pack(
            fill="both",
            expand=True,
            padx=16,
            pady=(4, 14)
        )

        self._log(
            "Lưu ý: đăng nhập Shopee/Lazada chỉ dùng khi có tích hợp "
            "nguồn dữ liệu được cấp quyền; không nhập mật khẩu vào ứng dụng này."
        )

    def _log(self, text: str):
        self.log.configure(state="normal")
        self.log.insert("end", text + "\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def _show_products(self, data: dict):
        """Display products from the loaded feed in the GUI."""
        for item in self.product_table.get_children():
            self.product_table.delete(item)

        count = 0

        for marketplace, products in data.items():
            for product in products:
                title = str(
                    product.get("title", "Không có tên")
                )

                price = product.get("price", 0)
                url = str(product.get("url", ""))

                try:
                    price_text = f"{float(price):,.0f} đ"
                except (TypeError, ValueError):
                    price_text = str(price)

                self.product_table.insert(
                    "",
                    "end",
                    values=(title, price_text, url)
                )

                count += 1

        self.status.set(
            f"Đang hiển thị {count} sản phẩm."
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
                    token_value
                    or load_secret(self.telegram_secret_path)
                ),
                "chat_id": self.chat.get().strip(),
                "deep_ratio": deep,
                "error_ratio": err,
                "interval_min": interval,
                "tinyfish_profile_id": self.tf_profile.get().strip()
            })

            self.cfg["tinyfish_api_key"] = (
                key_value or load_secret(self.secret_path)
            )

            save_config(self.cfg, self.config_path)
            return True

        except Exception as exc:
            messagebox.showerror(
                "Cấu hình chưa hợp lệ",
                str(exc)
            )
            return False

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
                "Telegram kết nối thành công. Anh đã nhận tin nhắn thử."
            )

            self._log(
                "Đã gửi tin nhắn thử Telegram thành công."
            )

            messagebox.showinfo(
                "Thành công",
                "Anh kiểm tra Telegram nhé."
            )

        except Exception as exc:
            self._log(f"Telegram lỗi: {exc}")
            messagebox.showerror(
                "Không gửi được",
                str(exc)
            )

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

            output = DATA_DIR / "products_tinyfish.json"

            output.write_text(
                json.dumps(
                    {market.lower(): converted[market.lower()]},
                    ensure_ascii=False,
                    indent=2
                ),
                encoding="utf-8"
            )

            self.feed_path.set(str(output))

            self._show_products({
                market.lower(): converted[market.lower()]
            })

            info = converted["_import_info"]

            self.status.set(
                f"Đã nhập {info['imported']} sản phẩm TinyFish vào feed."
            )

            self._log(self.status.get())

            for warning in info["skipped"]:
                self._log("Bỏ qua: " + warning)

            messagebox.showinfo(
                "Nhập TinyFish thành công",
                (
                    f"Đã nhập {info['imported']} sản phẩm. "
                    "File đã được chọn làm nguồn dữ liệu. "
                    "Kiểm tra file trước khi bắt đầu theo dõi."
                )
            )

        except Exception as exc:
            messagebox.showerror(
                "Không nhập được TinyFish",
                str(exc)
            )

    def test_tinyfish_api(self):
        if not self._save():
            return

        if not self.cfg.get("tinyfish_api_key"):
            messagebox.showwarning(
                "Thiếu API key",
                "Anh nhập TinyFish API key tại máy này trước nhé. Không gửi key qua chat."
            )
            return

        self.status.set("Đang kiểm tra API TinyFish…")
        self._log(
            "Đang kiểm tra API key bằng một lượt đọc trang thử an toàn."
        )

        def worker():
            try:
                title = TinyFishClient(
                    self.cfg["tinyfish_api_key"],
                    timeout=60
                ).test_connection()

                self.root.after(
                    0,
                    self.status.set,
                    "TinyFish API hoạt động. Đọc được trang thử: " + title
                )

                self.root.after(
                    0,
                    self._log,
                    "Kiểm tra API thành công; xác thực và nhận kết quả đọc trang đều hoạt động."
                )

                self.root.after(
                    0,
                    messagebox.showinfo,
                    "Kết nối thành công",
                    "TinyFish API hoạt động. Đã đọc được trang thử: " + title
                )

            except Exception as exc:
                self.root.after(
                    0,
                    self.status.set,
                    "Kiểm tra TinyFish API thất bại."
                )

                self.root.after(
                    0,
                    self._log,
                    "Kiểm tra TinyFish API: " + str(exc)
                )

                self.root.after(
                    0,
                    messagebox.showerror,
                    "Kiểm tra API thất bại",
                    str(exc)
                )

        threading.Thread(
            target=worker,
            daemon=True
        ).start()

    def live_lazada_test(self):
        if not self._save():
            return

        query = self.tf_query.get().strip() or "tai nghe"

        if not self.cfg.get("tinyfish_api_key"):
            messagebox.showwarning(
                "Thiếu API key",
                "Anh cần nhập TinyFish API key lấy từ TinyFish Console. Không gửi key qua chat."
            )
            return

        self.status.set(
            "Đang yêu cầu TinyFish quét Lazada…"
        )

        self._log(
            "Bắt đầu quét Lazada trực tiếp qua TinyFish API."
        )

        def worker():
            try:
                client = TinyFishClient(
                    self.cfg["tinyfish_api_key"]
                )

                products = client.search_products(
                    query,
                    self.cfg.get("tinyfish_profile_id", ""),
                    10
                )

                converted = convert_result(
                    {"products": products},
                    "lazada"
                )

                output = DATA_DIR / "products_tinyfish.json"

                output.write_text(
                    json.dumps(
                        {"lazada": converted["lazada"]},
                        ensure_ascii=False,
                        indent=2
                    ),
                    encoding="utf-8"
                )

                self.root.after(
                    0,
                    self.feed_path.set,
                    str(output)
                )

                self.root.after(
                    0,
                    self._show_products,
                    {"lazada": converted["lazada"]}
                )

                self.root.after(
                    0,
                    self.status.set,
                    f"Quét Lazada thành công: {len(converted['lazada'])} sản phẩm."
                )

                self.root.after(
                    0,
                    self._log,
                    f"TinyFish trả về {len(converted['lazada'])} sản phẩm; đã lưu feed."
                )

                for warning in converted["_import_info"]["skipped"]:
                    self.root.after(
                        0,
                        self._log,
                        "Bỏ qua: " + warning
                    )

            except Exception as exc:
                self.root.after(
                    0,
                    self.status.set,
                    "Quét Lazada thất bại."
                )

                self.root.after(
                    0,
                    self._log,
                    f"TinyFish: {exc}"
                )

                self.root.after(
                    0,
                    messagebox.showerror,
                    "Không quét được Lazada",
                    str(exc)
                )

        threading.Thread(
            target=worker,
            daemon=True
        ).start()

    def check_feed(self):
        try:
            data = load_feed(
                self.feed_path.get(),
                self.cfg.get("marketplaces", ["shopee", "lazada"])
            )

            counts = ", ".join(
                f"{m}: {len(items)} sản phẩm"
                for m, items in data.items()
            )

            self._show_products(data)

            self.status.set(
                "Đọc dữ liệu thành công: " + counts
            )

            self._log(self.status.get())

        except Exception as exc:
            messagebox.showerror(
                "File dữ liệu có lỗi",
                str(exc)
            )

    def start(self):
        if self.running:
            return

        if not self._save():
            return

        try:
            validate_start_mode(
                self.cfg,
                self.feed_path.get()
            )

        except Exception as exc:
            messagebox.showerror(
                "Chưa đủ điều kiện theo dõi",
                (
                    f"{exc}\n\n"
                    "Hãy cấu hình Telegram và chọn CSV/JSON, "
                    "hoặc nhập API key TinyFish để quét Lazada trực tiếp."
                )
            )
            return

        self.running = True
        self.scan_query = self.tf_query.get().strip() or "tai nghe"

        self.worker = threading.Thread(
            target=self._loop,
            daemon=True
        )
        self.worker.start()

        self.status.set(
            "Đang theo dõi. Có thể bấm Dừng bất cứ lúc nào."
        )

    def stop(self):
        self.running = False

        self.status.set(
            "Đã yêu cầu dừng sau lượt quét hiện tại."
        )

    def _loop(self):
        engine = PriceEngine(
            DATA_DIR / "history.db"
        )

        while self.running:
            try:
                if self.cfg.get("tinyfish_api_key"):
                    products = TinyFishClient(
                        self.cfg["tinyfish_api_key"]
                    ).search_products(
                        self.scan_query,
                        self.cfg.get("tinyfish_profile_id", ""),
                        10
                    )

                    converted = convert_result(
                        {"products": products},
                        "lazada"
                    )

                    live_path = DATA_DIR / "products_tinyfish.json"

                    live_path.write_text(
                        json.dumps(
                            {"lazada": converted["lazada"]},
                            ensure_ascii=False,
                            indent=2
                        ),
                        encoding="utf-8"
                    )

                    self.root.after(
                        0,
                        self.feed_path.set,
                        str(live_path)
                    )

                    data = {
                        "lazada": load_feed(
                            live_path,
                            ["lazada"]
                        ).get("lazada", [])
                    }

                    self.root.after(
                        0,
                        self._show_products,
                        data
                    )

                    self.root.after(
                        0,
                        self._log,
                        f"TinyFish cập nhật {len(converted['lazada'])} sản phẩm Lazada."
                    )

                else:
                    data = load_feed(
                        self.feed_path.get(),
                        self.cfg.get("marketplaces", ["shopee", "lazada"])
                    )

                    self.root.after(
                        0,
                        self._show_products,
                        data
                    )

                collectors = {
                    m: (lambda items=items: items)
                    for m, items in data.items()
                }

                results, alerts = run_marketplaces(
                    collectors,
                    engine,
                    min_drop_ratio=self.cfg["deep_ratio"],
                    error_ratio=self.cfg["error_ratio"],
                    cooldown_hours=self.cfg["cooldown_hours"],
                    max_alerts=self.cfg["max_alert_per_scan"],
                    min_price=self.cfg["min_price"]
                )

                for result in results:
                    self.root.after(
                        0,
                        self._log,
                        (
                            f"{result.marketplace}: {result.status}, "
                            f"{result.products_seen} sản phẩm, "
                            f"{result.alerts} cảnh báo"
                        )
                    )

                for alert in alerts:
                    kind = (
                        "⚠️ NGHI VẤN LỖI GIÁ"
                        if alert["alert_type"] == "price_error_suspected"
                        else "🔥 GIẢM SÂU"
                    )

                    message = (
                        f"{kind}\n"
                        f"{alert['title']}\n"
                        f"Giá tham chiếu: {alert['old_price']:,}đ\n"
                        f"Giá hiện tại: {alert['price']:,}đ\n"
                        f"Giảm: {alert['drop_ratio']:.1%}\n"
                        f"{alert['url']}"
                    )

                    send_message(
                        self.cfg["bot_token"],
                        self.cfg["chat_id"],
                        message
                    )

                    self.root.after(
                        0,
                        self._log,
                        "Đã gửi cảnh báo: " + alert["title"]
                    )

            except Exception as exc:
                self.root.after(
                    0,
                    self._log,
                    f"Lỗi lượt quét: {exc}"
                )

            for _ in range(
                max(60, int(self.cfg["interval_min"]) * 60)
            ):
                if not self.running:
                    break

                time.sleep(1)

        self.root.after(
            0,
            self.status.set,
            "Đã dừng theo dõi."
        )


if __name__ == "__main__":
    root = tk.Tk()
    CyanDealApp(root)
    root.mainloop()
