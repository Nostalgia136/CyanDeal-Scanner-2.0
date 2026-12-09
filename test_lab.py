"""Offline Test Lab that previews the production CyanDeal Telegram alert renderer."""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from unittest.mock import patch

import telegram_channel_watcher as watcher_module
from telegram_channel_watcher import (
    ChannelPost,
    TelegramChannelWatcher,
    error_price_signal,
)


SCENARIOS = {
    "deal": ChannelPost(
        900001,
        "Tai nghe Bluetooth Anker Soundcore\nGiảm 35% hôm nay.\n"
        "Chống ồn chủ động, pin lâu, phù hợp nghe nhạc và làm việc.",
        "https://images.example.test/anker-headphones.jpg",
        ["https://www.lazada.vn/products/anker-soundcore"],
        "kiemthunoibo",
        "KIỂM THỬ NỘI BỘ",
    ),
    "error": ChannelPost(
        900002,
        "Bàn phím cơ Hi98\nGiá giảm 75% so với giá niêm yết.\n"
        "Cần kiểm tra kỹ giá và tình trạng hàng trước khi mua.",
        "https://images.example.test/keyboard-hi98.jpg",
        ["https://shopee.vn/ban-phim-hi98"],
        "kiemthunoibo",
        "KIỂM THỬ NỘI BỘ",
    ),
    "multi": ChannelPost(
        900003,
        "Combo phụ kiện công nghệ\nGiảm 40% cho nhiều lựa chọn.\n"
        "Bài đăng có ba sản phẩm; mở MUA NGAY để xem toàn bộ liên kết.",
        "",
        [
            "https://www.lazada.vn/products/item-a",
            "https://shopee.vn/item-b",
            "https://tiki.vn/item-c",
        ],
        "kiemthunoibo",
        "KIỂM THỬ NỘI BỘ",
    ),
    "long": ChannelPost(
        900004,
        "Thông tin khuyến mãi chi tiết\nGiảm 40%.\n"
        + ("Điều kiện áp dụng, thời hạn, phân loại sản phẩm và lưu ý mua hàng. " * 85),
        "",
        ["https://www.lazada.vn/products/long-deal"],
        "kiemthunoibo",
        "KIỂM THỬ NỘI BỘ",
    ),
    "amount": ChannelPost(
        900005,
        "Sạc dự phòng Anker\nGiảm tối đa 500.000đ theo chương trình hôm nay.",
        "",
        ["https://www.lazada.vn/products/anker-powerbank"],
        "kiemthunoibo",
        "KIỂM THỬ NỘI BỘ",
    ),
}

SCENARIO_LABELS = {
    "deal": "Deal thường · 35%",
    "error": "Nhóm lỗi giá · 75%",
    "multi": "Nhiều sản phẩm · 3 link",
    "long": "Nội dung dài",
    "amount": "Giảm tiền mặt · 500.000đ",
}


class _DryRunWatcher:
    """Implements only the two watcher hooks used by the production renderer."""

    def _fetch_product_image(self, _url: str) -> str:
        return ""

    def __init__(self):
        self.expanded_text = ""

    def _save_expanded_notification(self, _post, text, purchase_links=None):
        self.expanded_text = text
        return "test-lab-purchase-key"


def build_preview(scenario: str) -> dict:
    """Run the exact production alert formatter while intercepting Telegram delivery."""
    if scenario not in SCENARIOS:
        raise ValueError(f"Kịch bản không hợp lệ: {scenario}")

    post = SCENARIOS[scenario]
    kind, _evidence = error_price_signal(post.text)
    if kind == "none":
        kind = "deal"

    captured = {}
    dry_watcher = _DryRunWatcher()

    def capture_photo(_token, _chat_id, photo_url, caption, keyboard=None):
        captured.update({
            "compact": caption,
            "photo_url": photo_url,
            "keyboard": keyboard or [],
        })
        return {"ok": True, "dry_run": True}

    def capture_text(_token, _chat_id, message, keyboard=None):
        captured.update({
            "compact": message,
            "photo_url": "",
            "keyboard": keyboard or [],
        })
        return {"ok": True, "dry_run": True}

    with (patch.object(watcher_module, "send_photo", side_effect=capture_photo),
          patch.object(watcher_module, "send_message", side_effect=capture_text)):
        sent = TelegramChannelWatcher._relay_post(
            post,
            "TEST_LAB_TOKEN",
            "TEST_LAB_CHAT",
            watcher=dry_watcher,
            kind=kind,
            error_chat_id="TEST_LAB_ERROR_CHAT",
        )

    if not sent or not captured:
        raise RuntimeError("Không dựng được thông báo bằng bộ xử lý CyanDeal.")
    captured["expanded"] = dry_watcher.expanded_text

    keyboard = captured["keyboard"]
    buy_buttons = [
        button for row in keyboard for button in row
        if button.get("text") == "🛒 MUA NGAY"
    ]
    expanded = captured["expanded"]
    return {
        "name": SCENARIO_LABELS[scenario],
        "kind": kind,
        "title": post.text.splitlines()[0],
        "compact": captured["compact"],
        "expanded": expanded,
        "photo_url": captured["photo_url"],
        "keyboard": keyboard,
        "buy_button_count": len(buy_buttons),
        "buy_button": buy_buttons[0] if buy_buttons else None,
        "links": list(post.links),
        "expanded_truncated": len(expanded) >= 3900,
    }


