import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from telegram_admin_bot import AdminUserStore, TelegramAdminBot


class AdminUserStoreTests(unittest.TestCase):
    def test_owner_is_immutable_and_can_manage_admins(self):
        with tempfile.TemporaryDirectory() as folder:
            store = AdminUserStore(Path(folder) / "users.json")
            store.set_owner_once("12345")
            store.add_admin("23456")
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
            first.set_owner_once("111")
            first.add_admin("222")
            second = AdminUserStore(path)
            self.assertEqual(second.snapshot(), {"owner_id": "111", "admin_ids": ["222"]})


class TelegramAdminBotTests(unittest.TestCase):
    def _bot(self, store, **providers):
        return TelegramAdminBot(
            "TOKEN", store, "unused.json",
            history_provider=providers.get("history", lambda _window: []),
            status_provider=providers.get("status", lambda: {"running": True}),
            channels_provider=providers.get("channels", lambda: []),
            test_provider=providers.get("test", lambda: ["nhóm chính"]),
        )

    def test_unauthorized_user_is_blocked(self):
        with tempfile.TemporaryDirectory() as folder:
            store = AdminUserStore(Path(folder) / "users.json")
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


if __name__ == "__main__":
    unittest.main()
