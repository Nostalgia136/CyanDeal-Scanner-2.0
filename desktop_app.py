"""CyanDeal Scanner 2.0 — Telegram-only deal channel monitor."""
from __future__ import annotations

import ctypes
import platform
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
from multidevice_sync import (
    MultiDeviceAccountService, SyncError, SyncSettings,
    load_public_sync_settings, save_public_sync_settings, merge_shared_config,
)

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
        root.minsize(960, 680)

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

        self.sync_settings_path = DATA_DIR / "sync_settings.json"
        self.sync_session_path = DATA_DIR / "firebase_session.dpapi"
        self.sync_device_id_path = DATA_DIR / "device.id"
        self.sync_client_secret_path = DATA_DIR / "google_oauth_client_secret.dpapi"
        try:
            sync_values = load_public_sync_settings(self.sync_settings_path)
        except Exception:
            sync_values = {"firebase_api_key": "", "database_url": "", "google_client_id": ""}
        self.sync_firebase_api_key = tk.StringVar(value=sync_values["firebase_api_key"])
        self.sync_database_url = tk.StringVar(value=sync_values["database_url"])
        self.sync_google_client_id = tk.StringVar(value=sync_values["google_client_id"])
        self.sync_google_client_secret = tk.StringVar(
            value=load_secret(self.sync_client_secret_path) or ""
        )
        self.sync_status = tk.StringVar(value="Chưa đăng nhập Google")
        self.sync_account_label = tk.StringVar(value="Chưa kết nối tài khoản CyanDeal.")
        self.sync_service = None
        self.sync_coordinator = None
        self.sync_monitor_stop = threading.Event()
        self.sync_device_listener_stop = threading.Event()
        self.sync_config_listener_stop = threading.Event()
        self.sync_config_ready = False
        self.sync_config_initialized = False
        self.sync_checkpoint_initialized = False
        self._cloud_checkpoint_error = None
        self.sync_login_busy = False
        self._config_edit_generation = 0
        self._config_publish_lock = threading.Lock()
        self._sync_transition_lock = threading.Lock()
        self._sync_transitioning = False
        self._pending_admin_offset = 0
        self.admin_store.on_change = lambda _state: self._publish_shared_config_async()

        self._build()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self._restore_diagnostics()
        self._log("CyanDeal Telegram Edition đã khởi động.")
        self._log("Không sử dụng TinyFish, không quét sàn và không phân tích link sản phẩm.")
        self._ensure_admin_bot()
        self._restore_cloud_session()
        self.root.after(3000, self._periodic_refresh_admin_users)

    def _periodic_refresh_admin_users(self):
        try:
            if self.root.winfo_exists():
                self._refresh_admin_users()
                self.root.after(3000, self._periodic_refresh_admin_users)
        except tk.TclError:
            return

    def _stop_admin_bot(self, timeout=40):
        """Stop Telegram getUpdates polling before another device can own it."""
        self.admin_stop_event.set()
        thread = self.admin_thread
        if thread and thread.is_alive() and thread is not threading.current_thread():
            thread.join(timeout=max(1, int(timeout)))
            if thread.is_alive():
                raise RuntimeError(
                    "Bot quản trị Telegram chưa dừng hẳn; giữ nguyên quyền quét để tránh xung đột getUpdates."
                )
        self.admin_thread = None
        self.admin_bot = None
        self.admin_stop_event = threading.Event()

    def _ensure_admin_bot(self):
        """Start the Telegram command bot once a valid bot token is configured."""
        token = self.token.get().strip()
        if not token:
            return
        if self.sync_service and self.sync_service.sync_enabled and (
            not self.sync_coordinator or not self.sync_coordinator.lease.held
        ):
            return
        if self.admin_thread and self.admin_thread.is_alive():
            return

        self.admin_stop_event.clear()

        def recent_alerts(window):
            try:
                state = self.watcher._load_state()
                cutoff = time.time() - int(window) * 60
                records = state.get("recent_alerts", [])
                return [
                    item for item in records
                    if isinstance(item, dict)
                    and float(item.get("timestamp", 0) or 0) >= cutoff
                ][-200:]
            except Exception as exc:
                self._post(self._log, f"Không đọc được lịch sử deal cho lệnh /recent: {exc}")
                return []

        def status_info():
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

        def channel_info():
            diagnostic = self.watcher.get_diagnostics() or {}
            health = {
                item.get("username"): item
                for item in diagnostic.get("channels", [])
                if isinstance(item, dict)
            }
            return [
                {
                    **item,
                    "ok": health.get(item.get("username"), {}).get("ok", False),
                    "error": health.get(item.get("username"), {}).get("error", ""),
                }
                for item in self.channel_config
            ]

        def send_test():
            chat_id = self.chat.get().strip()
            if not chat_id:
                raise RuntimeError("Chưa cấu hình Chat ID nhóm chính trong ứng dụng.")
            send_message(token, chat_id, "✅ CyanDeal: lệnh kiểm tra từ bot quản trị hoạt động.")
            return ["nhóm chính"]

        self.admin_bot = TelegramAdminBot(
            token=token,
            store=self.admin_store,
            state_path=DATA_DIR / "telegram_admin_bot_state.json",
            history_provider=recent_alerts,
            status_provider=status_info,
            channels_provider=channel_info,
            test_provider=send_test,
            expanded_provider=self.watcher.get_expanded_notification,
            log=lambda message: self._post(self._log, message),
        )
        if self.sync_service and self.sync_service.sync_enabled and self.sync_checkpoint_initialized:
            self.admin_bot.set_offset(self._pending_admin_offset)
            self.admin_bot.on_offset_change = self._on_admin_offset_change
        self.admin_thread = threading.Thread(
            target=self.admin_bot.run,
            args=(self.admin_stop_event,),
            name="CyanDealTelegramAdminBot",
            daemon=True,
        )
        self.admin_thread.start()
        self._log("Đã khởi động bot lệnh quản trị Telegram.")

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

        # Focus-free navigation labels avoid the dotted Windows focus rectangle
        # entirely. Each tab is a flat clickable surface with explicit selected colors.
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
            ("sync", "Đồng bộ thiết bị"),
            ("log", "Nhật ký"),
        )
        for column, (key, label) in enumerate(tab_specs):
            button = tk.Label(
                nav, text=label, font=("Segoe UI", 14, "bold"),
                fg="#475569", bg="#e5e7eb", cursor="hand2",
                padx=14, pady=10, height=2, anchor="center",
                justify="center", wraplength=190, bd=0, relief="flat",
                highlightthickness=0,
            )
            button.bind("<Button-1>", lambda _event, name=key: self._show_tab(name))
            button.grid(row=0, column=column, sticky="nsew", padx=(0 if column == 0 else 4, 0))
            nav.columnconfigure(column, weight=1, uniform="tabs")
            self._tab_buttons[key] = button

        overview = ttk.Frame(page_host, padding=10)
        channels_tab = ttk.Frame(page_host, padding=10)
        rules_tab = ttk.Frame(page_host, padding=10)
        users_tab = ttk.Frame(page_host, padding=10)
        sync_tab = ttk.Frame(page_host, padding=10)
        log_tab = ttk.Frame(page_host, padding=10)
        self._tab_frames = {
            "overview": overview,
            "channels": channels_tab,
            "rules": rules_tab,
            "users": users_tab,
            "sync": sync_tab,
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

        # User discovery and per-command access control.
        user_box = ttk.LabelFrame(users_tab, text="Người dùng Telegram đã nhắn /start", padding=10)
        user_box.pack(fill="both", expand=True)
        ttk.Label(
            user_box,
            text="Bot tự ghi nhận người nhắn /start. Chọn một người trong danh sách để đặt Owner hoặc cấp quyền từng lệnh.",
            style="Subtle.TLabel", wraplength=1000, justify="left",
        ).pack(anchor="w", padx=4, pady=(0, 8))
        user_content = ttk.Frame(user_box)
        user_content.pack(fill="both", expand=True)
        user_content.columnconfigure(0, weight=3)
        user_content.columnconfigure(1, weight=2)
        user_content.rowconfigure(0, weight=1)
        user_list_frame = ttk.LabelFrame(user_content, text="Danh sách người dùng", padding=8)
        user_list_frame.grid(row=0, column=0, sticky="nsew", padx=(0, 8))
        self.user_listbox = tk.Listbox(
            user_list_frame, height=13, exportselection=False, activestyle="none",
            font=("Segoe UI", 12), foreground="#374151", background="#e5e7eb",
            selectbackground="#159b67", selectforeground="#ffffff",
            highlightthickness=1, highlightbackground="#d1d5db",
            relief="flat", bd=0,
        )
        user_scroll = ttk.Scrollbar(user_list_frame, orient="vertical", command=self.user_listbox.yview)
        self.user_listbox.configure(yscrollcommand=user_scroll.set)
        self.user_listbox.pack(side="left", fill="both", expand=True)
        user_scroll.pack(side="right", fill="y")
        self.user_listbox.bind("<<ListboxSelect>>", self._on_admin_user_select)

        access = ttk.LabelFrame(user_content, text="Quyền của người đang chọn", padding=8)
        access.grid(row=0, column=1, sticky="nsew")
        access.columnconfigure(0, weight=1)
        access.rowconfigure(0, weight=1)

        # The right-hand permission editor has its own vertical scroll area.
        # On a compact window the buttons remain fully visible by scrolling rather
        # than being clipped at the bottom of the tab.
        access_canvas = tk.Canvas(
            access, bd=0, highlightthickness=0, background="#f9fafb",
        )
        access_scrollbar = ttk.Scrollbar(
            access, orient="vertical", command=access_canvas.yview,
        )
        access_inner = ttk.Frame(access_canvas, padding=(4, 4, 8, 8))
        access_window = access_canvas.create_window((0, 0), window=access_inner, anchor="nw")
        access_canvas.configure(yscrollcommand=access_scrollbar.set)
        access_canvas.grid(row=0, column=0, sticky="nsew")
        access_scrollbar.grid(row=0, column=1, sticky="ns")
        access_inner.bind(
            "<Configure>",
            lambda _event: access_canvas.configure(scrollregion=access_canvas.bbox("all")),
        )
        access_canvas.bind(
            "<Configure>",
            lambda event: access_canvas.itemconfigure(access_window, width=event.width),
        )

        self.selected_user_label = tk.StringVar(value="Chưa chọn người dùng")
        self.selected_user_info = ttk.Label(
            access_inner, textvariable=self.selected_user_label, wraplength=320,
            justify="left", font=("Segoe UI", 12, "bold"),
        )
        self.selected_user_info.pack(anchor="w", fill="x", pady=(0, 8))
        self.permission_vars = {}
        self.permission_checkbuttons = {}
        permission_labels = {
            "recent": "Xem deal gần đây (/recent)",
            "status": "Xem trạng thái bot (/status)",
            "channels": "Xem tình trạng kênh (/channels)",
            "test": "Gửi tin thử (/test)",
            "admins": "Xem danh sách quyền (/admins)",
        }
        for key, label in permission_labels.items():
            var = tk.BooleanVar(value=False)
            self.permission_vars[key] = var
            check = ttk.Checkbutton(access_inner, text=label, variable=var)
            check.pack(anchor="w", fill="x", pady=3)
            self.permission_checkbuttons[key] = check
        ttk.Separator(access_inner).pack(fill="x", pady=8)
        self.set_owner_button = ttk.Button(
            access_inner, text="Đặt người này làm Owner", command=self._set_owner_from_ui
        )
        self.set_owner_button.pack(fill="x", pady=3)
        self.grant_admin_button = ttk.Button(
            access_inner, text="Cấp / cập nhật quyền Admin", command=self._add_admin_from_ui
        )
        self.grant_admin_button.pack(fill="x", pady=3)
        self.save_permissions_button = ttk.Button(
            access_inner, text="Lưu quyền từng lệnh", command=self._save_admin_permissions
        )
        self.save_permissions_button.pack(fill="x", pady=3)
        self.remove_admin_button = ttk.Button(
            access_inner, text="Thu hồi quyền Admin", command=self._remove_admin_from_ui
        )
        self.remove_admin_button.pack(fill="x", pady=3)
        ttk.Button(
            access_inner, text="Làm mới danh sách", command=lambda: self._refresh_admin_users(force=True)
        ).pack(fill="x", pady=(8, 3))
        ttk.Label(
            access_inner,
            text="Owner luôn có toàn quyền. Người chưa được cấp quyền không thể chạy lệnh quản trị.",
            style="Subtle.TLabel", wraplength=320, justify="left",
        ).pack(anchor="w", fill="x", pady=(8, 0))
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

        # Multi-device account and device registry.
        sync_intro = ttk.LabelFrame(sync_tab, text="Tài khoản CyanDeal", padding=10)
        sync_intro.pack(fill="x", pady=(0, 8))
        ttk.Label(
            sync_intro,
            text="Đăng nhập cùng tài khoản Google trên các máy muốn ghép đôi. "
                 "Máy đầu tiên là Ưu tiên, máy thứ hai là Dự phòng, máy thứ ba là Tạm thời. "
                 "Chỉ một máy được cấp quyền quét.",
            style="Subtle.TLabel", wraplength=1050, justify="left",
        ).pack(anchor="w", pady=(0, 8))
        ttk.Label(
            sync_intro, textvariable=self.sync_status,
            font=("Segoe UI", 14, "bold"), foreground="#174a75",
            wraplength=1050, justify="left",
        ).pack(anchor="w")
        ttk.Label(
            sync_intro, textvariable=self.sync_account_label,
            style="Subtle.TLabel", wraplength=1050, justify="left",
        ).pack(anchor="w", pady=(4, 0))

        sync_project = ttk.LabelFrame(
            sync_tab, text="Thiết lập Firebase (chỉ cần cấu hình một lần)", padding=10
        )
        sync_project.pack(fill="x", pady=(0, 8))
        self._field(sync_project, "Firebase Web API Key", self.sync_firebase_api_key, 0)
        self._field(sync_project, "Realtime Database URL", self.sync_database_url, 1)
        self._field(sync_project, "Google OAuth Desktop Client ID", self.sync_google_client_id, 2)
        self._field(
            sync_project, "Google OAuth Client Secret (nếu được yêu cầu)",
            self.sync_google_client_secret, 3, secret=True,
        )
        sync_buttons = ttk.Frame(sync_project)
        sync_buttons.grid(row=4, column=0, columnspan=2, sticky="w", pady=(8, 2))
        ttk.Button(
            sync_buttons, text="Lưu thiết lập", command=self._save_sync_settings_ui
        ).pack(side="left", padx=(0, 6))
        self.sync_login_button = ttk.Button(
            sync_buttons, text="Đăng nhập bằng Google", command=self._login_google
        )
        self.sync_login_button.pack(side="left", padx=6)
        ttk.Button(
            sync_buttons, text="Đăng xuất đồng bộ", command=self._logout_google
        ).pack(side="left", padx=6)
        sync_project.columnconfigure(1, weight=1)

        sync_devices = ttk.LabelFrame(sync_tab, text="Thiết bị đã ghép đôi", padding=10)
        sync_devices.pack(fill="both", expand=True)
        self.sync_devices_listbox = tk.Listbox(
            sync_devices, height=6, exportselection=False, activestyle="none",
            font=("Segoe UI", 13), foreground="#374151", background="#e5e7eb",
            selectbackground="#159b67", selectforeground="#ffffff",
            highlightthickness=1, highlightbackground="#d1d5db",
            relief="flat", bd=0,
        )
        sync_devices_scroll = ttk.Scrollbar(
            sync_devices, orient="vertical", command=self.sync_devices_listbox.yview
        )
        self.sync_devices_listbox.configure(yscrollcommand=sync_devices_scroll.set)
        self.sync_devices_listbox.pack(side="left", fill="both", expand=True)
        sync_devices_scroll.pack(side="right", fill="y")
        sync_device_actions = ttk.Frame(sync_tab)
        sync_device_actions.pack(anchor="w", pady=(8, 0))
        ttk.Button(
            sync_device_actions, text="Làm mới danh sách",
            command=self._refresh_sync_devices,
        ).pack(side="left", padx=(0, 6))
        ttk.Button(
            sync_device_actions, text="Thu hồi thiết bị đã chọn",
            command=self._revoke_selected_device,
        ).pack(side="left", padx=6)
        ttk.Label(
            sync_tab,
            text="Lưu ý bảo mật: Bot Token Telegram được mã hóa riêng trên từng máy; "
                 "anh sẽ cần nhập Bot Token một lần trên máy mới. Chat ID và danh sách kênh "
                 "được đồng bộ khi có từ hai thiết bị. Nếu chỉ một máy, cấu hình vẫn chạy cục bộ.",
            style="Subtle.TLabel", wraplength=1050, justify="left",
        ).pack(anchor="w", pady=(8, 0))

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
        """Show one page and update the focus-free flat navigation colors."""
        for name, button in self._tab_buttons.items():
            active = name == selected
            button.configure(
                bg="#159b67" if active else "#e5e7eb",
                fg="#ffffff" if active else "#475569",
                relief="flat", bd=0, highlightthickness=0,
            )
        self._tab_frames[selected].tkraise()

    def _sync_settings_from_ui(self):
        return SyncSettings(
            firebase_api_key=self.sync_firebase_api_key.get().strip(),
            database_url=self.sync_database_url.get().strip(),
            google_client_id=self.sync_google_client_id.get().strip(),
            google_client_secret=self.sync_google_client_secret.get().strip(),
        )

    def _save_sync_settings_ui(self):
        try:
            settings = self._sync_settings_from_ui()
            settings.validate()
            save_public_sync_settings(self.sync_settings_path, settings)
            secret = settings.google_client_secret.strip()
            if secret:
                save_secret(secret, self.sync_client_secret_path)
            else:
                try:
                    self.sync_client_secret_path.unlink()
                except FileNotFoundError:
                    pass
            self.sync_status.set("Đã lưu cấu hình dịch vụ đồng bộ.")
            self._log("Đã lưu cấu hình Google/Firebase cho CyanDeal.")
            return True
        except Exception as exc:
            messagebox.showerror("Thiếu cấu hình đồng bộ", str(exc))
            return False

    def _new_sync_service(self):
        settings = self._sync_settings_from_ui()
        settings.validate()
        return MultiDeviceAccountService(
            settings,
            self.sync_session_path,
            self.sync_device_id_path,
            platform.node() or "Windows PC",
        )

    def _restore_cloud_session(self):
        if not self.sync_session_path.exists():
            return
        try:
            service = self._new_sync_service()
        except Exception as exc:
            self.sync_status.set(f"Phiên Google đã lưu nhưng cấu hình Firebase chưa sẵn sàng: {exc}")
            return

        def worker():
            try:
                status = service.restore_session()
                if status:
                    self._post(self._finish_sync_login, service, status)
            except Exception as exc:
                self._post(self._sync_login_failed, exc)

        threading.Thread(target=worker, name="CyanDealRestoreGoogleSession", daemon=True).start()

    def _login_google(self):
        if self.sync_login_busy:
            return
        if not self._save_sync_settings_ui():
            return
        try:
            service = self._new_sync_service()
        except Exception as exc:
            messagebox.showerror("Không thể đăng nhập", str(exc))
            return
        self.sync_login_busy = True
        self.sync_login_button.configure(state="disabled")
        self.sync_status.set("Đang mở trình duyệt để đăng nhập Google…")

        def worker():
            try:
                status = service.sign_in()
                self._post(self._finish_sync_login, service, status)
            except Exception as exc:
                self._post(self._sync_login_failed, exc)

        threading.Thread(target=worker, name="CyanDealGoogleSignIn", daemon=True).start()

    def _sync_login_failed(self, error):
        self.sync_login_busy = False
        if hasattr(self, "sync_login_button"):
            self.sync_login_button.configure(state="normal")
        self.sync_status.set("Chưa kết nối được tài khoản Google.")
        self._log(f"Đăng nhập đồng bộ thất bại: {error}")
        messagebox.showerror("Đăng nhập Google thất bại", str(error))

    def _finish_sync_login(self, service, status):
        self.sync_login_busy = False
        self.sync_login_button.configure(state="normal")
        self.sync_service = service
        self.sync_status.set("Đã xác thực Google; đang chuẩn bị đồng bộ và quyền quét…")
        threading.Thread(
            target=self._prepare_sync_login_worker,
            args=(service, status),
            name="CyanDealPrepareMultiDevice",
            daemon=True,
        ).start()

    def _prepare_sync_login_worker(self, service, status):
        merged = None
        config_error = None
        checkpoint_error = None
        try:
            was_running = self.running
            # One registered device remains a fully local installation: do not
            # stop its watcher/admin bot, create a lease, or start cloud runtime
            # listeners. Keep only the device-presence listener so a second
            # device can activate synchronization automatically.
            if not status.get("sync_enabled", False):
                self.sync_config_ready = False
                self.sync_config_initialized = False
                self.sync_checkpoint_initialized = False
                self.sync_coordinator = None
                self.sync_device_listener_stop.clear()
                threading.Thread(
                    target=self._device_listener_worker,
                    name="CyanDealCloudDeviceListener",
                    daemon=True,
                ).start()
                self._post(self._sync_login_single_device_ready, status)
                return

            # With two or more devices, stop local polling before cloud
            # leadership is enabled so Telegram getUpdates has one owner.
            if was_running:
                self._stop_local_scan_for_cloud()
            else:
                self._stop_admin_bot()
            sync_ready = True
            config_initialized = False
            checkpoint_initialized = False
            if status.get("sync_enabled"):
                self.watcher.set_state_callback(self._on_watcher_state_change)
                try:
                    checkpoint_state = service.synchronize_watcher_state(self.watcher)
                    self._pending_admin_offset = int(checkpoint_state.get("telegram_admin_offset", 0) or 0)
                    checkpoint_initialized = True
                except SyncError as exc:
                    checkpoint_error = str(exc)
                try:
                    merged = service.initialize_shared_config(self._shared_config_snapshot())
                    sync_ready = True
                    config_initialized = True
                except SyncError as exc:
                    config_error = str(exc)

            coordinator = service.create_coordinator(
                on_start=self._coordinator_start,
                on_stop=self._coordinator_stop,
                on_status=lambda message: self._post(self._sync_log, message),
            )
            self.sync_coordinator = coordinator
            self.sync_config_ready = sync_ready
            self.sync_monitor_stop.clear()
            threading.Thread(
                target=coordinator.run_monitor,
                args=(self.sync_monitor_stop,),
                name="CyanDealCloudRuntimeMonitor",
                daemon=True,
            ).start()
            self.sync_device_listener_stop.clear()
            threading.Thread(
                target=self._device_listener_worker,
                name="CyanDealCloudDeviceListener",
                daemon=True,
            ).start()
            self.sync_config_listener_stop.clear()
            threading.Thread(
                target=self._config_listener_worker,
                name="CyanDealCloudConfigListener",
                daemon=True,
            ).start()
            if was_running:
                coordinator.request_start()
            else:
                coordinator.reconcile()
            self._post(
                self._sync_login_ready, status, merged, sync_ready,
                config_initialized, checkpoint_initialized, config_error,
                checkpoint_error, self._pending_admin_offset
            )
        except Exception as exc:
            self._post(self._sync_login_prepare_failed, exc)

    def _sync_login_single_device_ready(self, status):
        self._update_sync_ui(status)
        self.sync_status.set("Đang chạy độc lập trên một thiết bị · Đồng bộ đang tắt.")
        self.sync_account_label.set(
            f"Tài khoản: {status.get('email') or 'Google account'} · "
            "1 thiết bị · Chế độ độc lập, chưa đồng bộ."
        )
        self._log(
            "Chỉ có một thiết bị CyanDeal: giữ nguyên quét Telegram và bot quản trị chạy cục bộ; "
            "chưa bật đồng bộ cloud."
        )

    def _activate_multidevice_worker(self, service, status):
        # Called once when the presence listener detects the second device.
        with self._sync_transition_lock:
            if self._sync_transitioning or self.sync_coordinator is not None:
                return
            self._sync_transitioning = True
        try:
            was_running = self.running
            if was_running:
                self._stop_local_scan_for_cloud()
            else:
                self._stop_admin_bot()

            self.watcher.set_state_callback(self._on_watcher_state_change)
            checkpoint_state = service.synchronize_watcher_state(self.watcher)
            self._pending_admin_offset = int(
                checkpoint_state.get("telegram_admin_offset", 0) or 0
            )
            merged = service.initialize_shared_config(self._shared_config_snapshot())
            coordinator = service.create_coordinator(
                on_start=self._coordinator_start,
                on_stop=self._coordinator_stop,
                on_status=lambda message: self._post(self._sync_log, message),
            )
            self.sync_coordinator = coordinator
            self.sync_config_ready = True
            self.sync_config_initialized = True
            self.sync_checkpoint_initialized = True
            self.sync_monitor_stop.clear()
            threading.Thread(
                target=coordinator.run_monitor,
                args=(self.sync_monitor_stop,),
                name="CyanDealCloudRuntimeMonitor",
                daemon=True,
            ).start()
            self.sync_config_listener_stop.clear()
            threading.Thread(
                target=self._config_listener_worker,
                name="CyanDealCloudConfigListener",
                daemon=True,
            ).start()
            if was_running:
                coordinator.request_start()
            else:
                coordinator.reconcile()
            refreshed = service.refresh_devices()
            self._post(
                self._finish_automatic_multidevice_activation,
                refreshed, merged, self._pending_admin_offset,
            )
        except Exception as exc:
            self._post(
                self._sync_log,
                "Đã phát hiện thiết bị thứ hai nhưng chưa chuyển sang đồng bộ an toàn; "
                f"ứng dụng giữ trạng thái an toàn: {exc}",
            )
        finally:
            with self._sync_transition_lock:
                self._sync_transitioning = False

    def _finish_automatic_multidevice_activation(self, status, merged, admin_offset):
        self._apply_remote_config(merged)
        self._pending_admin_offset = int(admin_offset or 0)
        self._update_sync_ui(status)
        self.sync_status.set("Đã phát hiện thiết bị thứ hai · Đồng bộ đa thiết bị đã bật.")
        self._log(
            "Đã tự động chuyển từ chế độ một máy sang đồng bộ đa thiết bị; "
            "quyền quét được quản lý bằng lease độc quyền."
        )

    def _sync_login_ready(
        self, status, merged, sync_ready, config_initialized,
        checkpoint_initialized, config_error, checkpoint_error, admin_offset
    ):
        if merged is not None:
            self._apply_remote_config(merged)
        self.sync_config_ready = bool(sync_ready)
        self.sync_config_initialized = bool(config_initialized)
        self.sync_checkpoint_initialized = bool(checkpoint_initialized)
        self._pending_admin_offset = int(admin_offset or 0)
        self._update_sync_ui(status)
        if config_error:
            self.sync_status.set(
                "Đã đăng nhập, đang chờ máy ưu tiên đồng bộ cấu hình: " + config_error
            )
        if checkpoint_error:
            self.sync_status.set(
                "Đã đăng nhập nhưng checkpoint chưa đồng bộ; tạm khóa quét để tránh gửi trùng: "
                + checkpoint_error
            )
        self._log(
            f"Đã đăng nhập CyanDeal bằng Google · vai trò thiết bị: {status.get('role', 'chưa rõ')}."
        )

    def _sync_login_prepare_failed(self, error):
        self.sync_status.set("Đã đăng nhập Google nhưng chưa khởi tạo được chế độ đa thiết bị.")
        self._log(f"Khởi tạo đồng bộ CyanDeal thất bại: {error}")
        messagebox.showerror("Chưa khởi tạo được đồng bộ", str(error))

    def _device_listener_worker(self):
        service = self.sync_service
        session = service.session if service else None
        if not service or not service.client or not session:
            return

        def on_event(event_name, _payload):
            if event_name not in ("put", "patch"):
                return
            try:
                status = service.refresh_devices()
                self._post(self._update_sync_ui, status)
                if status.get("sync_enabled") and self.sync_coordinator is None:
                    threading.Thread(
                        target=self._activate_multidevice_worker,
                        args=(service, status),
                        name="CyanDealActivateMultiDevice",
                        daemon=True,
                    ).start()
                    return
                if status.get("sync_enabled") and not self.sync_config_initialized:
                    merged = service.initialize_shared_config(self._shared_config_snapshot())
                    self._post(self._finish_cloud_config_sync, merged)
                if status.get("sync_enabled") and not self.sync_checkpoint_initialized:
                    self.watcher.set_state_callback(self._on_watcher_state_change)
                    checkpoint_state = service.synchronize_watcher_state(self.watcher)
                    self._post(self._finish_cloud_checkpoint_sync, checkpoint_state)
            except SyncError as exc:
                self._post(
                    self._sync_log,
                    f"Đang chờ cấu hình từ máy ưu tiên hoặc cloud: {exc}",
                )

        service.client.listen(
            f"users/{session.uid}/devices",
            self.sync_device_listener_stop,
            on_event,
            on_status=lambda message: self._post(self._sync_log, message),
        )

    def _config_listener_worker(self):
        service = self.sync_service
        session = service.session if service else None
        if not service or not service.client or not session:
            return

        def on_event(event_name, _payload):
            if event_name not in ("put", "patch") or not service.sync_enabled:
                return
            try:
                snapshot = service.client.pull_shared_config(session.uid)
                if snapshot:
                    merged = merge_shared_config(self.cfg, snapshot)
                    self._post(self._finish_cloud_config_sync, merged)
            except SyncError as exc:
                self._post(self._sync_log, f"Không tải được cấu hình dùng chung: {exc}")

        service.client.listen(
            f"users/{session.uid}/config",
            self.sync_config_listener_stop,
            on_event,
            on_status=lambda message: self._post(self._sync_log, message),
        )

    def _finish_cloud_config_sync(self, merged):
        self._apply_remote_config(merged)
        self.sync_config_ready = True
        self.sync_config_initialized = True
        self.sync_status.set("Đã đồng bộ cấu hình giữa các thiết bị.")
        self._log("Cấu hình Telegram và danh sách kênh đã được đồng bộ.")
        if self.sync_coordinator:
            threading.Thread(
                target=self.sync_coordinator.reconcile,
                name="CyanDealReconcileAfterConfigSync",
                daemon=True,
            ).start()

    def _finish_cloud_checkpoint_sync(self, checkpoint_state):
        self.sync_checkpoint_initialized = True
        self._pending_admin_offset = int(checkpoint_state.get("telegram_admin_offset", 0) or 0)
        if self.admin_bot:
            self.admin_bot.set_offset(self._pending_admin_offset)
        self.sync_status.set("Đã đồng bộ checkpoint chống gửi trùng giữa các thiết bị.")
        self._log("Đã đồng bộ mốc bài đã quét và dấu vết chống gửi trùng.")
        if self.sync_coordinator and self.sync_config_ready:
            threading.Thread(
                target=self.sync_coordinator.reconcile,
                name="CyanDealReconcileAfterCheckpointSync",
                daemon=True,
            ).start()

    def _on_watcher_state_change(self, state):
        service = self.sync_service
        if not service or not service.sync_enabled:
            return
        try:
            service.publish_shared_checkpoint(state)
            self._cloud_checkpoint_error = None
        except Exception as exc:
            self._cloud_checkpoint_error = str(exc)
            self.stop_event.set()
            self._post(
                self._sync_log,
                "Không lưu được checkpoint lên cloud; đã yêu cầu dừng quét để tránh gửi trùng: "
                + str(exc),
            )
            raise RuntimeError("Cloud checkpoint sync failed; scanner stopped safely.") from exc

    def _handle_checkpoint_failure(self):
        worker = self.worker
        if worker and worker.is_alive() and worker is not threading.current_thread():
            worker.join(timeout=45)
            if worker.is_alive():
                self._sync_log(
                    "Bộ quét chưa thoát sau lỗi checkpoint; quyền quét vẫn được giữ để tránh chạy trùng."
                )
                return
        coordinator = self.sync_coordinator
        if not coordinator:
            return
        try:
            coordinator.request_stop()
        except Exception as exc:
            self._sync_log(f"Không gửi được lệnh dừng lên cloud: {exc}")
            try:
                coordinator.release_for_exit()
            except Exception as stop_exc:
                self._sync_log(
                    f"Chưa xác nhận được dừng an toàn; giữ nguyên quyền quét: {stop_exc}"
                )

    def _apply_remote_config(self, merged):
        self.cfg = dict(merged)
        admin_state = self.cfg.get("telegram_admin_users")
        if isinstance(admin_state, dict):
            try:
                self.admin_store.replace_state(admin_state)
            except Exception as exc:
                self._sync_log(f"Không áp dụng được danh sách Owner/Admin đồng bộ: {exc}")
        self.chat.set(str(self.cfg.get("chat_id", "") or ""))
        self.error_chat.set(str(self.cfg.get("error_chat_id", "") or ""))
        self.channel_config = [
            dict(item) for item in self.cfg.get("telegram_channels", [])
            if isinstance(item, dict)
        ]
        self.watcher.set_channels(self._enabled_sources())
        try:
            save_config(self.cfg, self.config_path)
        except Exception as exc:
            self._sync_log(f"Không lưu được cấu hình vừa đồng bộ xuống máy: {exc}")
        self._refresh_channel_list()
        if self.sync_service:
            self._update_sync_ui(self.sync_service.account_status())

    def _update_sync_ui(self, status):
        role_labels = {
            "preferred": "Máy ưu tiên",
            "standby": "Máy dự phòng",
            "temporary": "Máy tạm thời",
        }
        role = role_labels.get(status.get("role"), status.get("role") or "Chưa xác định")
        email = status.get("email") or "Google account"
        count = int(status.get("device_count", 0) or 0)
        self.sync_status.set(
            f"Đã đăng nhập · {role} · {count}/3 thiết bị"
        )
        self.sync_account_label.set(
            f"Tài khoản: {email} · Đồng bộ cấu hình: "
            f"{'ĐANG BẬT' if status.get('sync_enabled') else 'Chưa cần (mới có một máy)'}"
        )
        self.sync_devices_listbox.delete(0, "end")
        self.sync_device_ids = []
        for device_id, item in (status.get("devices") or {}).items():
            label = item.get("label") or device_id
            device_role = role_labels.get(item.get("role"), item.get("role") or "Thiết bị")
            current = " · Máy này" if device_id == status.get("device_id") else ""
            revoked = " · ĐÃ THU HỒI" if item.get("revoked", False) else ""
            self.sync_device_ids.append(device_id)
            self.sync_devices_listbox.insert(
                "end", f"{device_role} · {label}{current}{revoked}"
            )

    def _refresh_sync_devices(self):
        if not self.sync_service:
            return
        try:
            status = self.sync_service.refresh_devices()
            self._update_sync_ui(status)
        except Exception as exc:
            self._sync_log(f"Chưa làm mới được danh sách thiết bị: {exc}")

    def _on_admin_offset_change(self, offset):
        service = self.sync_service
        if not service or not service.sync_enabled or not self.sync_checkpoint_initialized:
            return
        try:
            state = self.watcher.export_state()
            state["telegram_admin_offset"] = max(
                int(state.get("telegram_admin_offset", 0) or 0),
                int(offset or 0),
            )
            service.publish_shared_checkpoint(state)
        except Exception as exc:
            self._cloud_checkpoint_error = str(exc)
            self.stop_event.set()
            self._post(
                self._sync_log,
                "Không đồng bộ được Telegram admin offset; đã yêu cầu dừng quét an toàn: "
                + str(exc),
            )
            threading.Thread(
                target=self._handle_checkpoint_failure,
                name="CyanDealAdminOffsetFailureRecovery",
                daemon=True,
            ).start()

    def _revoke_selected_device(self):
        if not self.sync_service:
            return
        selected = self.sync_devices_listbox.curselection()
        if not selected:
            messagebox.showinfo("Chọn thiết bị", "Anh chọn một thiết bị trong danh sách trước nhé.")
            return
        index = int(selected[0])
        if index >= len(getattr(self, "sync_device_ids", [])):
            return
        device_id = self.sync_device_ids[index]
        if device_id == self.sync_service.device_id:
            messagebox.showinfo(
                "Thiết bị hiện tại",
                "Để gỡ máy đang dùng, anh chọn Đăng xuất đồng bộ.",
            )
            return
        if not messagebox.askyesno(
            "Thu hồi thiết bị",
            "Thiết bị này sẽ không thể đăng nhập đồng bộ hoặc giành quyền quét nữa. Tiếp tục?",
        ):
            return
        try:
            if not self.sync_service.revoke_device(device_id):
                messagebox.showinfo("Không thay đổi", "Thiết bị này đã được thu hồi hoặc không còn tồn tại.")
                return
            self._update_sync_ui(self.sync_service.account_status())
            self._log(f"Đã thu hồi thiết bị CyanDeal: {device_id}")
        except Exception as exc:
            messagebox.showerror("Không thu hồi được thiết bị", str(exc))

    def _sync_log(self, message):
        self.sync_status.set(str(message))
        self._log(str(message))

    def _logout_google(self):
        if not self.sync_service:
            return
        if self.running and not messagebox.askyesno(
            "Đăng xuất đồng bộ",
            "Thiết bị này đang quét. Đăng xuất sẽ nhường quyền quét cho máy khác nếu có. Tiếp tục?",
        ):
            return
        service = self.sync_service
        try:
            service.close(sign_out=True)
        except Exception as exc:
            messagebox.showerror("Chưa đăng xuất an toàn", str(exc))
            return
        self.sync_monitor_stop.set()
        self.sync_device_listener_stop.set()
        self.sync_config_listener_stop.set()
        self.sync_service = None
        self.sync_coordinator = None
        self.sync_config_ready = False
        self.sync_config_initialized = False
        self.sync_checkpoint_initialized = False
        self.watcher.set_state_callback(None)
        self.sync_status.set("Đã đăng xuất đồng bộ Google. Có thể dùng chế độ một máy.")
        self.sync_account_label.set("Chưa kết nối tài khoản CyanDeal.")
        self.sync_devices_listbox.delete(0, "end")
        self._ensure_admin_bot()
        self._log("Đã đăng xuất tài khoản đồng bộ CyanDeal.")

    def _call_ui_sync(self, callback, timeout=45):
        if threading.current_thread() is threading.main_thread():
            return callback()
        completed = threading.Event()
        result = {}

        def invoke():
            try:
                result["value"] = callback()
            except Exception as exc:
                result["error"] = exc
            finally:
                completed.set()

        self._post(invoke)
        if not completed.wait(timeout):
            raise RuntimeError("Giao diện không phản hồi để hoàn tất chuyển quyền quét.")
        if "error" in result:
            raise result["error"]
        return result.get("value")

    def _coordinator_start(self):
        if self.sync_service and self.sync_service.sync_enabled and not self.sync_config_ready:
            raise SyncError("Chưa nhận được cấu hình dùng chung; thiết bị này chưa được phép quét.")
        if self.sync_service and self.sync_service.sync_enabled:
            self.watcher.set_state_callback(self._on_watcher_state_change)
            checkpoint_state = self.sync_service.synchronize_watcher_state(self.watcher)
            self._pending_admin_offset = int(checkpoint_state.get("telegram_admin_offset", 0) or 0)
            self.sync_checkpoint_initialized = True
        else:
            self.watcher.set_state_callback(None)
            self.sync_checkpoint_initialized = False
        return self._call_ui_sync(self._start_local_scan)

    def _coordinator_stop(self):
        return self._stop_local_scan_for_cloud()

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

    def _save(self, publish_cloud=True):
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
            self._config_edit_generation += 1
            if (
                self.sync_service
                and self.sync_service.sync_enabled
                and self.sync_config_ready
                and publish_cloud
            ):
                self.sync_service.publish_shared_config(self._shared_config_snapshot())
        except Exception as exc:
            messagebox.showerror("Không lưu được cấu hình", str(exc))
            return False
        self._log("Đã lưu cấu hình Telegram.")
        self.status.set("Đã lưu cấu hình Telegram.")
        self._ensure_admin_bot()
        return True

    def _selected_admin_user(self):
        if not hasattr(self, "user_listbox"):
            return None
        selected = self.user_listbox.curselection()
        if not selected or selected[0] >= len(self.user_records):
            return None
        return self.user_records[selected[0]]

    def _refresh_admin_users(self, force=False):
        if not hasattr(self, "user_listbox"):
            return
        selected_user = self._selected_admin_user()
        selected_id = selected_user.get("user_id") if selected_user else None
        snapshot = self.admin_store.snapshot()
        previous_signature = getattr(self, "_admin_users_signature", None)
        previous_snapshot = getattr(self, "_last_admin_snapshot", {"owner_id": "", "admin_ids": []})
        signature = (
            snapshot["owner_id"], tuple(snapshot["admin_ids"]),
            tuple((item["user_id"], item.get("first_name"), item.get("last_name"),
                   item.get("username"), tuple(item.get("permissions", [])))
                  for item in snapshot["users"]),
        )
        signature_changed = signature != previous_signature
        if not force and not signature_changed:
            return
        self._admin_users_signature = signature
        self._last_admin_snapshot = snapshot
        self.user_records = snapshot["users"]
        self.user_listbox.delete(0, "end")
        if hasattr(self, "set_owner_button"):
            self.set_owner_button.configure(
                state="disabled" if snapshot["owner_id"] else "normal"
            )
        selected_index = None
        for index, item in enumerate(self.user_records):
            user_id = item["user_id"]
            name = " ".join(x for x in (item.get("first_name", ""), item.get("last_name", "")) if x).strip()
            name = name or "(Chưa có tên)"
            username = f"@{item['username']}" if item.get("username") else "(không username)"
            role = "OWNER" if user_id == snapshot["owner_id"] else (
                "ADMIN" if user_id in snapshot["admin_ids"] else "Chưa cấp quyền"
            )
            self.user_listbox.insert("end", f"{name} · {username} · ID {user_id} · {role}")
            if user_id == selected_id:
                selected_index = index
        if selected_index is not None:
            self.user_listbox.selection_clear(0, "end")
            self.user_listbox.selection_set(selected_index)
            self.user_listbox.see(selected_index)
            current_item = self.user_records[selected_index]
            old_permissions = selected_user.get("permissions", []) if selected_user else []
            old_role = (
                "owner" if selected_id == previous_snapshot.get("owner_id") else
                "admin" if selected_id in previous_snapshot.get("admin_ids", []) else "user"
            )
            new_role = (
                "owner" if selected_id == snapshot["owner_id"] else
                "admin" if selected_id in snapshot["admin_ids"] else "user"
            )
            if force or old_permissions != current_item.get("permissions", []) or old_role != new_role:
                self._on_admin_user_select()
        else:
            hint = (
                "Chưa có người dùng. Hãy nhắn /start với bot rồi bấm Làm mới danh sách."
                if not self.user_records else "Chọn một người trong danh sách bên trái."
            )
            self.selected_user_label.set(hint)
            for var in self.permission_vars.values():
                var.set(False)
            for widget in self.permission_checkbuttons.values():
                widget.configure(state="disabled")
            self.grant_admin_button.configure(state="disabled")
            self.save_permissions_button.configure(state="disabled")
            self.remove_admin_button.configure(state="disabled")

    def _on_admin_user_select(self, _event=None):
        item = self._selected_admin_user()
        if not item:
            return
        snapshot = self.admin_store.snapshot()
        user_id = item["user_id"]
        name = " ".join(x for x in (item.get("first_name", ""), item.get("last_name", "")) if x).strip()
        username = f"@{item['username']}" if item.get("username") else "không có username"
        role = "Owner — toàn quyền" if user_id == snapshot["owner_id"] else (
            "Admin" if user_id in snapshot["admin_ids"] else "Chưa cấp quyền"
        )
        self.selected_user_label.set(f"{name or 'Người dùng'}\n{username}\nTelegram ID: {user_id}\n{role}")
        permissions = item.get("permissions", [])
        for key, var in self.permission_vars.items():
            var.set(key in permissions)
            self.permission_checkbuttons[key].configure(
                state="disabled" if role.startswith("Owner") else "normal"
            )
        is_admin = user_id in snapshot["admin_ids"]
        self.grant_admin_button.configure(state="disabled" if role.startswith("Owner") else "normal")
        self.save_permissions_button.configure(state="normal" if is_admin else "disabled")
        self.remove_admin_button.configure(state="normal" if is_admin else "disabled")

    def _set_owner_from_ui(self):
        item = self._selected_admin_user()
        if not item:
            messagebox.showinfo("Chọn Owner", "Anh chọn người đã nhắn /start trong danh sách trước nhé.")
            return
        try:
            self.admin_store.set_owner_once(item["user_id"])
            self._refresh_admin_users()
            self._on_admin_user_select()
            self._log(f"Đã thiết lập Owner Telegram User ID {item['user_id']}.")
            self._ensure_admin_bot()
        except Exception as exc:
            messagebox.showerror("Không thiết lập được Owner", str(exc))

    def _selected_permissions(self):
        return [key for key, var in self.permission_vars.items() if var.get()]

    def _add_admin_from_ui(self):
        item = self._selected_admin_user()
        if not item:
            messagebox.showinfo("Chọn người dùng", "Anh chọn một người trong danh sách trước nhé.")
            return
        try:
            user_id = item["user_id"]
            self.admin_store.add_admin(user_id, self._selected_permissions())
            self._refresh_admin_users()
            self._on_admin_user_select()
            self._log(f"Đã cấp/cập nhật quyền Admin cho Telegram User ID {user_id}.")
        except Exception as exc:
            messagebox.showerror("Không cấp được quyền", str(exc))

    def _save_admin_permissions(self):
        item = self._selected_admin_user()
        if not item:
            messagebox.showinfo("Chọn Admin", "Anh chọn một Admin trong danh sách trước nhé.")
            return
        try:
            user_id = item["user_id"]
            self.admin_store.set_admin_permissions(user_id, self._selected_permissions())
            self._refresh_admin_users()
            self._log(f"Đã cập nhật quyền lệnh cho Telegram User ID {user_id}.")
        except Exception as exc:
            messagebox.showerror("Không lưu được quyền", str(exc))

    def _remove_admin_from_ui(self):
        item = self._selected_admin_user()
        if not item:
            messagebox.showinfo("Chọn Admin", "Anh chọn một người trong danh sách trước nhé.")
            return
        user_id = item["user_id"]
        if not messagebox.askyesno("Thu hồi quyền", f"Thu hồi quyền Admin của {user_id}?"):
            return
        try:
            self.admin_store.remove_admin(user_id)
            self._refresh_admin_users()
            self._on_admin_user_select()
            self._log(f"Đã thu hồi quyền Admin của Telegram User ID {user_id}.")
        except Exception as exc:
            messagebox.showerror("Không thu hồi được", str(exc))

    def _enabled_sources(self):
        return tuple(ChannelSource(x["username"], x["label"]) for x in self.channel_config if x.get("enabled"))

    def _refresh_channel_list(self):
        if not hasattr(self, "channel_listbox"):
            return
        self.channel_listbox.delete(0, "end")
        for item in self.channel_config:
            state = "ĐANG BẬT" if item.get("enabled") else "ĐÃ TẮT"
            self.channel_listbox.insert("end", f"{state}  @{item['username']} — {item['label']}")

    def _shared_config_snapshot(self):
        snapshot = dict(self.cfg)
        snapshot["telegram_admin_users"] = self.admin_store.export_state()
        snapshot["telegram_channels"] = [
            dict(item) for item in self.cfg.get("telegram_channels", [])
            if isinstance(item, dict)
        ]
        return snapshot

    def _publish_shared_config_async(self):
        service = self.sync_service
        if not service or not service.sync_enabled or not self.sync_config_ready:
            return
        generation = self._config_edit_generation
        snapshot = self._shared_config_snapshot()
        snapshot["telegram_channels"] = [
            dict(item) for item in self.cfg.get("telegram_channels", [])
            if isinstance(item, dict)
        ]

        def worker():
            with self._config_publish_lock:
                if generation != self._config_edit_generation:
                    return
                try:
                    service.publish_shared_config(snapshot)
                    if generation == self._config_edit_generation:
                        self._post(self.sync_status.set, "Đã đồng bộ cấu hình lên cloud.")
                except Exception as exc:
                    self._post(
                        self._sync_log,
                        f"Chưa đồng bộ được thay đổi cấu hình lên cloud: {exc}",
                    )

        threading.Thread(
            target=worker, name="CyanDealPublishSharedConfig", daemon=True
        ).start()

    def _persist_channels(self):
        self.cfg["telegram_channels"] = [dict(x) for x in self.channel_config]
        try:
            save_config(self.cfg, self.config_path)
            self.watcher.set_channels(self._enabled_sources())
            self._config_edit_generation += 1
            self._publish_shared_config_async()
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
        if not self._save(publish_cloud=False):
            return
        self._publish_shared_config_async()
        try:
            send_message(self.token.get().strip(), self.chat.get().strip(),
                         "✅ CyanDeal Telegram Edition: kết nối nhóm chính thành công.")
            messagebox.showinfo("Thành công", "Đã gửi tin nhắn thử vào nhóm chính.")
        except Exception as exc:
            messagebox.showerror("Không gửi được", str(exc))

    def toggle_scan(self):
        if self.sync_service and self.sync_coordinator:
            threading.Thread(
                target=self._cloud_toggle_worker,
                name="CyanDealCloudToggle",
                daemon=True,
            ).start()
            return
        if self.running:
            self.stop()
        else:
            self.start()

    def start(self):
        # Once a second device is registered, local fallback is forbidden:
        # every start must pass through the exclusive cloud lease coordinator.
        if self.sync_service and self.sync_service.sync_enabled:
            if not self.sync_coordinator:
                messagebox.showwarning(
                    "Đồng bộ chưa sẵn sàng",
                    "Đã có từ 2 thiết bị trở lên nhưng bộ điều phối chưa sẵn sàng. "
                    "CyanDeal tạm khóa khởi động để tránh hai máy cùng quét. "
                    "Anh chờ kết nối đồng bộ ổn định rồi thử lại.",
                )
                return
            if not self.sync_config_ready:
                messagebox.showwarning(
                    "Chưa có cấu hình dùng chung",
                    "Máy ưu tiên cần đồng bộ cấu hình lên cloud trước. Anh mở máy ưu tiên một lần rồi thử lại.",
                )
                return
            threading.Thread(
                target=self._cloud_start_worker,
                name="CyanDealCloudStart",
                daemon=True,
            ).start()
            return
        try:
            self._start_local_scan()
        except Exception as exc:
            messagebox.showerror("Không khởi động được", str(exc))

    def _cloud_start_worker(self):
        try:
            saved = self._call_ui_sync(lambda: self._save(publish_cloud=False))
            if not saved:
                raise RuntimeError("Chưa lưu được cấu hình Telegram.")
            if self.sync_service.sync_enabled and self.sync_config_ready:
                self.sync_service.publish_shared_config(self._shared_config_snapshot())
            self.sync_coordinator.request_start()
            self._post(self.status.set, "Đã gửi yêu cầu khởi động quét cho các thiết bị.")
        except Exception as exc:
            self._post(messagebox.showerror, "Không khởi động được", str(exc))

    def _cloud_stop_worker(self):
        try:
            self.sync_coordinator.request_stop()
            self._post(self.status.set, "Đã gửi yêu cầu dừng quét trên tất cả thiết bị.")
        except Exception as exc:
            self._post(messagebox.showerror, "Không dừng được", str(exc))

    def _cloud_toggle_worker(self):
        try:
            control = self.sync_service.client.read_control(self.sync_service.session.uid)
            if control.get("desired_state") == "running":
                self._cloud_stop_worker()
            else:
                self._cloud_start_worker()
        except Exception as exc:
            self._post(messagebox.showerror, "Không đọc được trạng thái quét", str(exc))

    def stop(self):
        if self.sync_service and self.sync_coordinator:
            threading.Thread(
                target=self._cloud_stop_worker,
                name="CyanDealCloudStop",
                daemon=True,
            ).start()
            return
        if not self.running:
            return
        self.stop_event.set()
        self.scan_button.configure(state="disabled", text="Đang dừng…", bg="#9ca3af", activebackground="#9ca3af")
        self.status.set("Đang dừng theo dõi…")
        self._log("Đã nhận yêu cầu dừng.")

    def _start_local_scan(self):
        if self.running:
            return
        self._cloud_checkpoint_error = None
        if not self._enabled_sources():
            raise RuntimeError("Anh cần bật ít nhất một kênh Telegram.")
        if not self._save(publish_cloud=False):
            raise RuntimeError("Chưa lưu được cấu hình Telegram; chưa bắt đầu quét.")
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
        self._ensure_admin_bot()

    def stop(self):
        if self.sync_service and self.sync_coordinator:
            try:
                self.sync_coordinator.request_stop()
                self.status.set("Đã gửi yêu cầu dừng quét trên tất cả thiết bị.")
            except Exception as exc:
                messagebox.showerror("Không dừng được", str(exc))
            return
        if not self.running:
            return
        self.stop_event.set()
        self.scan_button.configure(state="disabled", text="Đang dừng…", bg="#9ca3af", activebackground="#9ca3af")
        self.status.set("Đang dừng theo dõi…")
        self._log("Đã nhận yêu cầu dừng.")

    def _signal_local_stop(self):
        if self.running:
            self.stop_event.set()
            self.scan_button.configure(
                state="disabled", text="Đang dừng…",
                bg="#9ca3af", activebackground="#9ca3af",
            )
            self.status.set("Đang nhường quyền quét cho thiết bị ưu tiên hơn…")

    def _stop_local_scan_for_cloud(self):
        # Called by the coordinator off the Tk thread. Do not return until both
        # Telegram long-poll and channel watcher have stopped, or keep the lease.
        self._call_ui_sync(self._signal_local_stop)
        self.admin_stop_event.set()
        worker = self.worker
        admin_thread = self.admin_thread
        if worker and worker.is_alive() and worker is not threading.current_thread():
            worker.join(timeout=35)
            if worker.is_alive():
                raise RuntimeError(
                    "Bộ quét Telegram chưa dừng xong; giữ quyền quét để tránh hai máy chạy cùng lúc."
                )
        if admin_thread and admin_thread.is_alive() and admin_thread is not threading.current_thread():
            admin_thread.join(timeout=35)
            if admin_thread.is_alive():
                raise RuntimeError(
                    "Bot quản trị Telegram chưa dừng xong; giữ quyền quét để tránh xung đột getUpdates."
                )
        self.admin_thread = None
        self.admin_bot = None
        self.admin_stop_event = threading.Event()
        self._call_ui_sync(self._finish_stop)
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
                        channel_count = int(result.get("channels_total", len(self._enabled_sources())) or 0)
                        self._post(
                            self._log,
                            f"Đã ghi nhận mốc mới nhất của {channel_count} kênh đang bật; bài cũ được bỏ qua.",
                        )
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
            if self._cloud_checkpoint_error and self.sync_coordinator:
                threading.Thread(
                    target=self._handle_checkpoint_failure,
                    name="CyanDealCheckpointFailureRecovery",
                    daemon=True,
                ).start()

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
        if self.sync_service:
            service = self.sync_service
            self.status.set("Đang dừng an toàn và nhường quyền quét…")

            def close_worker():
                try:
                    # A Google-signed-in single-device installation has no
                    # coordinator yet, but its local watcher/admin poller may
                    # still be active. Stop both before marking this device
                    # offline so shutdown is orderly and never overlaps a
                    # later standby takeover.
                    if not self.sync_coordinator:
                        if self.running:
                            self._stop_local_scan_for_cloud()
                        else:
                            self._stop_admin_bot()
                    service.close()
                except Exception as exc:
                    self._post(
                        messagebox.showerror,
                        "Chưa thể đóng an toàn",
                        f"CyanDeal chưa xác nhận được rằng bộ quét đã dừng: {exc}",
                    )
                    return
                self.sync_monitor_stop.set()
                self.sync_device_listener_stop.set()
                self.sync_config_listener_stop.set()
                self._post(self.root.destroy)

            threading.Thread(
                target=close_worker,
                name="CyanDealSafeShutdown",
                daemon=True,
            ).start()
            return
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
