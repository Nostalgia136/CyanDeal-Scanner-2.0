import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from telegram_admin_bot import AdminUserStore, TelegramAdminBot


class AdminUserStoreTests(unittest.TestCase):
    def test_owner_is_immutable_and_can_manage_admins(self):
        with tempfile.TemporaryDirectory() as folder:
            store = AdminUserStore(Path(folder) / "users.json")
            store.record_user({"id": 12345, "first_name": "Owner"})
            store.record_user({"id": 23456, "first_name": "Admin"})
            store.set_owner_once("12345")
            store.add_admin("23456", ["recent", "status"])
            self.assertEqual(store.role("12345"), "owner")
            self.assertEqual(store.role("23456"), "admin")
            with self.assertRaisesRegex(ValueError, "không thể thay đổi"):
                store.set_owner_once("99999")
            with self.assertRaisesRegex(ValueError, "Không thể thu hồi quyền Owner"):
                store.remove_admin("12345")
            store.remove_admin("23456")
            self.assertEqual(store.role("23456"), "")

    def test_admin_registry_persists(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "users.json"
            first = AdminUserStore(path)
            first.record_user({"id": 111, "first_name": "Owner"})
            first.record_user({"id": 222, "first_name": "Admin"})
            first.set_owner_once("111")
            first.add_admin("222", ["recent", "status"])
            second = AdminUserStore(path)
            self.assertEqual(second.snapshot()["owner_id"], "111")
            self.assertEqual(second.snapshot()["admin_ids"], ["222"])
            admin = next(user for user in second.snapshot()["users"] if user["user_id"] == "222")
            self.assertEqual(admin["permissions"], ["recent", "status"])


class TelegramAdminBotTests(unittest.TestCase):
    def _bot(self, store, **providers):
        return TelegramAdminBot(
            "TOKEN", store, "unused.json",
            history_provider=providers.get("history", lambda _window: []),
            status_provider=providers.get("status", lambda: {"running": True}),
            channels_provider=providers.get("channels", lambda: []),
            test_provider=providers.get("test", lambda: ["nhóm chính"]),
            expanded_provider=providers.get("expanded"),
            purchase_links_provider=providers.get("purchase_links"),
        )

    def test_unauthorized_user_is_blocked(self):
        with tempfile.TemporaryDirectory() as folder:
            store = AdminUserStore(Path(folder) / "users.json")
            store.record_user({"id": 100, "first_name": "Owner"})
            store.set_owner_once("100")
            bot = self._bot(store)
            bot._send = Mock()
            bot._handle_command({
                "chat": {"id": 500}, "from": {"id": 999},
                "text": "/status",
            })
            self.assertIn("chưa được Owner cấp quyền", bot._send.call_args.args[1])

    def test_admin_cannot_grant_admin(self):
        with tempfile.TemporaryDirectory() as folder:
            store = AdminUserStore(Path(folder) / "users.json")
            store.record_user({"id": 100, "first_name": "Owner"})
            store.record_user({"id": 200, "first_name": "Admin"})
            store.record_user({"id": 300, "first_name": "Candidate"})
            store.set_owner_once("100")
            store.add_admin("200")
            bot = self._bot(store)
            bot._send = Mock()
            bot._handle_command({
                "chat": {"id": 500}, "from": {"id": 200},
                "text": "/addadmin 300",
            })
            self.assertIn("Chỉ Owner", bot._send.call_args.args[1])
            self.assertEqual(store.role("300"), "")

    def test_owner_can_grant_admin(self):
        with tempfile.TemporaryDirectory() as folder:
            store = AdminUserStore(Path(folder) / "users.json")
            store.record_user({"id": 100, "first_name": "Owner"})
            store.record_user({"id": 300, "first_name": "Candidate"})
            store.set_owner_once("100")
            bot = self._bot(store)
            bot._send = Mock()
            bot._handle_command({
                "chat": {"id": 500}, "from": {"id": 100},
                "text": "/addadmin 300",
            })
            self.assertEqual(store.role("300"), "admin")

    def test_recent_default_is_20_minutes_and_uses_pagination(self):
        with tempfile.TemporaryDirectory() as folder:
            store = AdminUserStore(Path(folder) / "users.json")
            store.record_user({"id": 100, "first_name": "Owner"})
            store.set_owner_once("100")
            history = Mock(return_value=[])
            bot = self._bot(store, history=history)
            bot._send = Mock()
            bot._handle_command({
                "chat": {"id": 500}, "from": {"id": 100},
                "text": "/recent",
            })
            history.assert_called_once_with(20)
            self.assertIn("20 phút", bot._send.call_args.args[1])

    def test_start_discovers_user_and_command_permissions_are_enforced(self):
        with tempfile.TemporaryDirectory() as folder:
            store = AdminUserStore(Path(folder) / "users.json")
            store.record_user({"id": 100, "first_name": "Owner"})
            store.set_owner_once("100")
            bot = self._bot(store)
            bot._send = Mock()
            bot._handle_command({
                "chat": {"id": 200}, "from": {"id": 200, "first_name": "New", "username": "new_user"},
                "text": "/start",
            })
            discovered = next(user for user in store.snapshot()["users"] if user["user_id"] == "200")
            self.assertEqual(discovered["username"], "new_user")
            store.add_admin("200", ["recent"])
            self.assertTrue(store.is_allowed("200", "recent"))
            self.assertFalse(store.is_allowed("200", "test"))
            bot._handle_command({
                "chat": {"id": 200}, "from": {"id": 200},
                "text": "/test",
            })
            self.assertIn("chưa được cấp quyền /test", bot._send.call_args.args[1])

    def test_expand_callback_edits_original_message_instead_of_sending_new_one(self):
        with tempfile.TemporaryDirectory() as folder:
            store = AdminUserStore(Path(folder) / "users.json")
            bot = self._bot(store, expanded=lambda key: f"Full deal detail {key}")
            bot._answer_callback = Mock()
            bot._send = Mock()
            bot._expand_alert_in_place = Mock()
            message = {"message_id": 44, "chat": {"id": -100123}, "text": "Short alert"}
            bot._handle_callback({
                "id": "callback-1",
                "from": {"id": 999},
                "message": message,
                "data": "more:abc123",
            })
            bot._answer_callback.assert_called_once_with("callback-1", "Đã mở rộng nội dung.")
            bot._expand_alert_in_place.assert_called_once_with(message, "Full deal detail abc123")
            bot._send.assert_not_called()

    def test_expand_photo_alert_uses_edit_caption_and_keeps_purchase_buttons(self):
        with tempfile.TemporaryDirectory() as folder:
            store = AdminUserStore(Path(folder) / "users.json")
            bot = self._bot(store)
            bot._api = Mock(return_value={"ok": True})
            message = {
                "message_id": 44, "chat": {"id": -100123}, "photo": [{"file_id": "photo"}],
                "reply_markup": {"inline_keyboard": [
                    [{"text": "MUA NGAY", "url": "https://shop.example/item"}],
                    [{"text": "Xem thêm", "callback_data": "more:abc"}],
                ]},
            }
            bot._expand_alert_in_place(message, "Chi tiết đầy đủ")
            args = bot._api.call_args
            self.assertEqual(args.args[0], "editMessageCaption")
            self.assertEqual(args.args[1]["caption"], "Chi tiết đầy đủ")
            self.assertEqual(args.args[1]["reply_markup"]["inline_keyboard"], [
                [{"text": "MUA NGAY", "url": "https://shop.example/item"}]
            ])


    def test_expand_long_photo_alert_sends_full_detail_without_caption_truncation(self):
        with tempfile.TemporaryDirectory() as folder:
            store = AdminUserStore(Path(folder) / "users.json")
            bot = self._bot(store)
            bot._api = Mock(return_value={"ok": True})
            bot._send = Mock(return_value={"ok": True})
            message = {
                "message_id": 44, "chat": {"id": -100123},
                "photo": [{"file_id": "photo"}],
                "reply_markup": {"inline_keyboard": [
                    [{"text": "MUA NGAY", "url": "https://shop.example/item"}],
                    [{"text": "Xem thêm", "callback_data": "more:abc"}],
                ]},
            }
            detail = "Mô tả đầy đủ. " * 120
            bot._expand_alert_in_place(message, detail)
            bot._send.assert_called_once_with("-100123", detail)
            bot._api.assert_called_once_with("editMessageReplyMarkup", {
                "chat_id": "-100123", "message_id": 44,
                "reply_markup": {"inline_keyboard": [
                    [{"text": "MUA NGAY", "url": "https://shop.example/item"}]
                ]},
            })

    def test_buy_callback_sends_one_message_with_description_and_all_links(self):
        with tempfile.TemporaryDirectory() as folder:
            store = AdminUserStore(Path(folder) / "users.json")
            links = [
                "https://www.lazada.vn/products/item-a",
                "https://shopee.vn/item-b",
            ]
            description = "Bàn phím cơ giảm giá.\\nThông tin và điều kiện áp dụng."
            bot = self._bot(
                store,
                purchase_links=lambda key: links,
                expanded=lambda key: description,
            )
            bot._answer_callback = Mock()
            bot._api = Mock(return_value={"ok": True})
            message = {"message_id": 44, "chat": {"id": -100123}}
            bot._handle_callback({
                "id": "callback-buy",
                "from": {"id": 999},
                "message": message,
                "data": "buy:abc123",
            })
            bot._answer_callback.assert_called_once_with(
                "callback-buy", "Đã gửi mô tả và toàn bộ link sản phẩm."
            )
            args = bot._api.call_args
            self.assertEqual(args.args[0], "sendMessage")
            self.assertEqual(args.args[1]["chat_id"], "-100123")
            sent_text = args.args[1]["text"]
            self.assertIn(description, sent_text)
            self.assertIn(links[0], sent_text)
            self.assertIn(links[1], sent_text)
            self.assertNotIn("inline_keyboard", args.args[1])


if __name__ == "__main__":
    unittest.main()
