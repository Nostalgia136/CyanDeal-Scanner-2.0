"""CyanDeal Scanner 2.0 — Telegram-only deal channel monitor."""
from __future__ import annotations

import ctypes
import platform
import sys
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
from pathlib import Path
from tkinter import messagebox, simpledialog, ttk

from app_paths import user_data_dir
from config_store import load_config, save_config
from secret_store import load_secret, save_secret
from telegram_channel_watcher import ChannelPost, ChannelSource, TelegramChannelWatcher
from telegram_sender import send_message
from telegram_admin_bot import AdminUserStore, TelegramAdminBot
from multidevice_sync import MultiDeviceAccountService, SyncSettings, load_public_sync_settings, save_public_sync_settings
from shared_secret import decrypt_shared_bot_token, encrypt_shared_bot_token
from connection_monitor import ConnectionOutageTracker, internet_reachable

POLL_SECONDS = 30
DATA_DIR = user_data_dir()


def startup_is_ready(enabled: bool, token: str, chat_id: str, enabled_channels) -> bool:
    """Return whether automatic monitoring can start with the saved settings."""
    return bool(enabled and str(token or "").strip() and str(chat_id or "").strip() and enabled_channels)


def validate_start_mode(config: dict) -> str:
    """The Telegram Edition has one mode and never requires a marketplace feed."""
    if not config.get("bot_token") or not config.get("chat_id"):
        raise ValueError("Cần cấu hình Bot Token và Chat ID Telegram trước khi theo dõi.")
    return "telegram_only"


class CyanDealApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        root.title("CyanDeal Scanner 2.0 — Telegram Edition")
        screen_w = max(900, root.winfo_screenwidth())
        screen_h = max(680, root.winfo_screenheight())
        initial_w = min(1180, screen_w - 48)
        initial_h = min(860, screen_h - 80)
        root.geometry(f"{initial_w}x{initial_h}")
        root.minsize(min(820, screen_w - 24), min(620, screen_h - 48))
        # Keep typography readable on smaller laptop displays without forcing
        # users to sacrifice content or manually change Windows display scaling.
        self.ui_scale = max(0.82, min(1.0, initial_w / 1180))
        try:
            root.tk.call("tk", "scaling", float(root.tk.call("tk", "scaling")) * self.ui_scale)
        except (tk.TclError, TypeError, ValueError):
            pass

        self.config_path = DATA_DIR / "config.json"
        self.token_path = DATA_DIR / "telegram_bot_token.dpapi"
        self.cfg = load_config(self.config_path)
        self.connection_tracker = ConnectionOutageTracker(DATA_DIR / "connection_state.json")
        self.sync_settings_path = DATA_DIR / "sync_settings.json"
        try:
            self.sync_saved = load_public_sync_settings(self.sync_settings_path)
        except Exception:
            self.sync_saved = {
                "firebase_api_key": "", "database_url": "",
                "google_client_id": "", "issuer_url": "",
            }
        self.sync_service = None
        self.sync_coordinator = None
        self.sync_monitor_stop = threading.Event()
        self.sync_monitor_thread = None
        self._sync_control_requested = False
        self._sync_local_lease = False
        self._sync_scan_credentials = None
        self._sync_restore_pending = bool(
            self.sync_saved.get("issuer_url")
            and (DATA_DIR / "sync_session.dpapi").exists()
        )
        self._sync_restore_failed = False
        legacy_token = str(self.cfg.get("bot_token", "") or "")
        if legacy_token and not self.token_path.exists():
            save_secret(legacy_token, self.token_path)
        self.token = tk.StringVar(value=load_secret(self.token_path) or legacy_token)
        self.chat = tk.StringVar(value=str(self.cfg.get("chat_id", "") or ""))
        self.error_chat = tk.StringVar(value=str(self.cfg.get("error_chat_id", "") or ""))
        self.sync_api_key = tk.StringVar(value=self.sync_saved.get("firebase_api_key", ""))
        self.sync_database_url = tk.StringVar(value=self.sync_saved.get("database_url", ""))
        self.sync_google_client_id = tk.StringVar(value=self.sync_saved.get("google_client_id", ""))
        self.sync_issuer_url = tk.StringVar(value=self.sync_saved.get("issuer_url", ""))
        self.sync_status = tk.StringVar(value="Chưa cấu hình đồng bộ nhiều thiết bị.")
        self.sync_passphrase = tk.StringVar(value="")
        self.autostart_var = tk.BooleanVar(value=bool(self.cfg.get("run_on_startup", True)))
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
        self._apply_windows_startup(self.autostart_var.get())
        if self._sync_restore_pending:
            self.root.after(500, self._sync_restore_session)
        # The preference controls both Windows login startup and automatic
        # monitoring whenever the user opens the app manually.
        if self.autostart_var.get():
            self.root.after(2500, self._auto_start_if_configured)
        self.root.after(3000, self._periodic_refresh_admin_users)

    def _on_workspace_mousewheel(self, event):
        """Route the wheel to the active tab's sole vertical scroll container."""
        try:
            if getattr(self, "_active_tab", "") == "rules":
                target = self.rules_canvas
            else:
                target = self.page_canvas
            if target.winfo_exists():
                units = int(-event.delta / 120)
                if units:
                    target.yview_scroll(units, "units")
        except (tk.TclError, AttributeError):
            pass

    def _on_workspace_horizontal_wheel(self, event):
        """Keep horizontal workspace scrolling unchanged outside the rules tab."""
        try:
            if self.page_canvas.winfo_exists():
                self.page_canvas.xview_scroll(int(-event.delta / 120), "units")
        except tk.TclError:
            pass

    def _auto_start_if_configured(self):
        """Start monitoring after launch when the saved preference is enabled."""
        if self.running:
            return
        if self._sync_restore_pending:
            self.root.after(1000, self._auto_start_if_configured)
            return
        if self._sync_restore_failed:
            self.status.set("Chưa tự quét: không xác minh được phiên đồng bộ nhiều thiết bị.")
            self._log("Tự khởi động bị chặn vì phiên đồng bộ đã lưu không thể xác minh; tránh chạy trùng với máy khác.")
            return
        if self.sync_service is not None and self.sync_service.pairing_required:
            self.status.set("Chưa tự quét: thiết bị này cần được ghép nối trước.")
            return
        enabled_channels = self._enabled_sources()
        if not startup_is_ready(
            self.autostart_var.get(), self.token.get(), self.chat.get(), enabled_channels
        ):
            if self.autostart_var.get():
                if not self.token.get().strip() or not self.chat.get().strip():
                    self.status.set("Chưa tự theo dõi: cần cấu hình Bot Token và Chat ID.")
                    self._log("Tự khởi động bị bỏ qua vì chưa đủ cấu hình Telegram.")
                elif not enabled_channels:
                    self.status.set("Chưa tự theo dõi: cần bật ít nhất một kênh Telegram.")
                    self._log("Tự khởi động bị bỏ qua vì chưa có kênh Telegram nào đang bật.")
            return
        self._log("Tự bắt đầu theo dõi theo tùy chọn đã lưu.")
        self.start()

    def _periodic_refresh_admin_users(self):
        try:
            if self.root.winfo_exists():
                self._refresh_admin_users()
                self.root.after(3000, self._periodic_refresh_admin_users)
        except tk.TclError:
            return

    def _ensure_admin_bot(self):
        """Start the Telegram command bot once a valid bot token is configured."""
        token = self.token.get().strip()
        if not token:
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
            purchase_links_provider=self.watcher.get_purchase_links,
            log=lambda message: self._post(self._log, message),
        )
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
            app_bg = "#f3f4f6"
            style.configure(".", font=("Segoe UI", 16))
            # Keep all structural ttk frames and labels on the same workspace
            # surface as the Tk canvases; otherwise theme defaults show white bands.
            style.configure("TFrame", background=app_bg)
            style.configure("Workspace.TFrame", background=app_bg)
            style.configure("TLabelframe", background=app_bg)
            style.configure("Section.TLabelframe", background=app_bg)
            style.configure("TLabel", font=("Segoe UI", 16), foreground="#1f2937", background=app_bg)
            style.configure("TButton", font=("Segoe UI", 14, "bold"), padding=(12, 6), anchor="center")
            # Hide the native dotted focus rectangle while keeping keyboard
            # focus usable; pressed buttons get a clear sunken interaction state.
            style.configure("TButton", focuscolor="#e5e7eb")
            style.map(
                "TButton",
                relief=[("pressed", "sunken"), ("!pressed", "raised")],
            )
            style.configure("TEntry", font=("Segoe UI", 14), padding=4)
            style.configure("Channel.TEntry", font=("Segoe UI", 14), padding=3)
            style.configure("Channel.TButton", font=("Segoe UI", 14, "bold"), padding=(12, 6), anchor="center")
            # Navigation is rendered with plain Tk buttons below, not native notebook tabs.
            style.configure("Header.TLabel", font=("Segoe UI", 26, "bold"), foreground="#123b5d")
            style.configure("Subtle.TLabel", font=("Segoe UI", 14), foreground="#4b5563")
            style.configure("Section.TLabelframe.Label", font=("Segoe UI", 16, "bold"), foreground="#1f2937")
        except tk.TclError:
            pass

        self.root.configure(bg=app_bg)
        shell = ttk.Frame(self.root, padding=12, style="Workspace.TFrame")
        shell.pack(fill="both", expand=True)

        header = ttk.Frame(shell, style="Workspace.TFrame")
        header.pack(fill="x", pady=(0, 8))
        ttk.Label(header, text="CyanDeal Scanner 2.0", style="Header.TLabel").pack(side="left")
        ttk.Label(
            header,
            text="Telegram Edition · Theo dõi deal công nghệ",
            style="Subtle.TLabel",
        ).pack(side="left", padx=(12, 0), pady=(7, 0))

        # Focus-free navigation labels avoid the dotted Windows focus rectangle
        # entirely. Each tab is a flat clickable surface with explicit selected colors.
        nav = tk.Frame(shell, bg=app_bg, bd=0, highlightthickness=0)
        nav.pack(fill="x", pady=(0, 8))
        # Scrollable workspace: vertical scrolling is always available and
        # horizontal scrolling appears when the window is narrower than the
        # readable content width. The page itself still expands with the window.
        workspace = ttk.Frame(shell, style="Workspace.TFrame")
        workspace.pack(fill="both", expand=True)
        self.page_canvas = tk.Canvas(
            workspace, bg="#f3f4f6", bd=0, highlightthickness=0,
            xscrollincrement=24, yscrollincrement=24,
        )
        self.vertical_scroll = ttk.Scrollbar(
            workspace, orient="vertical", command=self.page_canvas.yview
        )
        horizontal_scroll = ttk.Scrollbar(
            workspace, orient="horizontal", command=self.page_canvas.xview
        )
        self.page_canvas.configure(
            yscrollcommand=self.vertical_scroll.set,
            xscrollcommand=horizontal_scroll.set,
        )
        self.page_canvas.grid(row=0, column=0, sticky="nsew")
        self.vertical_scroll.grid(row=0, column=1, sticky="ns")
        horizontal_scroll.grid(row=1, column=0, sticky="ew")
        workspace.rowconfigure(0, weight=1)
        workspace.columnconfigure(0, weight=1)
        # Tab pages are place-managed, so size the host from the active page
        # instead of forcing every tab to 1100 px tall. This removes the large
        # empty tail on short tabs while preserving scrolling for long pages.
        page_host = ttk.Frame(self.page_canvas, style="Workspace.TFrame")
        self._page_window = self.page_canvas.create_window(
            (0, 0), window=page_host, anchor="nw"
        )
        self.page_host = page_host
        self.page_canvas.bind("<Configure>", lambda _event: self.root.after_idle(self._resize_workspace))
        self.page_canvas.bind_all("<MouseWheel>", self._on_workspace_mousewheel)
        self.page_canvas.bind_all("<Shift-MouseWheel>", self._on_workspace_horizontal_wheel)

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

        overview = ttk.Frame(page_host, padding=10, style="Workspace.TFrame")
        channels_tab = ttk.Frame(page_host, padding=10, style="Workspace.TFrame")
        rules_tab = ttk.Frame(page_host, padding=10, style="Workspace.TFrame")
        users_tab = ttk.Frame(page_host, padding=10, style="Workspace.TFrame")
        sync_tab = ttk.Frame(page_host, padding=10, style="Workspace.TFrame")
        log_tab = ttk.Frame(page_host, padding=10, style="Workspace.TFrame")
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
            relief="raised", overrelief="raised",
            highlightthickness=0, bd=0, width=13, height=1,
            padx=12, pady=6, cursor="hand2",
        )
        self.scan_button.pack(side="left", padx=(0, 8))
        self.check_button = tk.Button(
            action_row, text="Kiểm tra các kênh đang bật", command=self.check_channels,
            font=("Segoe UI", 14, "bold"), fg="#ffffff", bg="#2563eb",
            activeforeground="#ffffff", activebackground="#1d4ed8",
            relief="raised", overrelief="raised",
            highlightthickness=0, bd=0, width=25, height=1,
            padx=12, pady=6, cursor="hand2",
        )
        self.check_button.pack(side="left")
        ttk.Label(
            controls,
            text="Quét toàn bộ các kênh đang bật (ON) trong danh sách.",
            style="Subtle.TLabel",
        ).pack(anchor="w", pady=(9, 0))
        # Use the same flat button language as Start/Stop; no separate color card.
        self.autostart_button = tk.Button(
            controls,
            command=self._toggle_autostart,
            font=("Segoe UI", 13, "bold"),
            fg="#ffffff", relief="raised", overrelief="raised", bd=0,
            highlightthickness=0, width=36, padx=12, pady=8,
            cursor="hand2", activeforeground="#ffffff",
        )
        self.autostart_button.pack(anchor="w", pady=(10, 0))
        ttk.Label(
            controls,
            text="Bật: mở CyanDeal bằng tay hoặc cùng Windows đều tự bắt đầu theo dõi.",
            style="Subtle.TLabel",
            wraplength=1000, justify="left",
        ).pack(anchor="w", pady=(5, 0))
        self._refresh_autostart_button()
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

        # Give this long settings tab its own scrollable content area. The
        # other tabs retain their existing workspace scrolling unchanged.
        rules_viewport = ttk.Frame(rules_tab)
        rules_viewport.pack(fill="both", expand=True)
        self.rules_canvas = tk.Canvas(
            rules_viewport, bd=0, highlightthickness=0, background="#f3f4f6",
            yscrollincrement=24,
        )
        rules_scrollbar = ttk.Scrollbar(
            rules_viewport, orient="vertical", command=self.rules_canvas.yview
        )
        rules_content = ttk.Frame(self.rules_canvas, padding=(2, 2, 12, 12))
        rules_window = self.rules_canvas.create_window(
            (0, 0), window=rules_content, anchor="nw"
        )
        self.rules_canvas.configure(yscrollcommand=rules_scrollbar.set)
        self.rules_canvas.pack(side="left", fill="both", expand=True)
        rules_scrollbar.pack(side="right", fill="y")
        rules_content.bind(
            "<Configure>",
            lambda _event: self.rules_canvas.configure(
                scrollregion=self.rules_canvas.bbox("all")
            ),
        )
        self.rules_canvas.bind(
            "<Configure>",
            lambda event: self.rules_canvas.itemconfigure(rules_window, width=event.width),
        )

        # Connection and filtering rules are secondary settings.
        connection = ttk.LabelFrame(
            rules_content, text="Kết nối Telegram", padding=10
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
        ttk.Button(
            buttons, text="Test cảnh báo lỗi giá", width=22,
            command=self.test_error_price_sequence,
        ).pack(side="left", padx=4)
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
            "schedule": "Tạo và quản lý lịch cá nhân (/taolich, /lich...)",
        }
        for key, label in permission_labels.items():
            var = tk.BooleanVar(value=False)
            self.permission_vars[key] = var
            check = ttk.Checkbutton(access_inner, text=label, variable=var, takefocus=0)
            check.pack(anchor="w", fill="x", pady=3)
            self.permission_checkbuttons[key] = check
        ttk.Separator(access_inner).pack(fill="x", pady=8)
        self.set_owner_button = ttk.Button(
            access_inner, text="Đặt người này làm Owner", command=self._set_owner_from_ui, takefocus=0
        )
        self.set_owner_button.pack(fill="x", pady=3)
        self.grant_admin_button = ttk.Button(
            access_inner, text="Cấp / cập nhật quyền Admin", command=self._add_admin_from_ui, takefocus=0
        )
        self.grant_admin_button.pack(fill="x", pady=3)
        self.save_permissions_button = ttk.Button(
            access_inner, text="Lưu các quyền đã chọn", command=self._save_admin_permissions, takefocus=0
        )
        self.save_permissions_button.pack(fill="x", pady=3)
        self.remove_admin_button = ttk.Button(
            access_inner, text="Thu hồi quyền Admin", command=self._remove_admin_from_ui, takefocus=0
        )
        self.remove_admin_button.pack(fill="x", pady=3)
        ttk.Button(
            access_inner, text="Làm mới danh sách", command=lambda: self._refresh_admin_users(force=True), takefocus=0
        ).pack(fill="x", pady=(8, 3))
        ttk.Label(
            access_inner,
            text="Owner luôn có toàn quyền. Người chưa được cấp quyền không thể chạy lệnh quản trị.",
            style="Subtle.TLabel", wraplength=320, justify="left",
        ).pack(anchor="w", fill="x", pady=(8, 0))
        self._refresh_admin_users()

        rules = ttk.LabelFrame(rules_content, text="Quy tắc nhận deal hiện tại", padding=10)
        rules.pack(fill="both", expand=True)
        ttk.Label(
            rules,
            text="NHÓM DEAL CYAN (🍀): Trong các kênh Telegram đang bật, nhận bài khi có ít nhất một dấu hiệu: "
                 "nhận diện được sản phẩm thuộc danh mục công nghệ/phụ kiện; có đường dẫn sản phẩm từ sàn "
                 "được hỗ trợ; hoặc bài có ảnh đính kèm. Vì vậy bài không cần ghi giá, phần trăm giảm, "
                 "voucher hay từ khóa sale/deal mới được nhận.",
            wraplength=1050, justify="left",
        ).pack(anchor="w")
        ttk.Label(
            rules,
            text="Nếu bài không có tín hiệu lỗi giá hoặc tín hiệu giảm từ 35% trở lên, bài chỉ có chữ "
                 "sẽ được nhận khi nhận diện được sản phẩm công nghệ/phụ kiện hoặc có link sàn hợp lệ. "
                 "Bài có ảnh đính kèm trong kênh đang theo dõi vẫn được nhận dù phần mô tả ít chữ. "
                 "Điều này có thể khiến ảnh không liên quan lọt qua, nên anh hãy kiểm tra cả nhóm bài ảnh "
                 "để đánh giá tỷ lệ nhận nhầm. Bộ lọc không chuyển nguyên văn mọi bài trong kênh.",
            wraplength=1050, justify="left",
        ).pack(anchor="w", pady=(5, 0))
        ttk.Separator(rules, orient="horizontal").pack(fill="x", pady=8)
        ttk.Label(
            rules,
            text="NHÓM LỖI GIÁ (💥): Bài được chuyển vào nhóm này nếu có ít nhất một tín hiệu: "
                 "có từ khóa lỗi giá đã cấu hình; có cụm từ/kèo mạnh như kèo quỷ, kèo hủy diệt, "
                 "giá không tưởng, rẻ sập sàn, đáy lịch sử; giảm từ 70% trở lên; tiết kiệm từ 500.000đ "
                 "trở lên; hoặc đồng thời giảm từ 35% trở lên và tiết kiệm từ 200.000đ trở lên.",
            wraplength=1050, justify="left",
        ).pack(anchor="w")
        ttk.Label(
            rules,
            text="Ngoài các tín hiệu trên, bài đã được nhận diện là nội dung liên quan đến sản phẩm mà có "
                 "từ 50 bình luận trở lên cũng được xếp vào nhóm lỗi giá. Mức giảm từ 35% trở lên nhưng "
                 "chưa đạt ngưỡng lỗi giá được xếp vào nhóm deal thường (🍀); riêng tín hiệu giảm từ 35% "
                 "cũng có thể đưa bài vào nhóm deal thường dù chưa nhận diện được sản phẩm. "
                 "Tín hiệu lỗi giá được xét trước điều kiện liên quan sản phẩm.",
            wraplength=1050, justify="left",
        ).pack(anchor="w", pady=(5, 0))
        ttk.Label(
            rules,
            text="Phần trăm mã/voucher đã sử dụng, phần trăm pin/dung lượng/tiến độ/đánh giá "
                 "không được tính là phần trăm giảm giá; giá bán sản phẩm không bị nhầm thành "
                 "mức tiền tiết kiệm. Nếu chưa cấu hình Chat ID lỗi giá, cảnh báo sẽ gửi về nhóm chính.",
            wraplength=1050, justify="left",
        ).pack(anchor="w", pady=(5, 0))

        # The journal is isolated in its own tab and keeps an independent scrollbar.
        log_box = ttk.LabelFrame(log_tab, text="Nhật ký hoạt động", padding=8)
        log_box.pack(fill="both", expand=True)
        log_frame = ttk.Frame(log_box)
        log_frame.pack(fill="both", expand=True)
        self.log = tk.Text(
            log_frame, height=20, wrap="word", state="disabled",
            font=("Consolas", 12), foreground="#202124",
            background="#ffffff", insertbackground="#202124",
        )
        log_vertical_scroll = ttk.Scrollbar(
            log_frame, orient="vertical", command=self.log.yview
        )
        self.log.configure(yscrollcommand=log_vertical_scroll.set)
        self.log.grid(row=0, column=0, sticky="nsew")
        log_vertical_scroll.grid(row=0, column=1, sticky="ns")
        log_frame.rowconfigure(0, weight=1)
        log_frame.columnconfigure(0, weight=1)

        # Trusted multi-device account and pairing controls.
        sync_box = ttk.LabelFrame(sync_tab, text="Cấu hình đồng bộ an toàn", padding=12)
        sync_box.pack(fill="x", pady=(0, 8))
        self._field(sync_box, "Firebase Web API Key", self.sync_api_key, 0)
        self._field(sync_box, "Realtime Database URL", self.sync_database_url, 1)
        self._field(sync_box, "Google OAuth Client ID", self.sync_google_client_id, 2)
        self._field(sync_box, "Dịch vụ cấp quyền (HTTPS)", self.sync_issuer_url, 3)
        sync_box.columnconfigure(1, weight=1)
        sync_actions = ttk.Frame(sync_box)
        sync_actions.grid(row=4, column=1, sticky="e", pady=6)
        ttk.Button(sync_actions, text="Lưu cấu hình", command=self._save_sync_settings).pack(side="left", padx=4)
        ttk.Button(sync_actions, text="Đăng nhập Google", command=self._sync_sign_in).pack(side="left", padx=4)
        ttk.Label(
            sync_box,
            text="Các thông tin trên là cấu hình công khai của dự án Firebase và địa chỉ dịch vụ. "
                 "Khóa Service Account không được nhập hoặc lưu trong ứng dụng Windows.",
            style="Subtle.TLabel", wraplength=1000, justify="left",
        ).grid(row=5, column=0, columnspan=2, sticky="w", pady=(4, 0))

        pairing_box = ttk.LabelFrame(sync_tab, text="Ghép nối và quản lý thiết bị", padding=12)
        pairing_box.pack(fill="both", expand=True)
        ttk.Label(pairing_box, textvariable=self.sync_status, foreground="#174a75",
                  wraplength=1000, justify="left").pack(anchor="w", pady=(0, 8))
        sync_buttons = ttk.Frame(pairing_box)
        sync_buttons.pack(fill="x", pady=(0, 8))
        ttk.Button(sync_buttons, text="Tạo mã ghép nối", command=self._sync_create_pairing).pack(side="left", padx=(0, 6))
        ttk.Button(sync_buttons, text="Nhập mã ghép nối", command=self._sync_redeem_pairing).pack(side="left", padx=6)
        ttk.Button(sync_buttons, text="Làm mới thiết bị", command=self._sync_refresh_devices).pack(side="left", padx=6)
        ttk.Button(sync_buttons, text="Thu hồi thiết bị chọn", command=self._sync_revoke_selected).pack(side="left", padx=6)

        token_share = ttk.Frame(pairing_box)
        token_share.pack(fill="x", pady=(0, 8))
        ttk.Label(token_share, text="Mật khẩu chia sẻ Bot Token (tối thiểu 16 ký tự):").pack(side="left", padx=(0, 8))
        ttk.Entry(token_share, textvariable=self.sync_passphrase, show="•", width=28).pack(side="left", padx=(0, 8))
        ttk.Button(token_share, text="Mã hóa & chia sẻ Token", command=self._sync_encrypt_token).pack(side="left", padx=4)
        ttk.Button(token_share, text="Giải mã Token trên máy này", command=self._sync_decrypt_token).pack(side="left", padx=4)
        self.sync_device_list = tk.Listbox(
            pairing_box, height=8, exportselection=False, activestyle="none",
            font=("Segoe UI", 13), foreground="#374151", background="#e5e7eb",
            selectbackground="#159b67", selectforeground="#ffffff",
            highlightthickness=1, highlightbackground="#d1d5db", relief="flat", bd=0,
        )
        self.sync_device_list.pack(fill="both", expand=True)
        ttk.Label(
            pairing_box,
            text="Quy trình: đăng nhập trên máy đầu tiên → tạo mã ghép nối → đăng nhập trên máy thứ hai → nhập mã. "
                 "Mã chỉ dùng một lần và hết hạn sau 5 phút. Thu hồi không áp dụng cho máy đang giữ quyền quét.",
            style="Subtle.TLabel", wraplength=1000, justify="left",
        ).pack(anchor="w", pady=(8, 0))

        ttk.Label(
            log_tab,
            text="Lưu ý: Theo dõi gần realtime qua trang xem trước công khai Telegram. "
                 "CyanDeal cần mở và đang theo dõi.",
            style="Subtle.TLabel", wraplength=1050, justify="left",
        ).pack(anchor="w", pady=(8, 0))

    def _show_tab(self, selected):
        """Show one page, expose only its relevant scrollbar, and resize the host."""
        for name, button in self._tab_buttons.items():
            active = name == selected
            button.configure(
                bg="#159b67" if active else "#e5e7eb",
                fg="#ffffff" if active else "#475569",
                relief="flat", bd=0, highlightthickness=0,
            )
        self._active_tab = selected
        self._tab_frames[selected].tkraise()
        # The rules tab owns its own vertical scroll area. Hide the outer
        # scrollbar there so users never see two competing vertical bars.
        if selected == "rules":
            self.vertical_scroll.grid_remove()
        else:
            self.vertical_scroll.grid()
        self.root.after_idle(self._resize_workspace)

    def _resize_workspace(self):
        """Fit short tabs to the viewport and let only genuinely long tabs scroll."""
        try:
            if not self.page_canvas.winfo_exists():
                return
            page = self._tab_frames.get(getattr(self, "_active_tab", "overview"))
            if page is None:
                return
            viewport_w = max(1, self.page_canvas.winfo_width())
            viewport_h = max(1, self.page_canvas.winfo_height())
            requested_h = max(1, page.winfo_reqheight())
            host_w = max(viewport_w, 1100)
            host_h = max(viewport_h, requested_h)
            self.page_canvas.itemconfigure(
                self._page_window, width=host_w, height=host_h
            )
            self.page_canvas.configure(scrollregion=(0, 0, host_w, host_h))
            self.page_canvas.xview_moveto(0)
            self.page_canvas.yview_moveto(0)
        except (tk.TclError, AttributeError):
            return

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

    def _current_sync_settings(self) -> SyncSettings:
        settings = SyncSettings(
            firebase_api_key=self.sync_api_key.get().strip(),
            database_url=self.sync_database_url.get().strip(),
            google_client_id=self.sync_google_client_id.get().strip(),
            issuer_url=self.sync_issuer_url.get().strip(),
        )
        settings.validate()
        return settings

    def _save_sync_settings(self):
        try:
            if self.running or self._sync_control_requested:
                messagebox.showwarning(
                    "Đang theo dõi",
                    "Hãy dừng đồng bộ quét trước khi thay đổi cấu hình dịch vụ.",
                )
                return False
            settings = self._current_sync_settings()
            save_public_sync_settings(self.sync_settings_path, settings)
            self.sync_saved = load_public_sync_settings(self.sync_settings_path)
            if self.sync_service is not None:
                self.sync_monitor_stop.set()
                self.sync_service.close()
            self.sync_service = None
            self.sync_coordinator = None
            self.sync_status.set("Đã lưu cấu hình. Anh có thể đăng nhập Google để ghép nối thiết bị.")
            self._log("Đã lưu cấu hình dịch vụ đồng bộ nhiều thiết bị.")
            return True
        except Exception as exc:
            messagebox.showerror("Cấu hình đồng bộ chưa hợp lệ", str(exc))
            return False

    def _get_sync_service(self):
        if self.sync_service is not None:
            return self.sync_service
        settings = self._current_sync_settings()
        self.sync_service = MultiDeviceAccountService(
            settings,
            DATA_DIR / "sync_session.dpapi",
            DATA_DIR / "sync_device.id",
            platform.node() or "Windows PC",
            device_secret_path=DATA_DIR / "sync_device_secret.dpapi",
        )
        return self.sync_service

    def _sync_restore_session(self):
        if not self._sync_restore_pending:
            return
        # A Windows login can happen before Wi-Fi/Ethernet is ready. Keep the
        # saved session pending and retry instead of permanently disabling auto-start.
        if not internet_reachable(timeout=3):
            self._log("Mạng chưa sẵn sàng; sẽ tự thử khôi phục đồng bộ sau 15 giây.")
            self.root.after(15000, self._sync_restore_session)
            return
        try:
            service = self._get_sync_service()
        except Exception as exc:
            self._sync_restore_failed = True
            self._sync_restore_pending = False
            self._post(self._sync_show_error, str(exc))
            return
        def worker():
            try:
                status = service.restore_session()
                if status is None:
                    raise RuntimeError("Không tìm thấy phiên đồng bộ đã lưu.")
                if not status.get("pairing_required"):
                    try:
                        shared_config = service.initialize_shared_config(dict(self.cfg))
                        self._post(self._sync_apply_shared_config, shared_config)
                    except Exception as sync_error:
                        self._post(self._log, f"Chưa đồng bộ được cấu hình dùng chung: {sync_error}")
                self._sync_restore_failed = False
                self._sync_restore_pending = False
                self._post(self._sync_render_status, status)
                if self.autostart_var.get():
                    self._post(self.root.after, 500, self._auto_start_if_configured)
            except Exception as exc:
                # If connectivity disappeared during the cloud handshake, retry
                # without treating a temporary outage as a revoked/invalid device.
                if not internet_reachable(timeout=3):
                    self._log("Mạng bị ngắt trong lúc khôi phục phiên; sẽ tự thử lại sau 15 giây.")
                    self._post(self.root.after, 15000, self._sync_restore_session)
                else:
                    self._sync_restore_failed = True
                    self._sync_restore_pending = False
                    self._post(self._sync_show_error, str(exc))
        threading.Thread(target=worker, name="CyanDealSyncSessionRestore", daemon=True).start()

    def _sync_sign_in(self):
        if not self._save_sync_settings():
            return
        try:
            service = self._get_sync_service()
        except Exception as exc:
            messagebox.showerror("Không khởi tạo được đồng bộ", str(exc))
            return
        self.sync_status.set("Đang mở trình duyệt để đăng nhập Google…")
        def worker():
            try:
                status = service.sign_in()
                self._sync_restore_failed = False
                if not status.get("pairing_required"):
                    try:
                        shared_config = service.initialize_shared_config(dict(self.cfg))
                        self._post(self._sync_apply_shared_config, shared_config)
                    except Exception as sync_error:
                        self._post(self._log, f"Chưa đồng bộ được cấu hình dùng chung: {sync_error}")
                self._post(self._sync_render_status, status)
            except Exception as exc:
                self._post(self._sync_show_error, str(exc))
        threading.Thread(target=worker, name="CyanDealDeviceSignIn", daemon=True).start()

    def _sync_apply_shared_config(self, shared_config):
        if not isinstance(shared_config, dict):
            return
        self.cfg.update(shared_config)
        self.chat.set(str(self.cfg.get("chat_id") or ""))
        self.error_chat.set(str(self.cfg.get("error_chat_id") or ""))
        channels = self.cfg.get("telegram_channels")
        if isinstance(channels, list):
            self.channel_config = [dict(item) for item in channels if isinstance(item, dict)]
            self.watcher.set_channels(self._enabled_sources())
            self._refresh_channel_list()
        try:
            save_config(self.cfg, self.config_path)
            self._log("Đã đồng bộ cấu hình kênh và nhóm Telegram từ thiết bị tin cậy.")
        except Exception as exc:
            self._log(f"Không lưu được cấu hình sau khi đồng bộ: {exc}")

    def _sync_render_status(self, status):
        if status.get("pairing_required"):
            self.sync_status.set(
                "Đã đăng nhập Google nhưng máy này chưa được ghép nối. "
                "Hãy tạo mã trên một máy đã tin cậy rồi chọn “Nhập mã ghép nối”."
            )
        else:
            count = int(status.get("device_count", 0) or 0)
            self.sync_status.set(
                f"Đã kết nối tài khoản {status.get('email') or status.get('uid')}. "
                f"{count} thiết bị đang hoạt động. "
                + ("Đồng bộ nhiều máy đã sẵn sàng." if status.get("sync_enabled") else "Đang chờ ghép nối thêm thiết bị.")
            )
        self.sync_device_list.delete(0, "end")
        self._sync_device_ids = []
        devices = status.get("devices", {})
        if isinstance(devices, dict):
            for device_id, item in devices.items():
                if not isinstance(item, dict):
                    continue
                self._sync_device_ids.append(device_id)
                revoked = bool(item.get("revoked", False))
                role = str(item.get("role") or "thiết bị")
                label = str(item.get("label") or device_id)
                state = "ĐÃ THU HỒI" if revoked else role.upper()
                self.sync_device_list.insert("end", f"{state} · {label} · {device_id[:8]}")
                if revoked:
                    self.sync_device_list.itemconfig("end", foreground="#9ca3af")

    def _sync_show_error(self, message):
        self.sync_status.set("Đồng bộ gặp lỗi: " + message)
        self._log("Đồng bộ thiết bị: " + message)
        messagebox.showerror("Đồng bộ thiết bị", message)

    def _sync_create_pairing(self):
        if self.sync_service is None:
            messagebox.showwarning("Chưa đăng nhập", "Anh cần đăng nhập trên máy đang hoạt động trước.")
            return
        self.sync_status.set("Đang tạo mã ghép nối…")
        def worker():
            try:
                result = self.sync_service.create_pairing_code()
                self._post(
                    messagebox.showinfo,
                    "Mã ghép nối CyanDeal",
                    f"Mã: {result['pairing_code']}\nCó hiệu lực trong {result['expires_in']} giây.\n\nNhập mã này trên máy cần ghép nối.",
                )
                self._post(self.sync_status.set, "Đã tạo mã ghép nối dùng một lần, hết hạn sau 5 phút.")
            except Exception as exc:
                self._post(self._sync_show_error, str(exc))
        threading.Thread(target=worker, name="CyanDealCreatePairing", daemon=True).start()

    def _sync_redeem_pairing(self):
        if self.sync_service is None:
            messagebox.showwarning("Chưa đăng nhập", "Anh cần đăng nhập Google trên máy này trước.")
            return
        code = simpledialog.askstring("Ghép nối thiết bị", "Nhập mã 20 ký tự được tạo trên máy đang hoạt động:", parent=self.root)
        if not code:
            return
        self.sync_status.set("Đang xác thực mã ghép nối…")
        def worker():
            try:
                status = self.sync_service.redeem_pairing_code(code)
                self._sync_restore_failed = False
                try:
                    shared_config = self.sync_service.initialize_shared_config(dict(self.cfg))
                    self._post(self._sync_apply_shared_config, shared_config)
                except Exception as sync_error:
                    self._post(self._log, f"Chưa đồng bộ được cấu hình dùng chung: {sync_error}")
                self._post(self._sync_render_status, status)
            except Exception as exc:
                self._post(self._sync_show_error, str(exc))
        threading.Thread(target=worker, name="CyanDealRedeemPairing", daemon=True).start()

    def _sync_refresh_devices(self):
        if self.sync_service is None:
            messagebox.showwarning("Chưa đăng nhập", "Anh cần đăng nhập trước.")
            return
        def worker():
            try:
                status = self.sync_service.refresh_devices()
                self._post(self._sync_render_status, status)
            except Exception as exc:
                self._post(self._sync_show_error, str(exc))
        threading.Thread(target=worker, name="CyanDealRefreshDevices", daemon=True).start()

    def _sync_encrypt_token(self):
        token = self.token.get().strip()
        passphrase = self.sync_passphrase.get()
        if not token:
            messagebox.showwarning("Thiếu Bot Token", "Hãy nhập Bot Token Telegram ở tab Kết nối & quy tắc trước.")
            return
        try:
            payload = encrypt_shared_bot_token(token, passphrase)
            self.cfg["telegram_bot_token_encrypted"] = payload
            save_config(self.cfg, self.config_path)
            self._publish_shared_config_async()
            self.sync_passphrase.set("")
            messagebox.showinfo(
                "Đã mã hóa Bot Token",
                "Bot Token đã được mã hóa bằng mật khẩu chia sẻ và đưa vào cấu hình đồng bộ. "
                "Hãy dùng cùng mật khẩu trên thiết bị còn lại để giải mã.",
            )
        except Exception as exc:
            messagebox.showerror("Không mã hóa được Bot Token", str(exc))

    def _sync_decrypt_token(self):
        payload = self.cfg.get("telegram_bot_token_encrypted")
        if not isinstance(payload, dict):
            messagebox.showwarning("Chưa có Bot Token dùng chung", "Thiết bị tin cậy chưa tải lên gói Bot Token đã mã hóa.")
            return
        try:
            token = decrypt_shared_bot_token(payload, self.sync_passphrase.get())
            self.token.set(token)
            self.cfg["bot_token"] = token
            save_secret(token, self.token_path)
            save_config(self.cfg, self.config_path)
            self.sync_passphrase.set("")
            messagebox.showinfo("Đã giải mã Bot Token", "Bot Token đã được lưu cục bộ bằng Windows DPAPI.")
        except Exception as exc:
            messagebox.showerror("Không giải mã được Bot Token", str(exc))

    def _sync_revoke_selected(self):
        if self.sync_service is None or self.sync_service.client is None:
            messagebox.showwarning("Chưa kết nối", "Anh cần đăng nhập trên một thiết bị đã ghép nối.")
            return
        selection = self.sync_device_list.curselection()
        if not selection:
            messagebox.showwarning("Chưa chọn thiết bị", "Anh hãy chọn một thiết bị trong danh sách.")
            return
        index = selection[0]
        device_ids = getattr(self, "_sync_device_ids", [])
        if index >= len(device_ids):
            return
        target = device_ids[index]
        if target == self.sync_service.device_id:
            messagebox.showwarning("Không thể thu hồi", "Đây là thiết bị đang dùng. Hãy chọn thiết bị khác.")
            return
        if not messagebox.askyesno("Thu hồi thiết bị", "Thu hồi quyền truy cập của thiết bị đã chọn?"):
            return
        def worker():
            try:
                self.sync_service.revoke_device(target)
                status = self.sync_service.account_status()
                self._post(self._sync_render_status, status)
            except Exception as exc:
                self._post(self._sync_show_error, str(exc))
        threading.Thread(target=worker, name="CyanDealRevokeDevice", daemon=True).start()

    def _publish_shared_config_async(self):
        if self.sync_service is None or self.sync_service.client is None:
            return
        snapshot = dict(self.cfg)
        def worker():
            try:
                self.sync_service.publish_shared_config(snapshot)
            except Exception as exc:
                self._post(self._log, f"Chưa đẩy được cấu hình dùng chung lên cloud: {exc}")
        threading.Thread(target=worker, name="CyanDealSharedConfigPublisher", daemon=True).start()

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
        self.cfg["run_on_startup"] = bool(self.autostart_var.get())
        self.cfg["telegram_channels"] = [dict(x) for x in self.channel_config]
        # Retain only Telegram-related settings in the active configuration.
        for key in ("tinyfish_api_key", "tinyfish_profile_id", "product_chat_ids", "priority_keywords"):
            self.cfg.pop(key, None)
        try:
            save_secret(token, self.token_path)
            save_config(self.cfg, self.config_path)
            self._apply_windows_startup(self.autostart_var.get())
        except Exception as exc:
            messagebox.showerror("Không lưu được cấu hình", str(exc))
            return False
        self._log("Đã lưu cấu hình Telegram.")
        self.status.set("Đã lưu cấu hình Telegram.")
        self._ensure_admin_bot()
        self._publish_shared_config_async()
        return True

    def _apply_windows_startup(self, enabled: bool):
        """Register or remove the app from the current Windows user's startup."""
        if sys.platform != "win32":
            return
        try:
            import winreg
            run_key = r"Software\Microsoft\Windows\CurrentVersion\Run"
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER, run_key, 0, winreg.KEY_SET_VALUE
            ) as key:
                if enabled:
                    if getattr(sys, "frozen", False):
                        command = f'"{sys.executable}" --autostart'
                    else:
                        script = str(Path(sys.argv[0]).resolve())
                        command = f'"{sys.executable}" "{script}" --autostart'
                    winreg.SetValueEx(key, "CyanDealScanner", 0, winreg.REG_SZ, command)
                else:
                    try:
                        winreg.DeleteValue(key, "CyanDealScanner")
                    except FileNotFoundError:
                        pass
        except Exception as exc:
            self._log(f"Không cập nhật được tự khởi động Windows: {exc}")

    def _refresh_autostart_button(self):
        enabled = bool(self.autostart_var.get())
        if not hasattr(self, "autostart_button"):
            return
        self.autostart_button.configure(
            text=("Tự khởi động cùng Windows: ĐANG BẬT" if enabled
                  else "Tự khởi động cùng Windows: ĐANG TẮT"),
            bg=("#159b67" if enabled else "#6b7280"),
            activebackground=("#118456" if enabled else "#4b5563"),
        )

    def _toggle_autostart(self):
        self.autostart_var.set(not bool(self.autostart_var.get()))
        self._save_startup_preference()
        self._refresh_autostart_button()

    def _save_startup_preference(self):
        self.cfg["run_on_startup"] = bool(self.autostart_var.get())
        try:
            save_config(self.cfg, self.config_path)
            self._apply_windows_startup(self.autostart_var.get())
            state = "đã bật" if self.autostart_var.get() else "đã tắt"
            self._log(f"Tự khởi động cùng Windows {state}.")
        except Exception as exc:
            messagebox.showerror("Không lưu được", f"Không lưu được tùy chọn tự khởi động: {exc}")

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
        for index, item in enumerate(self.channel_config):
            enabled = bool(item.get("enabled"))
            state = "ĐANG BẬT" if enabled else "ĐÃ TẮT"
            self.channel_listbox.insert("end", f"{state}  @{item['username']} — {item['label']}")
            # Show ON/OFF as a clear color state, not just a text marker.
            self.channel_listbox.itemconfig(
                index,
                foreground="#166534" if enabled else "#6b7280",
                background="#dcfce7" if enabled else "#f3f4f6",
            )

    def _persist_channels(self):
        self.cfg["telegram_channels"] = [dict(x) for x in self.channel_config]
        try:
            save_config(self.cfg, self.config_path)
            self.watcher.set_channels(self._enabled_sources())
        except Exception as exc:
            messagebox.showerror("Không lưu được danh sách kênh", str(exc))
            return False
        self._refresh_channel_list()
        self._publish_shared_config_async()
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
        """Run fake posts through the production source matcher before sending them."""
        if not self._save():
            return
        try:
            sample_image = (
                "https://images.unsplash.com/photo-1505740420928-5e560c06d30e"
                "?auto=format&fit=crop&w=900&q=85"
            )
            source = ChannelSource("kiemthunoibo", "KIỂM THỬ NỘI BỘ")
            now_id = int(time.time())
            samples = (
                (
                    "Deal thường — sản phẩm không cần giảm giá",
                    ChannelPost(
                        post_id=now_id,
                        text="Tai nghe Bluetooth UGREEN mẫu CyanDeal Demo\\nGiá tham khảo: 500.000đ. "
                             "Bài thử không có phần trăm giảm hay từ khóa sale.",
                        links=["https://www.lazada.vn/products/demo-earbuds"],
                        channel_username="kiemthunoibo",
                        channel_label="KIỂM THỬ NỘI BỘ",
                    ),
                    "deal",
                ),
                (
                    "Voucher-only — ảnh voucher, không có sản phẩm",
                    ChannelPost(
                        post_id=now_id + 1,
                        text="MÃ GIẢM GIÁ TOÀN SÀN\\nMã giảm 10% cho đơn đủ điều kiện. "
                             "Ví dụ kiểm thử, không phải mã đang hoạt động.",
                        photo_url=sample_image,
                        channel_username="kiemthunoibo",
                        channel_label="KIỂM THỬ NỘI BỘ",
                    ),
                    "deal",
                ),
                (
                    "Lỗi giá — giảm 70%",
                    ChannelPost(
                        post_id=now_id + 2,
                        text="Tai nghe Bluetooth UGREEN mẫu CyanDeal Demo\\n"
                             "Giá tham khảo: 1.290.000đ\\nGiá thử: 387.000đ\\n"
                             "Giảm 70%. Ví dụ kiểm thử, không phải ưu đãi đang diễn ra.",
                        links=["https://www.lazada.vn/products/demo-earbuds"],
                        channel_username="kiemthunoibo",
                        channel_label="KIỂM THỬ NỘI BỘ",
                    ),
                    "error",
                ),
            )
            rejected_post = ChannelPost(
                post_id=now_id + 3,
                text="Bài trò chuyện không liên quan sản phẩm, không có link hoặc ảnh.",
                channel_username="kiemthunoibo",
                channel_label="KIỂM THỬ NỘI BỘ",
            )
            rejected_kind = self.watcher._source_match(rejected_post, source)
            if rejected_kind is not None:
                raise RuntimeError(
                    "Bộ lọc đang nhận nhầm mẫu không liên quan; dừng gửi test để anh không bị đánh giá sai."
                )

            sent_count = 0
            for label, sample_post, expected_kind in samples:
                actual = self.watcher._source_match(sample_post, source)
                if actual is None:
                    raise RuntimeError(f"Bộ lọc loại nhầm mẫu kiểm thử: {label}.")
                actual_kind, _evidence = actual
                if actual_kind != expected_kind:
                    raise RuntimeError(
                        f"Mẫu '{label}' đáng lẽ là {expected_kind} nhưng bộ lọc trả về {actual_kind}; "
                        "đã dừng trước khi gửi để tránh hiển thị kết quả sai."
                    )
                if sent_count:
                    time.sleep(1.1)  # Respect Telegram's per-chat pacing during the manual demo.
                sent = self.watcher._relay_post(
                    sample_post,
                    self.token.get().strip(),
                    self.chat.get().strip(),
                    watcher=self.watcher,
                    kind=actual_kind,
                    error_chat_id=self.error_chat.get().strip(),
                )
                if not sent:
                    raise RuntimeError(f"Không gửi được mẫu đã qua lọc: {label}.")
                sent_count += 1

            messagebox.showinfo(
                "Đã kiểm tra bộ lọc và gửi 3 mẫu",
                "Cả 3 mẫu hợp lệ đã đi qua bộ lọc thật trước khi gửi:\\n"
                "• Deal thường không cần giảm giá → 🍀\\n"
                "• Voucher-only có ảnh → 🎁\\n"
                "• Giảm 70% → 💥\\n\\n"
                "Mẫu trò chuyện không liên quan đã bị bộ lọc loại đúng, không gửi thành deal. "
                "Đây là dữ liệu giả lập; không phải ưu đãi đang hoạt động.",
            )
        except Exception as exc:
            messagebox.showerror("Kiểm thử bộ lọc không đạt", str(exc))

    def test_error_price_sequence(self):
        """Send the exact production alert text five times inside one minute."""
        if not self._save():
            return
        if not messagebox.askyesno(
            "Kiểm thử cảnh báo lỗi giá",
            "CyanDeal sẽ gửi đúng nội dung cảnh báo lỗi giá 5 lần trong 1 phút "
            "(ngay lập tức, sau 12, 24, 36 và 48 giây). "
            "Chỉ gửi vào nhóm lỗi giá; nếu chưa cấu hình nhóm này thì dùng nhóm deal thường. "
            "Không tác động bộ lọc hoặc trạng thái theo dõi. Bắt đầu?",
        ):
            return

        token = self.token.get().strip()
        error_chat = self.error_chat.get().strip()
        destination = error_chat or self.chat.get().strip()
        if not destination:
            messagebox.showwarning("Thiếu Chat ID", "Cần cấu hình nhóm nhận Telegram.")
            return

        from telegram_channel_watcher import ERROR_PRICE_ALERT_TEXT

        state = {"sent": 0, "after_id": None}
        offsets = (0, 12_000, 24_000, 36_000, 48_000)

        def send_next():
            number = state["sent"] + 1
            target = destination
            try:
                try:
                    send_message(token, target, ERROR_PRICE_ALERT_TEXT, parse_mode="HTML")
                except Exception:
                    main_chat = self.chat.get().strip()
                    if not error_chat or not main_chat or main_chat == target:
                        raise
                    target = main_chat
                    send_message(token, target, ERROR_PRICE_ALERT_TEXT, parse_mode="HTML")
                state["sent"] = number
                self._log(
                    f"Đã gửi cảnh báo lỗi giá kiểm thử {number}/5 tới nhóm {target}."
                )
                if number < len(offsets):
                    delay = offsets[number] - offsets[number - 1]
                    state["after_id"] = self.root.after(delay, send_next)
                else:
                    messagebox.showinfo(
                        "Hoàn tất kiểm thử",
                        "Đã gửi đủ 5 tin cảnh báo đúng nội dung, trong khoảng 1 phút.",
                    )
            except Exception as exc:
                self._log(f"Kiểm thử cảnh báo lỗi giá dừng tại lượt {number}/5: {exc}")
                messagebox.showerror(
                    "Kiểm thử bị gián đoạn",
                    f"Đã gửi {state['sent']}/5 tin trước khi gặp lỗi: {exc}",
                )

        send_next()

    def toggle_scan(self):
        if self.running or self._sync_control_requested:
            self.stop()
        else:
            self.start()

    def start(self):
        if self._sync_restore_failed:
            messagebox.showwarning(
                "Chưa xác minh được đồng bộ",
                "CyanDeal không thể xác minh phiên đồng bộ đã lưu. Hãy đăng nhập lại hoặc khôi phục dịch vụ trước khi quét để tránh hai máy chạy trùng.",
            )
            return
        if self.sync_service is not None and self.sync_service.pairing_required:
            messagebox.showwarning(
                "Thiết bị chưa ghép nối",
                "Hãy nhập mã ghép nối từ một thiết bị đã tin cậy trước khi bật quét đồng bộ.",
            )
            return
        if self.running or self._sync_control_requested or not self._save():
            return
        enabled_sources = self._enabled_sources()
        if not enabled_sources:
            messagebox.showwarning("Chưa bật kênh", "Anh cần bật ít nhất một kênh Telegram.")
            return
        self.watcher.set_channels(enabled_sources)
        self._sync_scan_credentials = (
            self.token.get().strip(),
            self.chat.get().strip(),
            self.error_chat.get().strip(),
        )
        if (
            self.sync_service is not None
            and self.sync_service.client is not None
            and self.sync_service.role
        ):
            self._start_cloud_controlled_scan(len(enabled_sources))
        else:
            self._start_local_scan(len(enabled_sources))

    def _start_local_scan(self, channel_count=None):
        if self.running:
            return
        enabled_sources = self._enabled_sources()
        self.watcher.set_channels(enabled_sources)
        credentials = self._sync_scan_credentials or (
            self.token.get().strip(), self.chat.get().strip(), self.error_chat.get().strip()
        )
        self.running = True
        self.stop_event.clear()
        self._post(self._update_scan_button)
        self._post(self.status.set, f"Đang khởi động theo dõi {len(enabled_sources)} kênh Telegram…")
        self._post(self._log, "----------------------------------------")
        self._post(self._log, f"BẮT ĐẦU THEO DÕI {len(enabled_sources)} KÊNH ĐANG BẬT (ON).")
        self._post(self._log, "Các kênh phản hồi trước được xử lý trước; chu kỳ khoảng 30 giây.")
        self.worker = threading.Thread(
            target=self._poll_loop,
            args=credentials,
            name="CyanDealTelegramWatcher",
            daemon=True,
        )
        self.worker.start()

    def _start_cloud_controlled_scan(self, channel_count):
        self._sync_control_requested = True
        def on_start():
            # Pull/merge sent-post history before this device is allowed to send.
            self.sync_service.synchronize_watcher_state(self.watcher)
            self._sync_local_lease = True
            self._start_local_scan(channel_count)

        def on_stop():
            self._stop_local_scan_for_handoff()
            # Do not release the cloud lease if publishing the final checkpoint fails.
            self.sync_service.publish_shared_checkpoint(self.watcher.export_state())
            self._sync_local_lease = False

        def on_status(message):
            if "đã dừng quét trên toàn bộ thiết bị" in str(message).lower():
                self._sync_control_requested = False
                self._sync_local_lease = False
                self._post(self._update_scan_button)
            self._post(self._set_sync_runtime_status, message)

        try:
            monitor_alive = (
                self.sync_coordinator is not None
                and self.sync_monitor_thread is not None
                and self.sync_monitor_thread.is_alive()
            )
            if not monitor_alive:
                self.sync_monitor_stop.clear()
                self.sync_coordinator = self.sync_service.create_coordinator(
                    on_start=on_start,
                    on_stop=on_stop,
                    on_status=on_status,
                )
        except Exception as exc:
            self._sync_control_requested = False
            self._post(self._sync_show_error, str(exc))
            return

        self._post(self._update_scan_button)
        self._post(self.status.set, "Đang xin quyền quét từ CyanDeal Cloud…")
        def request_start():
            try:
                acquired = self.sync_coordinator.request_start()
                if acquired:
                    self._post(self._set_sync_runtime_status, "Thiết bị này đã nhận quyền quét.")
                else:
                    self._post(self._set_sync_runtime_status, "Đã gửi yêu cầu chạy; đang chờ thiết bị giữ quyền chuyển giao.")
            except Exception as exc:
                self._sync_control_requested = False
                self._post(self._update_scan_button)
                self._post(self._sync_show_error, str(exc))
            finally:
                if (
                    self.sync_monitor_thread is None
                    or not self.sync_monitor_thread.is_alive()
                ):
                    self.sync_monitor_thread = threading.Thread(
                        target=self.sync_coordinator.run_monitor,
                        args=(self.sync_monitor_stop,),
                        name="CyanDealCloudRuntimeMonitor",
                        daemon=True,
                    )
                    self.sync_monitor_thread.start()
        threading.Thread(target=request_start, name="CyanDealCloudStartRequest", daemon=True).start()

    def _stop_local_scan_for_handoff(self):
        if not self.running:
            return
        self.stop_event.set()
        worker = self.worker
        if worker and worker is not threading.current_thread():
            worker.join(timeout=75)
            if worker.is_alive():
                raise RuntimeError("Scanner chưa dừng hoàn toàn; giữ nguyên quyền quét để tránh chạy trùng.")
        self.running = False

    def _set_sync_runtime_status(self, message):
        self.status.set(str(message))
        self._log(str(message))

    def _update_scan_button(self):
        if self._sync_control_requested:
            if self.running:
                text, color = "Dừng quét", "#159b67"
            else:
                text, color = "Dừng đồng bộ", "#2563eb"
        elif self.running:
            text, color = "Dừng quét", "#159b67"
        else:
            text, color = "Khởi động", "#dc4c4c"
        self.scan_button.configure(
            state="normal", text=text, bg=color, activebackground=color
        )

    def stop(self):
        if self.sync_coordinator is not None and self._sync_control_requested:
            self.scan_button.configure(state="disabled", text="Đang gửi lệnh dừng…", bg="#9ca3af", activebackground="#9ca3af")
            self.status.set("Đang yêu cầu dừng quét trên tất cả thiết bị…")
            def request_stop():
                try:
                    self.sync_coordinator.request_stop()
                    self._sync_control_requested = False
                    self._sync_local_lease = False
                    self._post(self._finish_stop)
                except Exception as exc:
                    self._post(self._sync_show_error, str(exc))
                    self._post(self._update_scan_button)
            threading.Thread(target=request_stop, name="CyanDealCloudStopRequest", daemon=True).start()
            return
        if not self.running:
            return
        self.stop_event.set()
        self.scan_button.configure(state="disabled", text="Đang dừng…", bg="#9ca3af", activebackground="#9ca3af")
        self.status.set("Đang dừng theo dõi…")
        self._log("Đã nhận yêu cầu dừng.")

    def _finish_stop(self):
        self.running = False
        self._update_scan_button()
        if self._sync_control_requested:
            self.status.set("Quyền quét đã được chuyển sang thiết bị khác. Có thể yêu cầu dừng toàn bộ từ đây.")
        else:
            self.status.set("Đã dừng theo dõi.")
        self._log("ĐÃ DỪNG THEO DÕI.")

    def _check_connection_and_notify(self, token, chat_id):
        event = self.connection_tracker.observe(internet_reachable())
        if not event or not chat_id:
            return
        try:
            if event["event"] in ("disconnected", "disconnected_pending"):
                started = time.strftime("%d/%m/%Y %H:%M:%S", time.localtime(event["started_at"]))
                send_message(
                    token, chat_id,
                    "⚠️ CYANDEAL MẤT KẾT NỐI INTERNET\\n"
                    f"Không thể liên lạc với dịch vụ mạng từ khoảng {started}. "
                    "App sẽ tự thử kết nối lại; chưa cần thao tác thủ công.",
                )
                self.connection_tracker.mark_disconnect_notice_sent()
                self._post(self._log, "Đã gửi cảnh báo mất kết nối vào nhóm Telegram.")
            elif event["event"] in ("reconnected", "reconnected_pending"):
                minutes = event["duration_seconds"] // 60
                seconds = event["duration_seconds"] % 60
                if event.get("disconnect_notice_sent"):
                    message = (
                        "✅ CYANDEAL ĐÃ KẾT NỐI LẠI\\n"
                        f"Thời gian gián đoạn khoảng {minutes} phút {seconds} giây. "
                        "App tiếp tục theo dõi."
                    )
                else:
                    started = time.strftime("%d/%m/%Y %H:%M:%S", time.localtime(event["started_at"]))
                    message = (
                        "⚠️ CYANDEAL TỪNG MẤT KẾT NỐI\\n"
                        f"Phát hiện gián đoạn từ khoảng {started}, kéo dài {minutes} phút {seconds} giây. "
                        "Hiện mạng đã trở lại và app đang tiếp tục theo dõi."
                    )
                send_message(token, chat_id, message)
                self.connection_tracker.mark_recovery_notice_sent()
                self._post(self._log, "Đã gửi thông báo kết nối trở lại vào nhóm Telegram.")
        except Exception as exc:
            self._post(self._log, f"Chưa gửi được thông báo trạng thái kết nối: {exc}")

    def _poll_loop(self, token, chat_id, error_chat_id):
        previous_errors = None
        first_poll = True
        try:
            while not self.stop_event.is_set():
                started = time.monotonic()
                try:
                    self._check_connection_and_notify(token, chat_id)
                    result = self.watcher.poll(token, chat_id, error_chat_id)
                    if self._sync_local_lease and self.sync_service is not None:
                        try:
                            self.sync_service.publish_shared_checkpoint(self.watcher.export_state())
                        except Exception as checkpoint_error:
                            self._post(
                                self._log,
                                f"Chưa đẩy được checkpoint lên cloud; lease heartbeat vẫn tiếp tục: {checkpoint_error}",
                            )
                    diagnostic = self.watcher.get_diagnostics()
                    self._post(self._update_diagnostics, diagnostic)
                    if first_poll and result.get("baseline"):
                        self._post(self._log, f"Đã ghi nhận mốc mới nhất của {result.get('channels_total', 0)} kênh đang bật; bài cũ được bỏ qua.")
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
                    elif previous_errors and not errors:
                        self._post(self._log, "Telegram đã kết nối lại; tiếp tục theo dõi các kênh.")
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
        # Keep the progress state readable: gray background with white text.
        # Tk's disabled state uses disabledforeground, so set it explicitly too.
        self.check_button.configure(
            state="disabled", bg="#9ca3af", fg="#ffffff",
            activebackground="#9ca3af", activeforeground="#ffffff",
            disabledforeground="#ffffff",
        )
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
        # Restore the normal blue button after the check has fully finished.
        self.check_button.configure(
            state="normal", bg="#2563eb", fg="#ffffff",
            activebackground="#1d4ed8", activeforeground="#ffffff",
            disabledforeground="#ffffff",
        )

    def _on_close(self):
        if self.running:
            self.stop_event.set()
        self.sync_monitor_stop.set()
        if self.sync_service is not None:
            try:
                self.sync_service.close()
            except Exception:
                pass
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