def rule_self_test() -> list[dict]:
    """Exercise the actual classifier against the agreed discount thresholds."""
    cases = [
        ("Giảm 34%", "Giảm 34%", "none"),
        ("Giảm 35%", "Giảm 35%", "deal"),
        ("Giảm 49%", "Giảm 49%", "deal"),
        ("Giảm 50%", "Giảm 50%", "error"),
        ("Giảm 75%", "Giảm 75%", "error"),
        ("Tiết kiệm 500.000đ", "Giảm tối đa 500.000đ", "deal"),
        ("Giá sản phẩm 500K không phải mức giảm", "Giá sản phẩm 500K", "none"),
        ("Phần trăm đã dùng", "Mã đã dùng 90%", "none"),
    ]
    results = []
    for label, sample, expected in cases:
        actual, _evidence = error_price_signal(sample)
        results.append({"label": label, "expected": expected, "actual": actual,
                        "passed": actual == expected})
    return results


class TestLab(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("CyanDeal Test Lab — Production Preview")
        self.geometry("1040x820")
        self.minsize(820, 680)
        self.configure(padx=18, pady=16)
        self.scenario = tk.StringVar(value="deal")
        self.expanded = False
        self._build()
        self.render()

    def _build(self):
        ttk.Label(self, text="CyanDeal Test Lab", font=("Segoe UI", 20, "bold")).pack(anchor="w")
        ttk.Label(
            self,
            text="Xem trước bằng bộ dựng thông báo thật · Chặn gửi Telegram · Không cần build EXE",
            foreground="#64748b",
        ).pack(anchor="w", pady=(3, 14))

        top = ttk.Frame(self)
        top.pack(fill="x", pady=(0, 12))
        ttk.Label(top, text="Tình huống:").pack(side="left")
        self.picker = ttk.Combobox(
            top, textvariable=self.scenario, state="readonly", width=34,
            values=[f"{key} — {label}" for key, label in SCENARIO_LABELS.items()],
        )
        self.picker.current(0)
        self.picker.pack(side="left", padx=8)
        self.picker.bind("<<ComboboxSelected>>", self._select)
        ttk.Button(top, text="Chạy lại kiểm thử", command=self.render).pack(side="left")
        ttk.Button(top, text="Kiểm tra bộ lọc", command=self.show_rules).pack(side="left", padx=(8, 0))
        ttk.Button(top, text="Nguyên tắc chọn kênh", command=self.show_channels).pack(side="left", padx=(8, 0))

        self.status = ttk.Label(self, text="", font=("Segoe UI", 10, "bold"))
        self.status.pack(anchor="w", pady=(0, 8))

        self.card = tk.Frame(self, bg="#172033", padx=20, pady=18)
        self.card.pack(fill="both", expand=True)
        self.image_slot = tk.Label(
            self.card, text="KHU VỰC ẢNH SẢN PHẨM", bg="#26354e", fg="#cbd5e1",
            font=("Segoe UI", 10, "bold"), height=4,
        )
        self.image_slot.pack(fill="x", pady=(0, 12))
        self.title_label = tk.Label(
            self.card, bg="#172033", fg="white", font=("Segoe UI", 15, "bold"),
            justify="left", anchor="w", wraplength=900,
        )
        self.title_label.pack(fill="x", anchor="w")
        self.label_label = tk.Label(
            self.card, bg="#172033", fg="#fbbf24", font=("Segoe UI", 10, "bold"),
            justify="left", anchor="w", wraplength=900,
        )
        self.label_label.pack(fill="x", pady=(7, 10))
        self.body = tk.Label(
            self.card, bg="#172033", fg="#e2e8f0", font=("Segoe UI", 11),
            justify="left", anchor="w", wraplength=900,
        )
        self.body.pack(fill="x", anchor="w")
        self.more_button = tk.Button(
            self.card, text="⌄  📖 Xem thêm", command=self.toggle_expanded,
            bg="#26354e", fg="#dbeafe", activebackground="#334766",
            activeforeground="white", relief="flat", padx=12, pady=7,
        )
        self.more_button.pack(anchor="w", pady=(14, 8))
        self.source_label = tk.Label(
            self.card, text="🧪 Tin kiểm thử nội bộ — không có bài đăng gốc",
            bg="#172033", fg="#93c5fd", font=("Segoe UI", 9), anchor="w",
        )
        self.source_label.pack(fill="x", pady=(0, 12))
        self.buy_button = tk.Button(
            self.card, text="🛒 MUA NGAY", command=self.show_purchase,
            bg="#16a34a", fg="white", activebackground="#15803d",
            activeforeground="white", relief="flat", font=("Segoe UI", 10, "bold"),
            padx=18, pady=10,
        )
        self.buy_button.pack(fill="x", side="bottom")

        ttk.Label(self, text="Kết quả thực tế từ bộ dựng thông báo:", font=("Segoe UI", 10, "bold")).pack(
            anchor="w", pady=(12, 4)
        )
        self.output = tk.Text(self, height=7, wrap="word", font=("Consolas", 9))
        self.output.pack(fill="x")
        self.output.configure(state="disabled")

    def _selected_key(self):
        return self.scenario.get().split(" — ", 1)[0]

    def _select(self, _event=None):
        self.expanded = False
        self.render()

    def _write_output(self, value):
        self.output.configure(state="normal")
        self.output.delete("1.0", "end")
        self.output.insert("1.0", value)
        self.output.configure(state="disabled")

    def render(self):
        try:
            data = build_preview(self._selected_key())
        except Exception as exc:
            self.status.configure(text=f"KIỂM THỬ LỖI: {exc}", foreground="#dc2626")
            return

        self.current = data
        self.title_label.configure(text=data["title"])
        detail_line = next(
            (line for line in data["expanded"].splitlines()
             if line.startswith(("🚨 Nhóm lỗi giá", "🎟️ Deal giảm", "🔥 Deal công nghệ"))),
            "🔥 Deal công nghệ",
        )
        self.label_label.configure(text=detail_line)
        description_lines = data["expanded"].splitlines()
        if len(description_lines) > 1 and description_lines[1] == detail_line:
            description_lines = description_lines[:1] + description_lines[2:]
        description = "\n".join(description_lines)
        if self.expanded:
            self.body.configure(text=description)
        else:
            compact_lines = data["compact"].splitlines()
            # Hide title and classification because both are already displayed above.
            body_lines = compact_lines[2:]
            self.body.configure(text="\n".join(body_lines))
        self.more_button.configure(text="⌃  Thu gọn" if self.expanded else "⌄  📖 Xem thêm")
        self.image_slot.configure(
            text=("ẢNH SẢN PHẨM: " + data["photo_url"]) if data["photo_url"]
            else "Không có ảnh sản phẩm trong bài kiểm thử"
        )
        status = (
            f"Đã dựng bằng logic thật · {data['buy_button_count']} nút MUA NGAY · Không gửi Telegram"
        )
        if data["expanded_truncated"]:
            status += " · CẢNH BÁO: nội dung dài đang chạm giới hạn cắt 3.900 ký tự"
        self.status.configure(
            text=status,
            foreground="#b45309" if data["expanded_truncated"] else "#15803d",
        )
        self._write_output(
            "TIN RÚT GỌN:\n" + data["compact"] +
            "\n\nTIN MỞ RỘNG:\n" + data["expanded"] +
            "\n\nNÚT MUA NGAY: " + str(data["buy_button"]) +
            "\n\nLINK SẢN PHẨM:\n" + "\n".join(data["links"])
        )

    def show_rules(self):
        results = rule_self_test()
        lines = ["KIỂM TRA BỘ LỌC BẰNG HÀM PHÂN LOẠI THẬT:"]
        lines.extend(
            f"{'PASS' if item['passed'] else 'FAIL'} · {item['label']} → "
            f"{item['actual']} (mong đợi: {item['expected']})"
            for item in results
        )
        self._write_output("\n".join(lines))

    def show_channels(self):
        self._write_output(
            "NGUYÊN TẮC THEO DÕI KÊNH:\n"
            "• Chỉ quét những kênh đang bật ON trong tab Quản lý kênh của ứng dụng.\n"
            "• Kênh OFF không được đưa vào hàng đợi quét.\n"
            "• Bật/tắt và lưu danh sách sẽ cập nhật nguồn quét cho lượt tiếp theo.\n"
            "• Test Lab chỉ xem trước nội dung cảnh báo; không đọc cấu hình kênh thật."
        )

    def toggle_expanded(self):
        self.expanded = not self.expanded
        self.render()

    def show_purchase(self):
        data = self.current
        self._write_output(
            "MÔ PHỎNG KHI BẤM MUA NGAY (không gửi Telegram):\n" +
            data["expanded"] + "\n\n" +
            "\n".join(f"{i}. {url}" for i, url in enumerate(data["links"], 1))
        )


if __name__ == "__main__":
    TestLab().mainloop()
