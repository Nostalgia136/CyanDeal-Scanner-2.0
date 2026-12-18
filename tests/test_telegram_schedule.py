import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path

from telegram_schedule import DealScheduleStore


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

    def test_add_persists_local_timezone_and_user_scope(self):
        item = self.store.add("1001", "1001", self.future_text(), "Deal giảm 50%", 15, now=self.now)
        self.assertTrue(datetime.fromisoformat(item["due_at"]).tzinfo)
        self.assertEqual(len(self.store.list_for_user("1001")), 1)
        self.assertEqual(self.store.list_for_user("2002"), [])
        reloaded = DealScheduleStore(self.path)
        self.assertEqual(reloaded.list_for_user("1001")[0]["id"], item["id"])

    def test_rejects_invalid_or_past_schedule(self):
        with self.assertRaises(ValueError):
            self.store.add("1001", "1001", "not-a-date", "Deal", now=self.now)
        past = (self.now - timedelta(minutes=1)).strftime("%Y-%m-%d %H:%M")
        with self.assertRaises(ValueError):
            self.store.add("1001", "1001", past, "Deal", now=self.now)

    def test_before_and_due_notifications_are_sent_once(self):
        item = self.store.add("1001", "1001", self.future_text(60), "Deal flash sale", 15, now=self.now)
        due = datetime.fromisoformat(item["due_at"])
        before = due - timedelta(minutes=15)
        notifications = self.store.due_notifications(before)
        self.assertEqual([(x["id"], phase) for x, phase in notifications], [(item["id"], "before")])
        self.store.mark_sent(item["id"], "before")
        self.assertEqual(self.store.due_notifications(before), [])
        notifications = self.store.due_notifications(due)
        self.assertEqual([(x["id"], phase) for x, phase in notifications], [(item["id"], "due")])
        self.store.mark_sent(item["id"], "due")
        self.assertEqual(self.store.due_notifications(due), [])
        saved = self.store.list_for_user("1001")[0]
        self.assertFalse(saved["active"])
        self.assertIn("due", saved["sent"])

    def test_update_changes_due_title_and_reminder(self):
        item = self.store.add("1001", "1001", self.future_text(60), "Deal cũ", 15, now=self.now)
        updated = self.store.update("1001", item["id"], self.future_text(120), "Deal mới", 5, now=self.now)
        self.assertEqual(updated["title"], "Deal mới")
        self.assertEqual(updated["reminder_minutes"], 5)
        self.assertEqual(updated["sent"], [])
        with self.assertRaises(ValueError):
            self.store.update("2002", item["id"], self.future_text(180), "Không được sửa", 5, now=self.now)

    def test_pause_resume_delete_and_prevent_cross_user_changes(self):
        item = self.store.add("1001", "1001", self.future_text(), "Deal", 0, now=self.now)
        with self.assertRaises(ValueError):
            self.store.delete("2002", item["id"])
        self.store.set_active("1001", item["id"], False)
        self.assertEqual(self.store.due_notifications(self.now + timedelta(days=2)), [])
        self.store.set_active("1001", item["id"], True)
        self.store.delete("1001", item["id"])
        self.assertEqual(self.store.list_for_user("1001"), [])


if __name__ == "__main__":
    unittest.main()
