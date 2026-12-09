"""Offline CyanDeal Test Lab: preview sample alerts without Telegram or EXE builds."""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk


SCENARIOS = {
    "deal": {
        "name": "Deal thường",
        "title": "Tai nghe Bluetooth Anker Soundcore",
        "label": "🔥 Deal công nghệ · Giảm 35%",
        "short": "Tai nghe không dây, chống ồn, pin lâu. Giá đang tốt...",
        "full": "Tai nghe không dây Anker Soundcore\nChống ồn chủ động, pin đến 40 giờ.\nGiá ưu đãi trong thời gian giới hạn.",
        "links": ["https://example.com/san-pham-1"],
    },
    "error": {
        "name": "Nhóm lỗi giá",
        "title": "Bàn phím cơ Hi98",
        "label": "🚨 Nhóm lỗi giá · mức giảm 75%",
        "short": "Bàn phím cơ Hi98, giá giảm sâu bất thường...",
        "full": "Bàn phím cơ Hi98\nMức giảm sâu bất thường, cần kiểm tra giá và tồn kho trước khi mua.",
        "links": ["https://example.com/ban-phim"],
    },
    "multi": {
        "name": "Deal nhiều sản phẩm",
        "title": "Combo phụ kiện công nghệ",
        "label": "🔥 Deal công nghệ",
        "short": "Một bài đăng có nhiều sản phẩm và nhiều đường dẫn...",
        "full": "Combo phụ kiện công nghệ\nBài đăng có nhiều lựa chọn sản phẩm. Nhấn MUA NGAY để xem toàn bộ liên kết.",
        "links": [
            "https://example.com/san-pham-1",
            "https://example.com/san-pham-2",
            "https://example.com/san-pham-3",
        ],
    },
    "long": {
        "name": "Deal nội dung dài",
        "title": "Thông tin khuyến mãi chi tiết",
        "label": "🎟️ Deal giảm 40%",
        "short": "Bài đăng có nhiều điều kiện và mô tả dài...",
        "full": "Thông tin khuyến mãi chi tiết\n" + ("Điều kiện áp dụng, thời hạn, phân loại sản phẩm và lưu ý mua hàng. " * 35),
        "links": ["https://example.com/chi-tiet"],
    },
}


def preview_data(scenario: str) -> dict:
    """Return deterministic local sample content; never contacts Telegram."""
    if scenario not in SCENARIOS:
        raise ValueError(f"Kịch bản không hợp lệ: {scenario}")
    item = SCENARIOS[scenario]
    return {
        **item,
        "compact": f"{item['title']}\n{item['label']}\n\n{item['short']}",
        "expanded": f"{item['title']}\n{item['label']}\n\n{item['full']}",
        "purchase": "\n".join(
            f"{index}. {url}" for index, url in enumerate(item["links"], 1)
        ),
    }


class TestLab(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("CyanDeal Test Lab — Offline")
        self.geometry("820x720")
        self.minsize(680, 580)
        self.configure(padx=16, pady=14)
        self.scenario = tk.StringVar(value="deal")
        self.expanded = False
        self._build()
        self.render()

    def _build(self):
        ttk.Label(self, text="CyanDeal Test Lab", font=("Segoe UI", 19, "bold")).pack(anchor="w")
        ttk.Label(
            self,
            text="Phòng thử nghiệm ngoại tuyến · Không gửi tin, không gọi Telegram, không cần build EXE",
            foreground="#64748b",
        ).pack(anchor="w", pady=(2, 14))

        controls = ttk.Frame(self)
        controls.pack(fill="x", pady=(0, 12))
        ttk.Label(controls, text="Kịch bản:").pack(side="left")
        picker = ttk.Combobox(
            controls, textvariable=self.scenario, state="readonly", width=28,
            values=[f"{key} — {value['name']}" for key, value in SCENARIOS.items()],
        )
        picker.current(0)
        picker.pack(side="left", padx=8)
        picker.bind("<<ComboboxSelected>>", self._select_scenario)
        ttk.Button(controls, text="Tạo lại bản xem trước", command=self.render).pack(side="left")

        self.card = tk.Frame(self, bg="#172033", padx=18, pady=16)
        self.card.pack(fill="both", expand=True)
        self.title_label = tk.Label(
            self.card, bg="#172033", fg="white", font=("Segoe UI", 14, "bold"),
            justify="left", anchor="w", wraplength=720,
        )
        self.title_label.pack(fill="x", anchor="w")
        self.label_label = tk.Label(
            self.card, bg="#172033", fg="#fbbf24", font=("Segoe UI", 10, "bold"),
            justify="left", anchor="w", wraplength=720,
        )
        self.label_label.pack(fill="x", pady=(7, 10))
        self.body = tk.Label(
            self.card, bg="#172033", fg="#e2e8f0", font=("Segoe UI", 11),
            justify="left", anchor="w", wraplength=720,
        )
        self.body.pack(fill="x", anchor="w")
        self.more_button = tk.Button(
            self.card, text="⌄  📖 Xem thêm", command=self.toggle_expanded,
            bg="#26354e", fg="#dbeafe", activebackground="#334766",
            activeforeground="white", relief="flat", padx=10, pady=7,
        )
        self.more_button.pack(anchor="w", pady=(14, 8))
        self.source_label = tk.Label(
            self.card, text="🔗 Bài gốc: https://t.me/kenh_demo/123",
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

        ttk.Label(self, text="Kết quả mô phỏng thao tác:", font=("Segoe UI", 10, "bold")).pack(anchor="w", pady=(12, 4))
        self.output = tk.Text(self, height=5, wrap="word", font=("Consolas", 9))
        self.output.pack(fill="x")
        self.output.configure(state="disabled")

    def _selected_key(self):
        value = self.scenario.get().split(" — ", 1)[0]
        return value if value in SCENARIOS else "deal"

    def _select_scenario(self, _event=None):
        self.expanded = False
        self.render()

    def _write_output(self, value):
        self.output.configure(state="normal")
        self.output.delete("1.0", "end")
        self.output.insert("1.0", value)
        self.output.configure(state="disabled")

    def render(self):
        data = preview_data(self._selected_key())
        self.title_label.configure(text=data["title"])
        self.label_label.configure(text=data["label"])
        self.body.configure(text=data["expanded"] if self.expanded else data["short"])
        self.more_button.configure(text="⌃  Thu gọn" if self.expanded else "⌄  📖 Xem thêm")
        self._write_output("Đang xem trước: " + data["name"] + "\nChưa gửi tin nhắn ra Telegram.")

    def toggle_expanded(self):
        self.expanded = not self.expanded
        self.render()

    def show_purchase(self):
        data = preview_data(self._selected_key())
        self._write_output(
            "Mô phỏng nội dung gửi khi bấm MUA NGAY:\n"
            + data["full"] + "\n\n🛒 Link mua sản phẩm:\n" + data["purchase"]
        )


if __name__ == "__main__":
    TestLab().mainloop()
