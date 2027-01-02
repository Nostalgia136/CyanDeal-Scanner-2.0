import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from telegram_schedule import DealScheduleStore, parse_schedule_message
from telegram_admin_bot import AdminUserStore, TelegramAdminBot


class DealScheduleStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.path = Path(self.temp.name) / "deal_schedules.json"
        self.store = DealScheduleStore(self.path)
        self.now = datetime.now().astimezone()

    def tearDown(self):
        self.temp.cleanup()

    def future_text(self, minutes=60):
        return (self.now + timedelta(minutes=minutes)).strftime("%Y-%m-%d %H:%M")

    def test_parse_short_schedule_defaults_to_automatic_reminders_and_current_year(self):
        now = datetime(2026, 12, 18, 9, 0).astimezone()
        due_text, title, reminder = parse_schedule_message("19/12 9:00 Săn deal 100%", now)
        self.assertEqual(due_text, "2026-12-19 09:00")
        self.assertEqual(title, "Săn deal 100%")
        self.assertEqual(reminder, 15)

    def test_parse_short_schedule_accepts_explicit_reminder(self):
        now = datetime(2026, 12, 18, 9, 0).astimezone()
        due_text, title, reminder = parse_schedule_message("19/12 12:00 Săn deal 100%, 1p", now)
        self.assertEqual(due_text, "2026-12-19 12:00")
        self.assertEqual(title, "Săn deal 100%")
        self.assertEqual(reminder, 15)

    def test_parse_short_schedule_accepts_flexible_hour_formats(self):
        now = datetime(2026, 12, 18, 9, 0).astimezone()
        cases = {
            "9:1": "09:01",
            "9:01": "09:01",
            "09:01": "09:01",
            "9h1": "09:01",
            "9h1p": "09:01",
            "9h01": "09:01",
            "9h": "09:00",
            "9": "09:00",
            "21h": "21:00",
            "21:30": "21:30",
        }
        for entered, expected in cases.items():
            with self.subTest(entered=entered):
                due_text, title, reminder = parse_schedule_message(
                    f"19/12 {entered} Săn deal", now
                )
                self.assertEqual(due_text, f"2026-12-19 {expected}")
                self.assertEqual(title, "Săn deal")
                self.assertEqual(reminder, 15)

    def test_parse_short_schedule_validates_date_and_time(self):
        now = datetime(2026, 12, 18, 9, 0).astimezone()
        for invalid in ("32/12 25:00 Deal", "19/12 24h Deal", "19/12 9:60 Deal",
                        "19/12 9: Deal", "19/12 Deal"):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                parse_schedule_message(invalid, now)

    def test_edit_schedule_datetime_accepts_flexible_clock(self):
        self.assertEqual(
            DealScheduleStore.parse_local_datetime("2026-12-19 9:1").strftime("%H:%M"),
            "09:01",
        )
        self.assertEqual(
            DealScheduleStore.parse_local_datetime("2026-12-19 9h").strftime("%H:%M"),
            "09:00",
        )


    def test_add_persists_local_timezone_and_user_scope(self):
        item = self.store.add("1001", "1001", self.future_text(), "Deal giảm 50%", 15, now=self.now)
        self.assertTrue(datetime.fromisoformat(item["due_at"]).tzinfo)
        self.assertEqual(len(self.store.list_for_user("1001", "1001")), 1)
        self.assertEqual(self.store.list_for_user("2002", "2002"), [])
        reloaded = DealScheduleStore(self.path)
        self.assertEqual(reloaded.list_for_user("1001", "1001")[0]["id"], item["id"])


    def test_schedules_are_isolated_between_private_chat_and_group(self):
        private = self.store.add("1001", "1001", self.future_text(), "Lịch riêng", 15, now=self.now)
        group = self.store.add("1001", "-2002", self.future_text(90), "Lịch nhóm", 15, now=self.now)
        self.assertEqual([x["id"] for x in self.store.list_for_user("1001", "1001")], [private["id"]])
        self.assertEqual([x["id"] for x in self.store.list_for_user("1001", "-2002")], [group["id"]])
        with self.assertRaises(ValueError):
            self.store.delete("1001", "-2002", private["id"])
        with self.assertRaises(ValueError):
            self.store.set_active("1001", "-2002", private["id"], False)
        with self.assertRaises(ValueError):
            self.store.update("1001", "-2002", private["id"], self.future_text(120), "Không được sửa", 15, now=self.now)

    def test_rejects_invalid_or_past_schedule(self):
        with self.assertRaises(ValueError):
            self.store.add("1001", "1001", "not-a-date", "Deal", now=self.now)
        past = (self.now - timedelta(minutes=1)).strftime("%Y-%m-%d %H:%M")
        with self.assertRaises(ValueError):
            self.store.add("1001", "1001", past, "Deal", now=self.now)

    def test_automatic_15_10_5_and_due_notifications_are_sent_once(self):
        item = self.store.add("1001", "1001", self.future_text(60), "Deal flash sale", 15, now=self.now)
        due = datetime.fromisoformat(item["due_at"])
        for minutes, phase in ((15, "before_15"), (10, "before_10"), (5, "before_5")):
            point = due - timedelta(minutes=minutes)
            notifications = self.store.due_notifications(point)
            self.assertEqual([(x["id"], name) for x, name in notifications], [(item["id"], phase)])
            self.store.mark_sent(item["id"], phase)
            self.assertEqual(self.store.due_notifications(point), [])
        notifications = self.store.due_notifications(due)
        self.assertEqual([(x["id"], phase) for x, phase in notifications], [(item["id"], "due")])
        self.store.mark_sent(item["id"], "due")
        self.assertEqual(self.store.due_notifications(due), [])
        saved = self.store.list_for_user("1001", "1001")[0]
        self.assertFalse(saved["active"])
        self.assertIn("due", saved["sent"])

    def test_missed_reminder_milestones_are_skipped_without_bursting(self):
        item = self.store.add("1001", "1001", self.future_text(2), "Deal flash sale", 15, now=self.now)
        due = datetime.fromisoformat(item["due_at"])
        self.assertEqual(self.store.due_notifications(self.now), [])
        self.assertEqual(self.store.due_notifications(due - timedelta(minutes=1)), [])
        self.assertEqual([(x["id"], phase) for x, phase in self.store.due_notifications(due)],
                         [(item["id"], "due")])

    def test_update_changes_due_title_and_reminder(self):
        item = self.store.add("1001", "1001", self.future_text(60), "Deal cũ", 15, now=self.now)
        updated = self.store.update("1001", "1001", item["id"], self.future_text(120), "Deal mới", 5, now=self.now)
        self.assertEqual(updated["title"], "Deal mới")
        self.assertEqual(updated["reminder_minutes"], 5)
        self.assertEqual(updated["sent"], [])
        with self.assertRaises(ValueError):
            self.store.update("2002", "2002", item["id"], self.future_text(180), "Không được sửa", 5, now=self.now)

    def test_pause_resume_delete_and_prevent_cross_user_changes(self):
        item = self.store.add("1001", "1001", self.future_text(), "Deal", 0, now=self.now)
        with self.assertRaises(ValueError):
            self.store.delete("2002", "2002", item["id"])
        self.store.set_active("1001", "1001", item["id"], False)
        self.assertEqual(self.store.due_notifications(self.now + timedelta(days=2)), [])
        self.store.set_active("1001", "1001", item["id"], True)
        self.store.delete("1001", "1001", item["id"])
        self.assertEqual(self.store.list_for_user("1001", "1001"), [])

    def test_pending_taolich_survives_bot_restart_and_creates_schedule(self):
        state_path = self.path.parent / "telegram_admin_bot_state.json"
        user_store = AdminUserStore(self.path.parent / "telegram_admin_users.json")
        user_store.record_user({"id": 1001, "first_name": "Test"}, {"id": 1001})
        user_store.set_owner_once("1001")

        def make_bot():
            bot = TelegramAdminBot(
                token="test-token", store=user_store, state_path=state_path,
                history_provider=lambda _window: [],
                status_provider=lambda: {},
                channels_provider=lambda: [],
                test_provider=lambda: [],
            )
            sent = []
            bot._send = lambda chat_id, message, keyboard=None, force_reply=False: sent.append((chat_id, message, force_reply))
            return bot, sent

        first_bot, first_sent = make_bot()
        first_bot._handle_command({
            "chat": {"id": 1001}, "from": {"id": 1001}, "text": "/taolich"
        })
        self.assertTrue(first_bot.pending_schedule_path.exists())
        self.assertIn("15 phút, 10 phút, 5 phút", first_sent[-1][1])
        self.assertTrue(first_sent[-1][2], "Group prompt must use ForceReply so Telegram privacy mode forwards the user's reply.")

        restarted_bot, restarted_sent = make_bot()
        due = (self.now + timedelta(hours=2)).strftime("%d/%m %H:%M")
        restarted_bot._handle_command({
            "chat": {"id": 1001}, "from": {"id": 1001},
            "text": f"{due} Săn deal sau khi khởi động lại",
        })
        schedules = restarted_bot.schedule_store.list_for_user("1001", "1001")
        self.assertEqual(len(schedules), 1)
        self.assertIn("ĐÃ TẠO LỊCH SĂN DEAL", restarted_sent[-1][1])


if __name__ == "__main__":
    unittest.main()
