"""CyanDeal Scanner 2.0 — Telegram-only deal channel monitor."""
from __future__ import annotations

import ctypes
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
from pathlib import Path
from tkinter import messagebox, ttk

from app_paths import user_data_dir
from config_store import load_config, save_config
from secret_store import load_secret, save_secret
from telegram_channel_watcher import ChannelSource, TelegramChannelWatcher
from telegram_sender import send_message
from telegram_admin_bot import AdminUserStore, TelegramAdminBot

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
        root.geometry("1280x900")
        root.minsize(1080, 760)

        self.config_path = DATA_DIR / "config.json"
        self.token_path = DATA_DIR / "telegram_bot_token.dpapi"
        self.cfg = load_config(self.config_path)
        legacy_token = str(self.cfg.get("bot_token", "") or "")
        if legacy_token and not self.token_path.exists():
            save_secret(legacy_token, self.token_path)
        self.token = tk.StringVar(value=load_secret(self.token_path) or legacy_token)
        self.chat = tk.StringVar(value=str(self.cfg.get("chat_id", "") or ""))
        self.error_chat = tk.StringVar(value=str(self.cfg.get("error_chat_id", "") or ""))
        self.status = tk.StringVar(value="Sẵn sàng. Cấu hình Telegram rồi bấm Khởi động.")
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
        self.admin_store = AdminUserStore(DATA_DIR / "telegram_admin_users.json")
        self.admin_stop_event = threading.Event()
        self.admin_thread = None
        self.admin_bot = None

        self._build()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self._restore_diagnostics()
        self._log("CyanDeal Telegram Edition đã khởi động.")
        self._log("Không sử dụng TinyFish, không quét sàn và không phân tích link sản phẩm.")
        self._ensure_admin_bot()

    def _build(self):
        # Compact tabbed layout: keep the dashboard short and move secondary
        # configuration and diagnostics out of the main view.
        style = ttk.Style()
        try:
            # Use a theme that honors explicit tab foreground/background state colors.
            # The native Vista theme can ignore custom selected-tab colors on some Windows builds.
            if "clam" in style.theme_names():
                style.theme_use("clam")
            style.configure(".", font=("Segoe UI", 16))
            style.configure("TLabel", font=("Segoe UI", 16), foreground="#1f2937")
            style.configure("TButton", font=("Segoe UI", 14, "bold"), padding=(12, 6), anchor="center")
            style.configure("TEntry", font=("Segoe UI", 14), padding=4)
            style.configure("Channel.TEntry", font=("Segoe UI", 14), padding=3)
            style.configure("Channel.TButton", font=("Segoe UI", 14, "bold"), padding=(12, 6), anchor="center")
            # Navigation is rendered with plain Tk buttons below, not native notebook tabs.
            style.configure("Header.TLabel", font=("Segoe UI", 26, "bold"), foreground="#123b5d")
            style.configure("Subtle.TLabel", font=("Segoe UI", 14), foreground="#4b5563")
            style.configure("Section.TLabelframe.Label", font=("Segoe UI", 16, "bold"), foreground="#1f2937")
        except tk.TclError:
            pass

        shell = ttk.Frame(self.root, padding=12)
        shell.pack(fill="both", expand=True)

        header = ttk.Frame(shell)
        header.pack(fill="x", pady=(0, 8))
        ttk.Label(header, text="CyanDeal Scanner 2.0", style="Header.TLabel").pack(side="left")
        ttk.Label(
            header,
            text="Telegram Edition · Theo dõi deal công nghệ",
            style="Subtle.TLabel",
        ).pack(side="left", padx=(12, 0), pady=(7, 0))

        # Four custom navigation buttons replace ttk.Notebook tabs entirely.
        # This avoids Windows focus outlines, vertical text shifts, and theme-dependent
        # white notebook troughs. The unused strip shares the app background.
        app_bg = "#f3f4f6"
        nav = tk.Frame(shell, bg=app_bg, bd=0, highlightthickness=0)
        nav.pack(fill="x", pady=(0, 8))
        page_host = ttk.Frame(shell)
        page_host.pack(fill="both", expand=True)

        self._tab_frames = {}
        self._tab_buttons = {}
        tab_specs = (
            ("overview", "Tổng quan"),
            ("channels", "Kênh Telegram"),
            ("rules", "Kết nối & quy tắc"),
            ("users", "Quản lý người dùng"),
            ("log", "Nhật ký"),
        )
        for column, (key, label) in enumerate(tab_specs):
            button = tk.Button(
                nav, text=label, command=lambda name=key: self._show_tab(name),
                font=("Segoe UI", 14, "bold"), fg="#475569", bg="#e5e7eb",
                activeforeground="#ffffff", activebackground="#159b67",
                relief="flat", overrelief="flat", bd=0, borderwidth=0,
                highlightthickness=0, takefocus=0, cursor="hand2",
                padx=14, pady=10, height=2, anchor="center",
            )
            button.grid(row=0, column=column, sticky="nsew", padx=(0 if column == 0 else 4, 0))
            nav.columnconfigure(column, weight=1, uniform="tabs")
            self._tab_buttons[key] = button

        overview = ttk.Frame(page_host, padding=10)
        channels_tab = ttk.Frame(page_host, padding=10)
        rules_tab = ttk.Frame(page_host, padding=10)
        users_tab = ttk.Frame(page_host, padding=10)
        log_tab = ttk.Frame(page_host, padding=10)
        self._tab_frames = {
            "overview": overview,
            "channels": channels_tab,
            "rules": rules_tab,
            "users": users_tab,
            "log": log_tab,
        }
        for page in self._tab_frames.values():
            page.place(relx=0, rely=0, relwidth=1, relheight=1)
        self._show_tab("overview")

        # Overview: the most-used controls and health information stay visible.
        controls = ttk.LabelFrame(overview, text="Điều khiển", padding=12)
        controls.pack(fill="x", pady=(0, 8))
        action_row = ttk.Frame(controls)
        action_row.pack(fill="x")
        self.scan_button = tk.Button(
            action_row, text="Khởi động", command=self.toggle_scan,
            font=("Segoe UI", 14, "bold"), fg="white", bg="#dc4c4c",
            activeforeground="white", activebackground="#c83d3d",
            relief="flat", bd=0, width=13, height=1, padx=12, pady=6, cursor="hand2",
        )
        self.scan_button.pack(side="left", padx=(0, 8))
        self.check_button = tk.Button(
            action_row, text="Kiểm tra các kênh đang bật", command=self.check_channels,
            font=("Segoe UI", 14, "bold"), fg="#ffffff", bg="#2563eb",
            activeforeground="#ffffff", activebackground="#1d4ed8",
            relief="flat", bd=0, width=25, height=1, padx=12, pady=6, cursor="hand2",
        )
        self.check_button.pack(side="left")
        ttk.Label(
            controls,
            text="Quét toàn bộ các kênh đang bật (ON) trong danh sách.",
            style="Subtle.TLabel",
        ).pack(anchor="w", pady=(9, 0))
        ttk.Label(
            controls, textvariable=self.status, foreground="#174a75",
            wraplength=1050, justify="left"
        ).pack(anchor="w", pady=(8, 0))

        health = ttk.LabelFrame(overview, text="Tình trạng nguồn Telegram", padding=12)
        health.pack(fill="x", pady=(0, 8))
        ttk.Label(
            health, textvariable=self.channel_status,
            font=("Segoe UI", 14, "bold"), wraplength=1050, justify="left"
        ).pack(anchor="w")
        ttk.Label(
            health, textvariable=self.channel_details,
            style="Subtle.TLabel", wraplength=1050, justify="left"
        ).pack(anchor="w", pady=(5, 0))

        quick = ttk.LabelFrame(overview, text="Thông tin nhanh", padding=12)
        quick.pack(fill="x")
        ttk.Label(
            quick,
            text="Chu kỳ kiểm tra khoảng 30 giây. Các kênh đang bật được quét đồng thời; "
                 "kênh phản hồi trước được xử lý trước.",
            wraplength=1050, justify="left",
        ).pack(anchor="w")
        ttk.Label(
            quick,
            text="Cấu hình kết nối, quy tắc lọc và danh sách kênh nằm ở các tab phía trên.",
            style="Subtle.TLabel", wraplength=1050, justify="left",
        ).pack(anchor="w", pady=(5, 0))

        # Channel management gets its own page instead of lengthening the dashboard.
        manager = ttk.LabelFrame(
            channels_tab, text="Danh sách kênh theo dõi", padding=10
        )
        manager.pack(fill="both", expand=True)
        self.channel_listbox = tk.Listbox(
            manager, height=12, exportselection=False, activestyle="none",
            font=("Segoe UI", 14), foreground="#374151", background="#e5e7eb",
            selectbackground="#159b67", selectforeground="#ffffff",
            highlightthickness=1, highlightbackground="#d1d5db",
            highlightcolor="#159b67", relief="flat", bd=0,
        )
        list_scroll = ttk.Scrollbar(
            manager, orient="vertical", command=self.channel_listbox.yview
        )
        self.channel_listbox.configure(yscrollcommand=list_scroll.set)
        self.channel_listbox.grid(
            row=0, column=0, columnspan=3, sticky="nsew", padx=(4, 0), pady=5
        )
        list_scroll.grid(row=0, column=3, sticky="ns", pady=5)
        manager_buttons = ttk.Frame(manager)
        manager_buttons.grid(row=1, column=0, columnspan=4, sticky="w", padx=4, pady=4)
        ttk.Button(
            manager_buttons, text="Bật / Tắt kênh chọn", width=22,
            command=self.toggle_selected_channel
        ).pack(side="left", padx=(0, 8))
        ttk.Button(
            manager_buttons, text="Xóa kênh chọn", width=22,
            command=self.delete_selected_channel
        ).pack(side="left")

        ttk.Separator(manager).grid(
            row=2, column=0, columnspan=4, sticky="ew", pady=10
        )
        ttk.Label(
            manager, text="Thêm kênh mới · Nhập username hoặc link Telegram:"
        ).grid(row=3, column=0, columnspan=4, sticky="w", padx=4, pady=(0, 3))
        self.new_channel = tk.StringVar()
        self.new_channel.trace_add("write", self._on_new_channel_changed)
        ttk.Entry(manager, textvariable=self.new_channel, style="Channel.TEntry").grid(
            row=4, column=0, sticky="ew", padx=4, pady=4
        )
        self.channel_test_button = ttk.Button(
            manager, text="Kiểm tra kênh", command=self.check_one_channel,
            style="Channel.TButton", width=17
        )
        self.channel_test_button.grid(row=4, column=1, padx=4, pady=4)
        self.channel_add_button = ttk.Button(
            manager, text="Thêm kênh", command=self.add_checked_channel,
            state="disabled", style="Channel.TButton", width=17
        )
        self.channel_add_button.grid(row=4, column=2, padx=4, pady=4)
        self.channel_test_result = tk.StringVar(
            value="Kiểm tra kênh trước; chỉ kênh đọc được và chưa có trong danh sách mới được thêm."
        )
        ttk.Label(
            manager, textvariable=self.channel_test_result, foreground="#174a75",
            wraplength=1050, justify="left"
        ).grid(row=5, column=0, columnspan=4, sticky="w", padx=4, pady=6)
        manager.columnconfigure(0, weight=1)
        self._refresh_channel_list()

        # Connection and filtering rules are secondary settings.
        connection = ttk.LabelFrame(
            rules_tab, text="Kết nối Telegram", padding=10
        )
        connection.pack(fill="x", pady=(0, 8))
        self._field(connection, "Bot Token", self.token, 0, secret=True)
        self._field(connection, "Chat ID nhóm chính", self.chat, 1)
        self._field(connection, "Chat ID nhóm lỗi giá (tùy chọn)", self.error_chat, 2)
        buttons = ttk.Frame(connection)
        buttons.grid(row=3, column=1, sticky="e", pady=6)
        ttk.Button(buttons, text="Lưu cấu hình", width=19, command=self._save).pack(
            side="left", padx=4
        )
        ttk.Button(buttons, text="Lưu & gửi tin thử", width=19, command=self.test_telegram).pack(
            side="left", padx=4
        )
        ttk.Label(
            connection,
            text="Thêm bot vào nhóm và cấp quyền gửi tin. Nếu để trống nhóm lỗi giá, "
                 "cảnh báo sẽ gửi vào nhóm chính.",
            style="Subtle.TLabel", wraplength=1050, justify="left",
        ).grid(row=4, column=0, columnspan=2, sticky="w", pady=4)
        connection.columnconfigure(1, weight=1)

        # Owner/Admin management. The Owner ID is initialized once and cannot be
        # changed by bot commands; only the Owner can grant or revoke Admin roles.
        user_box = ttk.LabelFrame(users_tab, text="Quản lý quyền truy cập Telegram", padding=12)
        user_box.pack(fill="both", expand=True)
        snapshot = self.admin_store.snapshot()
        self.owner_id_var = tk.StringVar(value=snapshot["owner_id"])
        ttk.Label(user_box, text="Telegram User ID của Owner (anh):").grid(
            row=0, column=0, sticky="w", padx=4, pady=5
        )
        ttk.Entry(user_box, textvariable=self.owner_id_var, width=28).grid(
            row=0, column=1, sticky="ew", padx=4, pady=5
        )
        ttk.Button(user_box, text="Thiết lập Owner", command=self._set_owner_from_ui).grid(
            row=0, column=2, padx=4, pady=5
        )
        ttk.Label(
            user_box,
            text="Owner được thiết lập một lần và không thể bị thu hồi quyền qua bot. Nhắn /start với bot để lấy User ID.",
            style="Subtle.TLabel", wraplength=1000, justify="left",
        ).grid(row=1, column=0, columnspan=3, sticky="w", padx=4, pady=(0, 10))
        ttk.Separator(user_box).grid(row=2, column=0, columnspan=3, sticky="ew", pady=8)
        ttk.Label(user_box, text="Danh sách Admin được phép dùng lệnh:").grid(
            row=3, column=0, columnspan=3, sticky="w", padx=4, pady=4
        )
        self.admin_listbox = tk.Listbox(
            user_box, height=8, exportselection=False, font=("Segoe UI", 14),
            foreground="#374151", background="#e5e7eb", selectbackground="#159b67",
            selectforeground="#ffffff", relief="flat", bd=0,
        )
        self.admin_listbox.grid(row=4, column=0, columnspan=3, sticky="nsew", padx=4, pady=4)
        add_row = ttk.Frame(user_box)
        add_row.grid(row=5, column=0, columnspan=3, sticky="ew", padx=4, pady=8)
        self.new_admin_id = tk.StringVar()
        ttk.Entry(add_row, textvariable=self.new_admin_id, width=28).pack(side="left", padx=(0, 6))
        ttk.Button(add_row, text="Cấp quyền Admin", command=self._add_admin_from_ui).pack(side="left", padx=4)
        ttk.Button(add_row, text="Thu hồi Admin đã chọn", command=self._remove_admin_from_ui).pack(side="left", padx=4)
        ttk.Label(
            user_box,
            text="Lệnh Telegram: /status · /channels · /recent · /test · /admins. "
                 "Chỉ Owner mới dùng được /addadmin và /removeadmin. Người được cấp quyền cần nhắn /start trước.",
            style="Subtle.TLabel", wraplength=1000, justify="left",
        ).grid(row=6, column=0, columnspan=3, sticky="w", padx=4, pady=8)
        user_box.columnconfigure(1, weight=1)
        user_box.rowconfigure(4, weight=1)
        self._refresh_admin_users()

        rules = ttk.LabelFrame(rules_tab, text="Quy tắc nhận deal hiện tại", padding=10)
        rules.pack(fill="both", expand=True)
        ttk.Label(
            rules,
            text="NHÓM DEAL CYAN: Chuyển bài khi nhận diện được sản phẩm công nghệ/phụ kiện "
                 "hoặc có link sản phẩm từ sàn được hỗ trợ.",
            wraplength=1050, justify="left",
        ).pack(anchor="w")
        ttk.Label(
            rules,
            text="Không yêu cầu bài phải có phần trăm giảm, giá tiền, voucher hay từ khóa sale/deal.",
            wraplength=1050, justify="left",
        ).pack(anchor="w", pady=(5, 0))
        ttk.Label(
            rules,
            text="Loại bài viral không liên quan; sản phẩm ngoài nhóm công nghệ/phụ kiện chỉ được nhận "
                 "khi có link sản phẩm sàn hợp lệ.",
            wraplength=1050, justify="left",
        ).pack(anchor="w", pady=(5, 0))
        ttk.Separator(rules, orient="horizontal").pack(fill="x", pady=8)
        ttk.Label(
            rules,
            text="NHÓM LỖI GIÁ: Giữ bộ lọc riêng — giảm từ 50% hoặc có cụm từ/kèo cực mạnh; "
                 "bài sản phẩm phù hợp có từ 50 bình luận cũng được xem xét.",
            wraplength=1050, justify="left",
        ).pack(anchor="w")
        ttk.Label(
            rules,
            text="Phần trăm mã/voucher đã sử dụng không tính là phần trăm giảm giá. "
                 "Nếu chưa cấu hình Chat ID lỗi giá, cảnh báo sẽ gửi về nhóm chính.",
            wraplength=1050, justify="left",
        ).pack(anchor="w", pady=(5, 0))

        # The journal is isolated in its own tab and keeps an independent scrollbar.
        log_box = ttk.LabelFrame(log_tab, text="Nhật ký hoạt động", padding=8)
        log_box.pack(fill="both", expand=True)
        log_frame = ttk.Frame(log_box)
        log_frame.pack(fill="both", expand=True)
        self.log = tk.Text(
            log_frame, height=20, wrap="word", state="disabled",
            font=("Consolas", 15), foreground="#202124",
            background="#ffffff", insertbackground="#202124",
        )
        log_scroll = ttk.Scrollbar(log_frame, orient="vertical", command=self.log.yview)
        self.log.configure(yscrollcommand=log_scroll.set)
        self.log.pack(side="left", fill="both", expand=True)
        log_scroll.pack(side="right", fill="y")

        ttk.Label(
            log_tab,
            text="Lưu ý: Theo dõi gần realtime qua trang xem trước công khai Telegram. "
                 "CyanDeal cần mở và đang theo dõi.",
            style="Subtle.TLabel", wraplength=1050, justify="left",
        ).pack(anchor="w", pady=(8, 0))

    def _show_tab(self, selected):
        """Show one page and render a flat, color-coded navigation button."""
        for name, button in self._tab_buttons.items():
            active = name == selected
            button.configure(
                bg="#159b67" if active else "#e5e7eb",
                fg="#ffffff" if active else "#475569",
                activebackground="#159b67" if active else "#dbeafe",
                activeforeground="#ffffff" if active else "#123b5d",
                relief="flat", overrelief="flat", bd=0,
                highlightthickness=0, takefocus=0,
            )
        self._tab_frames[selected].tkraise()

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
        self._ensure_admin_bot()
        return True

    def _refresh_admin_users(self):
        if not hasattr(self, "admin_listbox"):
            return
        self.admin_listbox.delete(0, "end")
        snapshot = self.admin_store.snapshot()
        for user_id in snapshot["admin_ids"]:
            self.admin_listbox.insert("end", user_id)
        self.owner_id_var.set(snapshot["owner_id"])

    def _set_owner_from_ui(self):
        try:
            self.admin_store.set_owner_once(self.owner_id_var.get())
            self._refresh_admin_users()
            self._log(f"Đã thiết lập Owner Telegram User ID {self.admin_store.owner_id}.")
            self._ensure_admin_bot()
        except Exception as exc:
            messagebox.showerror("Không thiết lập được Owner", str(exc))

    def _add_admin_from_ui(self):
        try:
            user_id = self.new_admin_id.get().strip()
            self.admin_store.add_admin(user_id)
            self.new_admin_id.set("")
            self._refresh_admin_users()
            self._log(f"Đã cấp quyền Admin cho Telegram User ID {user_id}.")
        except Exception as exc:
            messagebox.showerror("Không cấp được quyền", str(exc))

    def _remove_admin_from_ui(self):
        selected = self.admin_listbox.curselection()
        if not selected:
            messagebox.showinfo("Chọn Admin", "Anh chọn một User ID trong danh sách trước nhé.")
            return
        user_id = self.admin_listbox.get(selected[0])
        if not messagebox.askyesno("Thu hồi quyền", f"Thu hồi quyền Admin của {user_id}?"):
            return
        try:
            self.admin_store.remove_admin(user_id)
            self._refresh_admin_users()
            self._log(f"Đã thu hồi quyền Admin của Telegram User ID {user_id}.")
        except Exception as exc:
            messagebox.showerror("Không thu hồi được", str(exc))

    def _admin_status_snapshot(self):
        diagnostic = self.watcher.get_diagnostics() or {}
        return {
            "running": self.running,
            "channels_ok": diagnostic.get("channels_ok", 0),
            "channels_total": diagnostic.get("channels_total", len(self._enabled_sources())),
            "new_posts": diagnostic.get("new_posts", 0),
            "sent": diagnostic.get("sent", 0),
            "duplicates": diagnostic.get("duplicates", 0),
            "checked_at": diagnostic.get("checked_at", "chưa có dữ liệu"),
        }

    def _admin_channels_snapshot(self):
        diagnostic = self.watcher.get_diagnostics() or {}
        health = {item.get("username"): item for item in diagnostic.get("channels", [])}
        result = []
        for item in list(self.channel_config):
            current = dict(item)
            current.update({k: v for k, v in health.get(item["username"], {}).items()
                            if k in ("ok", "error")})
            result.append(current)
        return result

    def _admin_test_destinations(self):
        token = str(self.cfg.get("bot_token", "") or "")
        main_chat = str(self.cfg.get("chat_id", "") or "").strip()
        error_chat = str(self.cfg.get("error_chat_id", "") or "").strip()
        if not token or not main_chat:
            raise RuntimeError("Chưa cấu hình Bot Token và Chat ID nhóm chính trong EXE.")
        sent_to = []
        send_message(token, main_chat, "🧪 CyanDeal: tin thử kiểm tra kênh thông báo chính.")
        sent_to.append("nhóm chính")
        if error_chat and error_chat != main_chat:
            send_message(token, error_chat, "🧪 CyanDeal: tin thử kiểm tra kênh thông báo lỗi giá.")
            sent_to.append("nhóm lỗi giá")
        return sent_to

    def _ensure_admin_bot(self):
        token = self.token.get().strip()
        if not token:
            return
        if (self.admin_thread and self.admin_thread.is_alive()
                and self.admin_bot and self.admin_bot.token == token):
            return
        self.admin_stop_event.set()
        self.admin_stop_event = threading.Event()
        self.admin_bot = TelegramAdminBot(
            token=token,
            store=self.admin_store,
            state_path=DATA_DIR / "telegram_admin_bot_state.json",
            history_provider=self.watcher.get_recent_alerts,
            status_provider=self._admin_status_snapshot,
            channels_provider=self._admin_channels_snapshot,
            test_provider=self._admin_test_destinations,
            log=lambda message: self._post(self._log, message),
        )
        self.admin_thread = threading.Thread(
            target=self.admin_bot.run, args=(self.admin_stop_event,), daemon=True
        )
        self.admin_thread.start()
        self._log("Đã bật bộ nhận lệnh Owner/Admin Telegram.")

    def _enabled_sources(self):
        return tuple(ChannelSource(x["username"], x["label"]) for x in self.channel_config if x.get("enabled"))

    def _refresh_channel_list(self):
        if not hasattr(self, "channel_listbox"):
            return
        self.channel_listbox.delete(0, "end")
        for item in self.channel_config:
            state = "ĐANG BẬT" if item.get("enabled") else "ĐÃ TẮT"
            self.channel_listbox.insert("end", f"{state}  @{item['username']} — {item['label']}")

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
        self.scan_button.configure(text="Dừng quét", bg="#159b67", activebackground="#118456")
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
        self.scan_button.configure(state="disabled", text="Đang dừng…", bg="#9ca3af", activebackground="#9ca3af")
        self.status.set("Đang dừng theo dõi…")
        self._log("Đã nhận yêu cầu dừng.")

    def _finish_stop(self):
        self.running = False
        self.scan_button.configure(state="normal", text="Khởi động", bg="#dc4c4c", activebackground="#c83d3d")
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
        self.admin_stop_event.set()
        self.root.destroy()


def _enable_windows_dpi_awareness():
    """Ask Windows to render the app at the display's native DPI."""
    if not hasattr(ctypes, "windll"):
        return
    try:
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:
                pass


def _configure_default_fonts(root):
    """Raise Tk's built-in widget fonts so controls do not stay tiny."""
    try:
        for name in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont",
                     "TkCaptionFont", "TkSmallCaptionFont", "TkIconFont",
                     "TkTooltipFont"):
            font = tkfont.nametofont(name)
            current = font.actual()
            family = "Segoe UI" if current.get("family") != "Consolas" else "Consolas"
            size = max(16, int(current.get("size", 10)))
            font.configure(family=family, size=size)
    except (tk.TclError, KeyError, TypeError, ValueError):
        pass


def main():
    _enable_windows_dpi_awareness()
    root = tk.Tk()
    _configure_default_fonts(root)
    CyanDealApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
