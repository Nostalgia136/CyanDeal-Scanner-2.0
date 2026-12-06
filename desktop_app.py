
"""CyanDeal Scanner 2.0 - Vietnamese desktop control panel."""
from __future__ import annotations

import json
import threading
import time
import sys
import webbrowser
from pathlib import Path
from urllib.parse import urlparse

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
        root.geometry("900x820")
        root.minsize(680, 600)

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
        self.stop_event = threading.Event()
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
            value="Sẵn sàng. Hãy kiểm tra cấu hình rồi bấm BẮT ĐẦU QUÉT."
        )
        self.product_count = tk.StringVar(value="0 sản phẩm")
        self.scan_button_text = tk.StringVar(value="▶ BẮT ĐẦU QUÉT")

        self._build()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    # ---------------------------------------------------------
    # Build interface
    # ---------------------------------------------------------

    def _build(self):
        pad = {"padx": 12, "pady": 5}

        # Khung cuộn toàn bộ giao diện
        outer = ttk.Frame(self.root)
        outer.pack(fill="both", expand=True)

        canvas = tk.Canvas(
            outer,
            highlightthickness=0,
            borderwidth=0
        )

        page_scrollbar = ttk.Scrollbar(
            outer,
            orient="vertical",
            command=canvas.yview
        )

        canvas.configure(yscrollcommand=page_scrollbar.set)

        page_scrollbar.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)

        content = ttk.Frame(canvas, padding=(0, 0, 0, 8))

        page_window = canvas.create_window(
            (0, 0),
            window=content,
            anchor="nw"
        )

        def update_scroll_region(_event=None):
            canvas.configure(scrollregion=canvas.bbox("all"))

        def update_content_width(event):
            canvas.itemconfigure(page_window, width=event.width)

        content.bind("<Configure>", update_scroll_region)
        canvas.bind("<Configure>", update_content_width)

        # Cuộn chuột: bảng sản phẩm và nhật ký cuộn riêng,
        # các khu vực còn lại cuộn toàn bộ trang.
        def mouse_wheel(event):
            widget = self.root.winfo_containing(
                event.x_root,
                event.y_root
            )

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
                delta = getattr(event, "delta", 0)
                amount = -int(delta / 120)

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

        # 1. Tiêu đề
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

        # 2. Telegram
        box = ttk.LabelFrame(content, text="1. Kết nối Telegram")
        box.pack(fill="x", **pad)

        ttk.Label(box, text="Bot Token").grid(
            row=0, column=0, sticky="w", **pad
        )

        ttk.Entry(
            box,
            textvariable=self.token,
            show="•",
            width=64
        ).grid(row=0, column=1, sticky="ew", **pad)

        ttk.Label(box, text="Chat ID").grid(
            row=1, column=0, sticky="w", **pad
        )

        ttk.Entry(
            box,
            textvariable=self.chat,
            width=64
        ).grid(row=1, column=1, sticky="ew", **pad)

        ttk.Button(
            box,
            text="Lưu & gửi tin nhắn thử",
            command=self.test_telegram
        ).grid(row=2, column=1, sticky="e", **pad)

        box.columnconfigure(1, weight=1)

        # 3. Feed
        feed = ttk.LabelFrame(
            content,
            text="2. Nguồn dữ liệu sản phẩm"
        )
        feed.pack(fill="x", **pad)

        ttk.Entry(
            feed,
            textvariable=self.feed_path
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
            row=1,
            column=0,
            columnspan=3,
            sticky="w",
            **pad
        )

        feed.columnconfigure(0, weight=1)

        # 4. TinyFish
        live = ttk.LabelFrame(
            content,
            text="3. Quét Lazada tự động qua TinyFish API"
        )
        live.pack(fill="x", **pad)

        ttk.Label(
            live,
            text="TinyFish API Key"
        ).grid(row=0, column=0, sticky="w", **pad)

        ttk.Entry(
            live,
            textvariable=self.tf_key,
            show="•",
            width=48
        ).grid(row=0, column=1, sticky="ew", **pad)

        ttk.Label(
            live,
            text="Profile ID đã lưu"
        ).grid(row=1, column=0, sticky="w", **pad)

        ttk.Entry(
            live,
            textvariable=self.tf_profile,
            width=48
        ).grid(row=1, column=1, sticky="ew", **pad)

        ttk.Label(
            live,
            text="Từ khóa Lazada"
        ).grid(row=2, column=0, sticky="w", **pad)

        ttk.Entry(
            live,
            textvariable=self.tf_query,
            width=48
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
                "Cần API key TinyFish riêng. Không dán key vào chat. "
                "Nếu gặp CAPTCHA hoặc chặn truy cập, ứng dụng sẽ báo lỗi."
            ),
            foreground="#8a4b08",
            wraplength=680
        ).grid(
            row=4,
            column=0,
            columnspan=2,
            sticky="w",
            **pad
        )

        live.columnconfigure(1, weight=1)

        # 5. Quy tắc giá
        rules = ttk.LabelFrame(
            content,
            text="4. Quy tắc cảnh báo"
        )
        rules.pack(fill="x", **pad)

        ttk.Label(
            rules,
            text="Giảm sâu từ (%)"
        ).grid(row=0, column=0, sticky="w", **pad)

        ttk.Entry(
            rules,
            textvariable=self.threshold,
            width=8
        ).grid(row=0, column=1, sticky="w", **pad)

        ttk.Label(
            rules,
            text="Nghi vấn lỗi giá từ (%)"
        ).grid(row=0, column=2, sticky="w", **pad)

        ttk.Entry(
            rules,
            textvariable=self.error_threshold,
            width=8
        ).grid(row=0, column=3, sticky="w", **pad)

        ttk.Label(
            rules,
            text="Chu kỳ quét (phút)"
        ).grid(row=1, column=0, sticky="w", **pad)

        ttk.Entry(
            rules,
            textvariable=self.interval,
            width=8
        ).grid(row=1, column=1, sticky="w", **pad)

        ttk.Label(
            rules,
            text=(
                "Mặc định: giảm sâu 60%, nghi vấn lỗi giá 80%. "
                "Cần ít nhất 2 lần ghi nhận trước đó để so sánh giá."
            ),
            foreground="#555"
        ).grid(
            row=2,
            column=0,
            columnspan=4,
            sticky="w",
            **pad
        )

        # 6. Điều khiển
        controls = ttk.LabelFrame(
            content,
            text="5. Điều khiển quét"
        )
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
            control_row,
            text="Kiểm tra file dữ liệu",
            command=self.check_feed
        ).pack(side="left", padx=5)

        self.progress = ttk.Progressbar(
            controls,
            mode="indeterminate",
            length=400
        )
        self.progress.pack(fill="x", padx=15, pady=(3, 8))

        status_frame = ttk.Frame(controls)
        status_frame.pack(fill="x", padx=12, pady=(0, 8))

        ttk.Label(
            status_frame,
            textvariable=self.status,
            foreground="#174a75",
            wraplength=650
        ).pack(side="left", fill="x", expand=True)

        ttk.Label(
            status_frame,
            textvariable=self.product_count,
            font=("Segoe UI", 10, "bold")
        ).pack(side="right", padx=8)

        # 7. Danh sách sản phẩm
        products_box = ttk.LabelFrame(
            content,
            text="6. Danh sách sản phẩm tìm được (nhấp đúp để mở link)"
        )
        products_box.pack(
            fill="both",
            expand=True,
            padx=12,
            pady=6
        )

        columns = ("market", "title", "price", "url")

        self.product_table = ttk.Treeview(
            products_box,
            columns=columns,
            show="headings",
            height=10
        )

        self.product_table.heading("market", text="Sàn")
        self.product_table.heading("title", text="Tên sản phẩm")
        self.product_table.heading("price", text="Giá")
        self.product_table.heading("url", text="Đường dẫn")

        self.product_table.column(
            "market",
            width=75,
            anchor="center"
        )
        self.product_table.column(
            "title",
            width=300,
            anchor="w"
        )
        self.product_table.column(
            "price",
            width=110,
            anchor="e"
        )
        self.product_table.column(
            "url",
            width=280,
            anchor="w"
        )

        product_scrollbar = ttk.Scrollbar(
            products_box,
            orient="vertical",
            command=self.product_table.yview
        )

        self.product_table.configure(
            yscrollcommand=product_scrollbar.set
        )

        self.product_table.pack(
            side="left",
            fill="both",
            expand=True
        )
        product_scrollbar.pack(side="right", fill="y")

        self.product_table.bind(
            "<Double-1>",
            self.open_selected_product
        )

        # 8. Nhật ký
        log_box = ttk.LabelFrame(
            content,
            text="7. Nhật ký hoạt động"
        )
        log_box.pack(
            fill="both",
            expand=True,
            padx=12,
            pady=6
        )

        log_frame = ttk.Frame(log_box)
        log_frame.pack(fill="both", expand=True, padx=8, pady=8)

        self.log = tk.Text(
            log_frame,
            height=6,
            wrap="word",
            state="disabled"
        )

        log_scrollbar = ttk.Scrollbar(
            log_frame,
            orient="vertical",
            command=self.log.yview
        )

        self.log.configure(yscrollcommand=log_scrollbar.set)

        self.log.pack(side="left", fill="both", expand=True)
        log_scrollbar.pack(side="right", fill="y")

        self._log("CyanDeal đã khởi động.")
        self._log(
            "Lưu ý: TinyFish hiện quét Lazada tự động. "
            "Shopee chỉ đọc được khi có nguồn feed phù hợp."
        )

    # ---------------------------------------------------------
    # Safe UI helpers
    # ---------------------------------------------------------

    def _post(self, callback, *args):
        """Schedule a GUI update from a worker thread."""
        try:
            self.root.after(0, callback, *args)
        except (tk.TclError, RuntimeError):
            pass

    def _set_status(self, message: str):
        self.status.set(message)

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
                title = str(product.get("title", "Không có tên"))
                price = product.get("price", 0)
                url = str(product.get("url", ""))

                try:
                    price_text = f"{float(price):,.0f} đ"
                except (TypeError, ValueError):
                    price_text = str(price)

                self.product_table.insert(
                    "",
                    "end",
                    values=(
                        marketplace.upper(),
                        title,
                        price_text,
                        url
                    )
                )
                count += 1

        self.product_count.set(f"{count} sản phẩm")

    def open_selected_product(self, _event=None):
        """Open the selected product URL in the default browser."""
        selected = self.product_table.selection()

        if not selected:
            return

        values = self.product_table.item(selected[0], "values")

        if len(values) < 4:
            return

        url = str(values[3]).strip()
        parsed = urlparse(url)

        if parsed.scheme not in ("http", "https") or not parsed.netloc:
            messagebox.showwarning(
                "Link không hợp lệ",
                "Sản phẩm này không có đường dẫn HTTP/HTTPS hợp lệ."
            )
            return

        webbrowser.open(url)

    # ---------------------------------------------------------
    # Configuration
    # ---------------------------------------------------------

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
                "Telegram kết nối thành công. Đã nhận tin nhắn thử."
            )
            self._log("Đã gửi tin nhắn thử Telegram thành công.")

            messagebox.showinfo(
                "Thành công",
                "Anh kiểm tra Telegram nhé."
            )

        except Exception as exc:
            self._log(f"Telegram lỗi: {exc}")
            messagebox.showerror("Không gửi được", str(exc))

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
                (
                    f"Đã nhập {info['imported']} sản phẩm. "
                    "File đã được chọn làm nguồn dữ liệu."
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
                "Anh nhập TinyFish API key tại máy này trước nhé."
            )
            return

        self.status.set("Đang kiểm tra API TinyFish…")
        self.progress.start(10)
        self._log("Đang kiểm tra API TinyFish.")

        def worker():
            try:
                title = TinyFishClient(
                    self.cfg["tinyfish_api_key"],
                    timeout=60
                ).test_connection()

                self._post(
                    self._set_status,
                    "TinyFish API hoạt động. Đọc được: " + title
                )
                self._post(
                    self._log,
                    "Kiểm tra API TinyFish thành công."
                )
                self._post(
                    messagebox.showinfo,
                    "Kết nối thành công",
                    "TinyFish API hoạt động. Đã đọc được trang thử: " + title
                )

            except Exception as exc:
                self._post(
                    self._set_status,
                    "Kiểm tra TinyFish API thất bại."
                )
                self._post(
                    self._log,
                    "Kiểm tra TinyFish API: " + str(exc)
                )
                self._post(
                    messagebox.showerror,
                    "Kiểm tra API thất bại",
                    str(exc)
                )

            finally:
                self._post(self.progress.stop)

        threading.Thread(target=worker, daemon=True).start()

    def live_lazada_test(self):
        if self.running:
            messagebox.showwarning(
                "Đang theo dõi",
                "Anh hãy dừng lượt theo dõi trước khi chạy thử riêng."
            )
            return

        if not self._save():
            return

        query = self.tf_query.get().strip() or "tai nghe"

        if not self.cfg.get("tinyfish_api_key"):
            messagebox.showwarning(
                "Thiếu API key",
                "Anh cần nhập TinyFish API key tại máy này."
            )
            return

        self.status.set("Đang kết nối TinyFish và quét Lazada…")
        self.progress.start(10)
        self._log(f"Bắt đầu quét thử Lazada với từ khóa: {query}")

        def worker():
            try:
                client = TinyFishClient(self.cfg["tinyfish_api_key"])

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

                self._post(self.feed_path.set, str(output))
                self._post(
                    self._show_products,
                    {"lazada": converted["lazada"]}
                )

                self._post(
                    self._set_status,
                    f"Quét thử thành công: {len(converted['lazada'])} sản phẩm Lazada."
                )
                self._post(
                    self._log,
                    f"Quét thử hoàn tất. Tìm thấy {len(converted['lazada'])} sản phẩm."
                )

                for warning in converted["_import_info"]["skipped"]:
                    self._post(self._log, "Bỏ qua: " + warning)

            except Exception as exc:
                self._post(
                    self._set_status,
                    "Quét thử Lazada thất bại."
                )
                self._post(self._log, f"Lỗi TinyFish: {exc}")
                self._post(
                    messagebox.showerror,
                    "Không quét được Lazada",
                    str(exc)
                )

            finally:
                self._post(self.progress.stop)

        threading.Thread(target=worker, daemon=True).start()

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

        if not self._save():
            return

        try:
            mode = validate_start_mode(
                self.cfg,
                self.feed_path.get()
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

        # Lưu lại giá trị giao diện trước khi chạy luồng nền.
        self.scan_query = self.tf_query.get().strip() or "tai nghe"
        self.scan_feed_path = self.feed_path.get()
        self.scan_config = dict(self.cfg)
        self.scan_mode = mode

        self.scan_button_text.set("■ DỪNG QUÉT")
        self.status.set("Đang khởi động lượt quét đầu tiên…")
        self.progress.start(10)

        self._log("----------------------------------------")
        self._log("ĐÃ BẮT ĐẦU THEO DÕI.")
        self._log(f"Chế độ dữ liệu: {mode.upper()}")

        if mode == "tinyfish":
            self._log(f"Từ khóa Lazada: {self.scan_query}")
            self._log("TinyFish sẽ lấy tối đa 10 sản phẩm mỗi lượt.")
        else:
            self._log(f"Đọc feed: {self.scan_feed_path}")

        self.worker = threading.Thread(
            target=self._loop,
            daemon=True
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
    # Background scan loop
    # ---------------------------------------------------------

    def _loop(self):
        try:
            engine = PriceEngine(DATA_DIR / "history.db")
            cfg = self.scan_config

            while not self.stop_event.is_set():
                try:
                    if self.scan_mode == "tinyfish":
                        self._post(
                            self._set_status,
                            "Đang kết nối TinyFish, quét Lazada…"
                        )
                        self._post(
                            self._log,
                            "Đang gửi yêu cầu tìm kiếm đến TinyFish."
                        )

                        products = TinyFishClient(
                            cfg["tinyfish_api_key"]
                        ).search_products(
                            self.scan_query,
                            cfg.get("tinyfish_profile_id", ""),
                            10
                        )

                        if self.stop_event.is_set():
                            break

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

                        data = {
                            "lazada": load_feed(
                                live_path,
                                ["lazada"]
                            ).get("lazada", [])
                        }

                        self._post(
                            self.feed_path.set,
                            str(live_path)
                        )

                        self._post(
                            self._log,
                            f"TinyFish tìm thấy {len(data['lazada'])} sản phẩm Lazada."
                        )

                    else:
                        self._post(
                            self._set_status,
                            "Đang đọc file dữ liệu sản phẩm…"
                        )

                        data = load_feed(
                            self.scan_feed_path,
                            cfg.get("marketplaces", ["shopee", "lazada"])
                        )

                    if self.stop_event.is_set():
                        break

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

                        message = (
                            f"{kind}\n"
                            f"{alert['title']}\n"
                            f"Giá tham chiếu: {alert['old_price']:,}đ\n"
                            f"Giá hiện tại: {alert['price']:,}đ\n"
                            f"Giảm: {alert['drop_ratio']:.1%}\n"
                            f"{alert['url']}"
                        )

                        try:
                            send_message(
                                cfg["bot_token"],
                                cfg["chat_id"],
                                message,
                                url=alert.get("url", "")
                            )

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
                            f"{total_alerts} cảnh báo đã gửi Telegram. "
                            f"Chờ lượt tiếp theo."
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
                    self._post(
                        self._log,
                        f"LỖI LƯỢT QUÉT: {exc}"
                    )

                if self.stop_event.is_set():
                    break

                interval_seconds = max(
                    60,
                    int(cfg["interval_min"]) * 60
                )

                self._post(
                    self._log,
                    f"Chờ {int(interval_seconds / 60)} phút trước lượt quét tiếp theo."
                )

                self._post(
                    self._set_status,
                    (
                        f"Đã hoàn tất lượt quét. "
                        f"Chờ {int(interval_seconds / 60)} phút để quét tiếp."
                    )
                )

                # Event.wait cho phép dừng ngay trong thời gian chờ.
                if self.stop_event.wait(interval_seconds):
                    break

        except Exception as exc:
            self._post(
                self._log,
                f"LỖI CHƯƠNG TRÌNH: {exc}"
            )

        finally:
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
