"""CyanDeal Scanner 2.0 — Telegram-only deal channel monitor."""
from __future__ import annotations

import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk

from app_paths import user_data_dir
from config_store import load_config, save_config
from secret_store import load_secret, save_secret
from telegram_channel_watcher import ChannelSource, TelegramChannelWatcher
from telegram_sender import send_message

POLL_SECONDS = 30
DATA_DIR = user_data_dir()


def validate_start_mode(config: dict) -> str:
    """The Telegram Edition has one mode and never requires a marketplace feed."""
    if not config.get("bot_token") or not config.get("chat_id"):
        raise ValueError("Cần cấu hình Bot Token và Chat ID Telegram trước khi theo dõi.")
    return "telegram_only"


class CyanDealApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        root.title("CyanDeal Scanner 2.0 — Telegram Edition")
        root.geometry("980x700")
        root.minsize(780, 560)

        self.config_path = DATA_DIR / "config.json"
        self.token_path = DATA_DIR / "telegram_bot_token.dpapi"
        self.cfg = load_config(self.config_path)
        legacy_token = str(self.cfg.get("bot_token", "") or "")
        if legacy_token and not self.token_path.exists():
            save_secret(legacy_token, self.token_path)
        self.token = tk.StringVar(value=load_secret(self.token_path) or legacy_token)
        self.chat = tk.StringVar(value=str(self.cfg.get("chat_id", "") or ""))
        self.error_chat = tk.StringVar(value=str(self.cfg.get("error_chat_id", "") or ""))
        self.status = tk.StringVar(value="Sẵn sàng. Cấu hình Telegram rồi bấm BẮT ĐẦU THEO DÕI.")
        self.channel_status = tk.StringVar(value="Nguồn Telegram: Chưa kiểm tra")
        self.channel_details = tk.StringVar(value="Quản lý kênh trực tiếp; chu kỳ quét khoảng 30 giây.")
        self.running = False
        self.stop_event = threading.Event()
        self.worker = None
        self.check_running = False
        self.channel_config = [dict(item) for item in self.cfg.get("telegram_channels", [])]
        self.validated_channel = None
        self.watcher = TelegramChannelWatcher(
            DATA_DIR / "channel_watch_state.json",
            channels=self._enabled_sources(),
        )

        self._build()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self._restore_diagnostics()
        self._log("CyanDeal Telegram Edition đã khởi động.")
        self._log("Không sử dụng TinyFish, không quét sàn và không phân tích link sản phẩm.")

    def _build(self):
        # Put the complete settings page inside a scrollable canvas so it remains
        # usable on smaller displays and at higher Windows display scaling.
        page = ttk.Frame(self.root)
        page.pack(fill="both", expand=True)
        canvas = tk.Canvas(page, highlightthickness=0)
        page_scroll = ttk.Scrollbar(page, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=page_scroll.set)
        page_scroll.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)

        outer = ttk.Frame(canvas, padding=12)
        page_window = canvas.create_window((0, 0), window=outer, anchor="nw")

        def update_scroll_region(_event=None):
            canvas.configure(scrollregion=canvas.bbox("all"))

        def fit_page_width(event):
            canvas.itemconfigure(page_window, width=event.width)

        outer.bind("<Configure>", update_scroll_region)
        canvas.bind("<Configure>", fit_page_width)

        def scroll_target(event):
            # The journal must scroll independently; the page scroll handles
            # the mouse wheel everywhere else.
            widget = event.widget
            while widget is not None:
                if widget is getattr(self, "log", None):
                    return self.log
                widget = getattr(widget, "master", None)
            return canvas

        def scroll_anywhere(event):
            target = scroll_target(event)
            if getattr(event, "delta", 0):
                target.yview_scroll(int(-event.delta / 120), "units")
            elif getattr(event, "num", None) == 4:
                target.yview_scroll(-3, "units")
            elif getattr(event, "num", None) == 5:
                target.yview_scroll(3, "units")
            return "break"

        canvas.bind_all("<MouseWheel>", scroll_anywhere)
        canvas.bind_all("<Button-4>", scroll_anywhere)
        canvas.bind_all("<Button-5>", scroll_anywhere)

        ttk.Label(outer, text="CyanDeal Scanner 2.0", font=("Segoe UI", 20, "bold")).pack(anchor="w")
        ttk.Label(
            outer, text="Theo dõi deal công nghệ từ các kênh Telegram · Không cần TinyFish",
            foreground="#555"
        ).pack(anchor="w", pady=(0, 12))

        connection = ttk.LabelFrame(outer, text="1. Kết nối Telegram", padding=10)
        connection.pack(fill="x", pady=5)
        self._field(connection, "Bot Token", self.token, 0, secret=True)
        self._field(connection, "Chat ID nhóm chính", self.chat, 1)
        self._field(connection, "Chat ID nhóm lỗi giá (tùy chọn)", self.error_chat, 2)
        buttons = ttk.Frame(connection)
        buttons.grid(row=3, column=1, sticky="e", pady=6)
        ttk.Button(buttons, text="Lưu cấu hình", command=self._save).pack(side="left", padx=4)
        ttk.Button(buttons, text="Lưu & gửi tin thử", command=self.test_telegram).pack(side="left", padx=4)
        ttk.Label(
            connection,
            text="Thêm bot vào nhóm và cấp quyền gửi tin. Nếu để trống nhóm lỗi giá, cảnh báo sẽ gửi vào nhóm chính.",
            foreground="#555", wraplength=760
        ).grid(row=4, column=0, columnspan=2, sticky="w", pady=4)
        connection.columnconfigure(1, weight=1)

        manager = ttk.LabelFrame(outer, text="2. QUẢN LÝ KÊNH TELEGRAM", padding=10)
        manager.pack(fill="x", pady=5)
        self.channel_listbox = tk.Listbox(manager, height=7, exportselection=False)
        self.channel_listbox.grid(row=0, column=0, columnspan=3, sticky="nsew", padx=5, pady=5)
        manager_buttons = ttk.Frame(manager)
        manager_buttons.grid(row=1, column=0, columnspan=3, sticky="w", padx=5, pady=3)
        ttk.Button(manager_buttons, text="Bật / Tắt kênh chọn", command=self.toggle_selected_channel).pack(side="left", padx=(0, 8))
        ttk.Button(manager_buttons, text="Xóa kênh chọn", command=self.delete_selected_channel).pack(side="left")
        ttk.Label(manager, text="Username hoặc link Telegram:").grid(row=2, column=0, columnspan=3, sticky="w", padx=5, pady=(8, 2))
        self.new_channel = tk.StringVar()
        self.new_channel.trace_add("write", self._on_new_channel_changed)
        ttk.Entry(manager, textvariable=self.new_channel).grid(row=3, column=0, sticky="ew", padx=5, pady=3)
        self.channel_test_button = ttk.Button(manager, text="1. Kiểm tra kênh", command=self.check_one_channel)
        self.channel_test_button.grid(row=3, column=1, padx=5, pady=3)
        self.channel_add_button = ttk.Button(manager, text="2. Thêm kênh", command=self.add_checked_channel, state="disabled")
        self.channel_add_button.grid(row=3, column=2, padx=5, pady=3)
        self.channel_test_result = tk.StringVar(value="Kiểm tra kênh trước; chỉ kênh đọc được và chưa có trong danh sách mới được thêm.")
        ttk.Label(manager, textvariable=self.channel_test_result, foreground="#174a75", wraplength=820).grid(
            row=4, column=0, columnspan=3, sticky="w", padx=5, pady=4
        )
        manager.columnconfigure(0, weight=1)
        manager.columnconfigure(1, weight=0)
        manager.columnconfigure(2, weight=0)
        self._refresh_channel_list()

        rules = ttk.LabelFrame(outer, text="2. Quy tắc nhận deal", padding=10)
        rules.pack(fill="x", pady=5)
        ttk.Label(
            rules,
            text="NHÓM DEAL CYAN: Chuyển bài khi nhận diện được sản phẩm công nghệ/phụ kiện "
                 "hoặc có link sản phẩm từ sàn được hỗ trợ."
        ).pack(anchor="w")
        ttk.Label(
            rules,
            text="Không yêu cầu bài phải có phần trăm giảm, giá tiền, voucher hay từ khóa sale/deal."
        ).pack(anchor="w")
        ttk.Label(
            rules,
            text="Loại bài viral không liên quan; sản phẩm ngoài nhóm công nghệ/phụ kiện chỉ được nhận "
                 "khi có link sản phẩm sàn hợp lệ."
        ).pack(anchor="w")
        ttk.Separator(rules, orient="horizontal").pack(fill="x", pady=6)
        ttk.Label(rules, text="NHÓM LỖI GIÁ: Giữ bộ lọc riêng — giảm từ 50% hoặc có cụm từ/kèo "
                              "cực mạnh; bài sản phẩm phù hợp có từ 50 bình luận cũng được xem xét.").pack(anchor="w")
        ttk.Label(
            rules,
            text="Phần trăm mã/voucher đã sử dụng không tính là phần trăm giảm giá. "
                 "Nếu chưa cấu hình Chat ID lỗi giá, cảnh báo sẽ gửi về nhóm chính."
        ).pack(anchor="w")

        controls = ttk.LabelFrame(outer, text="3. Điều khiển theo dõi", padding=10)
        controls.pack(fill="x", pady=5)
        row = ttk.Frame(controls)
        row.pack(fill="x")
        self.scan_button = ttk.Button(row, text="▶ BẮT ĐẦU THEO DÕI", command=self.toggle_scan)
        self.scan_button.pack(side="left", padx=(0, 8))
        self.check_button = ttk.Button(row, text="Kiểm tra các kênh đang bật", command=self.check_channels)
        self.check_button.pack(side="left")
        ttk.Label(controls, text="Quét toàn bộ các kênh đang bật (ON) trong danh sách.", foreground="#555").pack(anchor="w", pady=(8, 0))
        ttk.Label(controls, textvariable=self.status, foreground="#174a75", wraplength=820).pack(anchor="w", pady=(8, 0))
        ttk.Label(controls, textvariable=self.channel_status, font=("Segoe UI", 10, "bold")).pack(anchor="w", pady=(8, 0))
        ttk.Label(controls, textvariable=self.channel_details, foreground="#555", wraplength=860).pack(anchor="w")

        log_box = ttk.LabelFrame(outer, text="4. Nhật ký hoạt động", padding=8)
        log_box.pack(fill="both", expand=True, pady=5)
        log_frame = ttk.Frame(log_box)
        log_frame.pack(fill="both", expand=True)
        self.log = tk.Text(
            log_frame, height=12, wrap="word", state="disabled",
            font=("Consolas", 9), yscrollcommand=None
        )
        # Use a dedicated, high-visibility classic scrollbar for the journal.
        log_scroll = tk.Scrollbar(
            log_frame, orient="vertical", command=self.log.yview,
            width=16, relief="flat", borderwidth=0,
            troughcolor="#e5e7eb", background="#9ca3af",
            activebackground="#6b7280"
        )
        self.log.configure(yscrollcommand=log_scroll.set)
        self.log.pack(side="left", fill="both", expand=True)
        log_scroll.pack(side="right", fill="y")

        ttk.Label(
            outer,
            text="Lưu ý: Đây là theo dõi gần realtime qua trang xem trước công khai Telegram, không phải Telegram Push. CyanDeal phải mở và đang theo dõi.",
            foreground="#777", wraplength=900
        ).pack(anchor="w", pady=(5, 0))

    @staticmethod
    def _field(parent, label, variable, row, secret=False):
        ttk.Label(parent, text=label).grid(row=row, column=0, sticky="w", padx=5, pady=5)
        ttk.Entry(parent, textvariable=variable, show="•" if secret else "").grid(
            row=row, column=1, sticky="ew", padx=5, pady=5
        )

    def _log(self, message):
        stamp = time.strftime("%H:%M:%S")
        self.log.configure(state="normal")
        self.log.insert("end", f"[{stamp}] {message}\n")
        self.log.see("end")
        self.log.configure(state="disabled")

    def _save(self):
        token = self.token.get().strip()
        chat = self.chat.get().strip()
        error_chat = self.error_chat.get().strip()
        if not token or not chat:
            messagebox.showwarning("Thiếu cấu hình", "Anh cần nhập Bot Token và Chat ID nhóm chính.")
            return False
        self.cfg["bot_token"] = token
        self.cfg["chat_id"] = chat
        self.cfg["error_chat_id"] = error_chat
        self.cfg["telegram_channels"] = [dict(x) for x in self.channel_config]
        # Retain only Telegram-related settings in the active configuration.
        for key in ("tinyfish_api_key", "tinyfish_profile_id", "product_chat_ids", "priority_keywords"):
            self.cfg.pop(key, None)
        try:
            save_secret(token, self.token_path)
            save_config(self.cfg, self.config_path)
        except Exception as exc:
            messagebox.showerror("Không lưu được cấu hình", str(exc))
            return False
        self._log("Đã lưu cấu hình Telegram.")
        self.status.set("Đã lưu cấu hình Telegram.")
        return True

    def _enabled_sources(self):
        return tuple(ChannelSource(x["username"], x["label"]) for x in self.channel_config if x.get("enabled"))

    def _refresh_channel_list(self):
        if not hasattr(self, "channel_listbox"):
            return
        self.channel_listbox.delete(0, "end")
        for item in self.channel_config:
            state = "ĐANG BẬT" if item.get("enabled") else "ĐÃ TẮT"
            self.channel_listbox.insert("end", f"{'●' if item.get('enabled') else '○'} {state}  @{item['username']} — {item['label']}")

    def _persist_channels(self):
        self.cfg["telegram_channels"] = [dict(x) for x in self.channel_config]
        try:
            save_config(self.cfg, self.config_path)
            self.watcher.set_channels(self._enabled_sources())
        except Exception as exc:
            messagebox.showerror("Không lưu được danh sách kênh", str(exc))
            return False
        self._refresh_channel_list()
        enabled = sum(1 for x in self.channel_config if x.get("enabled"))
        self.channel_details.set(f"Đang bật {enabled}/{len(self.channel_config)} kênh. Thay đổi áp dụng từ lượt quét kế tiếp.")
        self._log(f"Đã lưu danh sách kênh: {enabled} kênh đang bật.")
        return True

    def _selected_channel_index(self):
        selected = self.channel_listbox.curselection()
        return selected[0] if selected else None

    def toggle_selected_channel(self):
        index = self._selected_channel_index()
        if index is None:
            messagebox.showinfo("Chọn kênh", "Anh chọn một kênh trong danh sách trước nhé.")
            return
        item = self.channel_config[index]
        turning_on = not item.get("enabled", False)
        if turning_on:
            try:
                source = ChannelSource(item["username"], item["label"])
                result = self.watcher.baseline_channel(source)
                self._log(f"Đã đặt mốc realtime cho @{item['username']} tại bài {result['latest_post_id']}; không lấy deal cũ.")
            except Exception as exc:
                messagebox.showerror("Không bật được kênh", f"Không đọc được kênh để đặt mốc mới: {exc}")
                return
        item["enabled"] = turning_on
        self._persist_channels()

    def delete_selected_channel(self):
        index = self._selected_channel_index()
        if index is None:
            messagebox.showinfo("Chọn kênh", "Anh chọn một kênh trong danh sách trước nhé.")
            return
        item = self.channel_config[index]
        if not messagebox.askyesno("Xóa kênh", f"Xóa @{item['username']} khỏi danh sách theo dõi?"):
            return
        self.channel_config.pop(index)
        self._persist_channels()

    def _on_new_channel_changed(self, *_args):
        # A successful check belongs only to the exact text that was checked.
        self.validated_channel = None
        if hasattr(self, "channel_add_button"):
            self.channel_add_button.configure(state="disabled")
        if hasattr(self, "channel_test_result"):
            self.channel_test_result.set("Nhập kênh rồi bấm Kiểm tra kênh.")

    def check_one_channel(self):
        if self.check_running:
            return
        identifier = self.new_channel.get().strip()
        if not identifier:
            messagebox.showwarning("Thiếu tên kênh", "Anh nhập username hoặc link kênh Telegram trước nhé.")
            return
        self.channel_test_button.configure(state="disabled")
        self.channel_add_button.configure(state="disabled")
        self.validated_channel = None
        self.channel_test_result.set("Đang truy cập đúng kênh này để kiểm tra…")
        def worker():
            try:
                result = self.watcher.check_channel_access(identifier)
                self._post(self._set_validated_channel, result)
            except Exception as exc:
                self._post(self.channel_test_result.set, f"✗ KHÔNG XÁC NHẬN ĐƯỢC KÊNH: {exc}")
                self._post(self._log, f"Kiểm tra kênh nhập mới thất bại: {exc}")
            finally:
                self._post(self.channel_test_button.configure, state="normal")
        threading.Thread(target=worker, daemon=True).start()

    def _set_validated_channel(self, result):
        username = result["username"]
        existing_index = next(
            (i for i, item in enumerate(self.channel_config)
             if item["username"].casefold() == username.casefold()),
            None,
        )
        if existing_index is not None:
            self.validated_channel = None
            self.channel_add_button.configure(state="disabled")
            self.channel_listbox.selection_clear(0, "end")
            self.channel_listbox.selection_set(existing_index)
            self.channel_listbox.see(existing_index)
            current = "đang bật" if self.channel_config[existing_index].get("enabled") else "đang tắt"
            self.channel_test_result.set(
                f"⚠ KÊNH ĐÃ CÓ — @{username} đã nằm trong danh sách ({current}). "
                "Không thêm trùng; anh chọn kênh đó để bật/tắt."
            )
            self._log(f"Phát hiện kênh trùng @{username}; không tạo bản ghi mới.")
            return
        self.validated_channel = result
        self.channel_test_result.set(
            f"✓ HỢP LỆ — @{username} đọc được {result['posts_read']} bài. Anh có thể bấm Thêm kênh."
        )
        self.channel_add_button.configure(state="normal")
        self._log(f"Kiểm tra riêng @{username}: đọc được {result['posts_read']} bài.")

    def add_checked_channel(self):
        result = self.validated_channel
        if not result:
            return
        username = result["username"]
        existing_index = next(
            (i for i, item in enumerate(self.channel_config)
             if item["username"].casefold() == username.casefold()),
            None,
        )
        if existing_index is not None:
            self.validated_channel = None
            self.channel_add_button.configure(state="disabled")
            self.channel_listbox.selection_clear(0, "end")
            self.channel_listbox.selection_set(existing_index)
            self.channel_listbox.see(existing_index)
            self.channel_test_result.set(
                f"⚠ @{username} đã có trong danh sách. Không thêm trùng; hãy bật/tắt kênh hiện có."
            )
            return
        label = username
        try:
            source = ChannelSource(username, label)
            baseline = self.watcher.baseline_channel(source)
        except Exception as exc:
            messagebox.showerror("Không thêm được kênh", f"Không đặt được mốc bài mới nhất: {exc}")
            return
        self.channel_config.append({"username": username, "label": label, "enabled": True})
        if self._persist_channels():
            self.new_channel.set("")
            self.validated_channel = None
            self.channel_add_button.configure(state="disabled")
            self.channel_test_button.configure(state="normal")
            self.channel_test_result.set(
                f"Đã thêm @{username}; chỉ nhận bài mới sau mốc {baseline['latest_post_id']}. "
                "Anh có thể nhập kênh khác để tiếp tục."
            )
    def test_telegram(self):
        if not self._save():
            return
        try:
            send_message(self.token.get().strip(), self.chat.get().strip(),
                         "✅ CyanDeal Telegram Edition: kết nối nhóm chính thành công.")
            messagebox.showinfo("Thành công", "Đã gửi tin nhắn thử vào nhóm chính.")
        except Exception as exc:
            messagebox.showerror("Không gửi được", str(exc))

    def toggle_scan(self):
        if self.running:
            self.stop()
        else:
            self.start()

    def start(self):
        if self.running or not self._save():
            return
        if not self._enabled_sources():
            messagebox.showwarning("Chưa bật kênh", "Anh cần bật ít nhất một kênh Telegram.")
            return
        self.watcher.set_channels(self._enabled_sources())
        self.running = True
        self.stop_event.clear()
        self.scan_button.configure(text="■ DỪNG THEO DÕI")
        self.status.set(f"Đang khởi động theo dõi {len(self._enabled_sources())} kênh Telegram…")
        self._log("----------------------------------------")
        self._log(f"BẮT ĐẦU THEO DÕI ĐỒNG THỜI {len(self._enabled_sources())} KÊNH TELEGRAM.")
        self._log("Các kênh phản hồi trước được xử lý trước; chu kỳ khoảng 30 giây.")
        scan_token = self.token.get().strip()
        scan_chat = self.chat.get().strip()
        scan_error_chat = self.error_chat.get().strip()
        self.worker = threading.Thread(
            target=self._poll_loop,
            args=(scan_token, scan_chat, scan_error_chat),
            daemon=True,
        )
        self.worker.start()

    def stop(self):
        if not self.running:
            return
        self.stop_event.set()
        self.scan_button.configure(state="disabled", text="ĐANG DỪNG…")
        self.status.set("Đang dừng theo dõi…")
        self._log("Đã nhận yêu cầu dừng.")

    def _finish_stop(self):
        self.running = False
        self.scan_button.configure(state="normal", text="▶ BẮT ĐẦU THEO DÕI")
        self.status.set("Đã dừng theo dõi.")
        self._log("ĐÃ DỪNG THEO DÕI.")

    def _poll_loop(self, token, chat_id, error_chat_id):
        previous_errors = None
        first_poll = True
        try:
            while not self.stop_event.is_set():
                started = time.monotonic()
                try:
                    result = self.watcher.poll(token, chat_id, error_chat_id)
                    diagnostic = self.watcher.get_diagnostics()
                    self._post(self._update_diagnostics, diagnostic)
                    if first_poll and result.get("baseline"):
                        self._post(self._log, "Đã ghi nhận mốc mới nhất của 7 kênh; bài cũ được bỏ qua.")
                    first_poll = False
                    if result.get("new_posts") or result.get("sent") or result.get("duplicates"):
                        self._post(
                            self._log,
                            f"Telegram: {result.get('channels_ok', 0)}/{result.get('channels_total', 0)} kênh; "
                            f"{result.get('new_posts', 0)} bài mới; {result.get('sent', 0)} tin gửi; "
                            f"{result.get('duplicates', 0)} tin trùng bỏ qua."
                        )
                    errors = tuple((x.get("username"), x.get("error")) for x in result.get("errors", []))
                    if errors and errors != previous_errors:
                        self._post(self._log, "Lỗi kênh: " + " | ".join(f"@{n}: {e}" for n, e in errors))
                    previous_errors = errors
                except Exception as exc:
                    self._post(self._log, f"Theo dõi Telegram gặp lỗi: {exc}")
                wait = max(0, POLL_SECONDS - (time.monotonic() - started))
                if self.stop_event.wait(wait):
                    break
        finally:
            self._post(self._finish_stop)

    def _post(self, callback, *args):
        try:
            self.root.after(0, callback, *args)
        except (tk.TclError, RuntimeError):
            pass

    def _restore_diagnostics(self):
        try:
            diagnostic = self.watcher.get_diagnostics()
            if diagnostic:
                self._update_diagnostics(diagnostic)
        except Exception as exc:
            self._log(f"Không đọc được chẩn đoán đã lưu: {exc}")

    def _update_diagnostics(self, diagnostic):
        channels = diagnostic.get("channels", [])
        total = diagnostic.get("channels_total", len(channels))
        ok = diagnostic.get("channels_ok", sum(1 for c in channels if c.get("ok")))
        checked = diagnostic.get("checked_at", "")
        state = "ĐỌC ĐƯỢC" if ok == total and total else ("ĐỌC ĐƯỢC MỘT PHẦN" if ok else "CHƯA ĐỌC ĐƯỢC")
        self.channel_status.set(f"Nguồn Telegram: {state} · {ok}/{total} kênh · {checked}")
        lines = []
        for item in channels:
            if item.get("ok"):
                lines.append(f"✓ @{item.get('username')}: {item.get('posts_read', 0)} bài, {item.get('matched_visible', 0)} deal khớp")
            else:
                lines.append(f"✗ @{item.get('username')}: {item.get('error', 'lỗi')}")
        self.channel_details.set(" | ".join(lines) or diagnostic.get("message", "Chưa có dữ liệu kiểm tra."))
        if diagnostic.get("mode") == "automatic":
            self.status.set(
                f"Đang theo dõi · {diagnostic.get('new_posts', 0)} bài mới · "
                f"{diagnostic.get('sent', 0)} tin đã gửi · {diagnostic.get('duplicates', 0)} tin trùng bỏ qua."
            )

    def check_channels(self):
        if self.check_running:
            return
        self.check_running = True
        self.check_button.configure(state="disabled")
        self.status.set(f"Đang kiểm tra {len(self._enabled_sources())} kênh đang bật; không gửi tin và không đổi mốc bài đã đọc.")

        def worker():
            try:
                diagnostic = self.watcher.check_now()
                self._post(self._update_diagnostics, diagnostic)
                self._post(self._log, f"Kiểm tra kênh xong: {diagnostic.get('channels_ok', 0)}/{diagnostic.get('channels_total', 0)} kênh đang bật đọc được.")
            except Exception as exc:
                self._post(self._log, f"Kiểm tra kênh thất bại: {exc}")
            finally:
                self._post(self._finish_check)

        threading.Thread(target=worker, daemon=True).start()

    def _finish_check(self):
        self.check_running = False
        self.check_button.configure(state="normal")

    def _on_close(self):
        if self.running:
            self.stop_event.set()
        self.root.destroy()


def main():
    root = tk.Tk()
    CyanDealApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
