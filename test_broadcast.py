"""Public reminders must be fresh, bounded, repeat-safe and subscriber-independent."""
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import agent
from broadcast import event, record, due_reminders, daily_due
from alert_format import grouped_batches, SGT

NOW = datetime(2026, 12, 29, 2, tzinfo=timezone.utc)


def job(uid="role", **extra):
    return dict(uid=uid, title="Graduate Software Engineer", company="Google", score=45,
                category="New grad / entry-level", status="Open", first_seen="2026-12-20T00:00:00Z",
                last_seen=NOW.isoformat(), url=f"https://example.org/{uid}", **extra)


class SelectionTests(unittest.TestCase):
    def test_three_seven_days_and_no_repeated_stage(self):
        row = job()
        history = {}
        record(history, row, (NOW - timedelta(days=3)).timestamp())
        due = due_reminders([row], history, NOW)
        self.assertEqual(due[0][1], "day3")
        record(history, row, NOW.timestamp(), "day3")
        self.assertEqual(due_reminders([row], history, NOW), [])
        later = NOW + timedelta(days=4)
        row["last_seen"] = later.isoformat()
        due = due_reminders([row], history, later)
        self.assertEqual(due[0][1], "day7")
        record(history, row, later.timestamp(), "day7")
        self.assertEqual(due_reminders([row], history, later + timedelta(hours=1)), [])

    def test_exact_deadline_window_and_date_only_end_of_day(self):
        row = job(valid_through=(NOW + timedelta(hours=47)).isoformat())
        history = {}
        record(history, row, (NOW - timedelta(days=1)).timestamp())
        self.assertTrue(due_reminders([row], history, NOW)[0][1].startswith("deadline:"))
        row["valid_through"] = (NOW + timedelta(hours=49)).isoformat()
        self.assertEqual(due_reminders([row], history, NOW), [])
        row["valid_through"] = "2026-12-30"
        self.assertTrue(due_reminders([row], history, NOW)[0][1].startswith("deadline:"))
        row["valid_through"] = "2026-12-28"
        self.assertEqual(due_reminders([row], history, NOW), [])

    def test_stale_unshared_and_recently_promoted_jobs_are_not_reminded(self):
        row = job(valid_through=(NOW + timedelta(hours=12)).isoformat())
        self.assertEqual(due_reminders([row], {}, NOW), [])
        history = {}
        record(history, row, NOW.timestamp())
        self.assertEqual(due_reminders([row], history, NOW), [])
        history[event(row)]["last_promoted"] = (NOW - timedelta(days=2)).timestamp()
        row["last_seen"] = (NOW - timedelta(days=4)).isoformat()
        self.assertEqual(due_reminders([row], history, NOW), [])

    def test_morning_schedule_uses_singapore_day(self):
        before = datetime(2026, 12, 29, 8, 59, tzinfo=SGT).timestamp()
        morning = before + 60
        previous = datetime(2026, 12, 28, 23, tzinfo=SGT).timestamp()
        self.assertFalse(daily_due(before, previous))
        self.assertTrue(daily_due(morning, previous))
        self.assertFalse(daily_due(morning + 60, morning))
        self.assertTrue(daily_due(before, previous, pending=True))

    def test_channel_messages_have_archive_and_no_private_controls(self):
        text = grouped_batches([("x", job())], kind="reminder", now=NOW)[0][1]
        self.assertIn("Worth another look", text)
        self.assertIn("Browse current", text)
        self.assertNotIn("/save", text)
        self.assertNotIn("<code>", text)


class DeliveryTests(unittest.TestCase):
    def test_no_owner_status_reads_and_successful_reminder_is_not_resent(self):
        with tempfile.TemporaryDirectory() as temp:
            store = agent.Store(Path(temp))
            bot = agent.Agent(store)
            telegram = Mock(chat="@public")
            row = job()
            history = {}
            record(history, row, (NOW - timedelta(days=3)).timestamp())
            store.set_setting("broadcast_history_v1", json.dumps(history))
            try:
                with patch.object(store, "jobs", return_value={"role": row}), \
                     patch.object(store, "applications", side_effect=AssertionError("private records read")):
                    agent.notify_reminders(bot, telegram, NOW.timestamp())
                    agent.notify_reminders(bot, telegram, NOW.timestamp() + 60)
                    telegram.send.assert_called_once()
                    state = json.loads(store.setting("broadcast_history_v1"))
                    self.assertIn("day3", state[event(row)]["reminders"])
            finally:
                store.db.close()

    def test_failed_send_retains_due_stage_for_retry(self):
        with tempfile.TemporaryDirectory() as temp:
            store = agent.Store(Path(temp))
            bot = agent.Agent(store)
            telegram = Mock(chat="@public")
            row = job()
            history = {}
            record(history, row, (NOW - timedelta(days=3)).timestamp())
            store.set_setting("broadcast_history_v1", json.dumps(history))
            try:
                with patch.object(store, "jobs", return_value={"role": row}):
                    telegram.send.side_effect = RuntimeError("offline")
                    with self.assertRaises(RuntimeError):
                        agent.notify_reminders(bot, telegram, NOW.timestamp())
                    self.assertEqual(store.setting("reminder_day", ""), "")
                    telegram.send.side_effect = None
                    agent.notify_reminders(bot, telegram, NOW.timestamp())
                    self.assertEqual(store.setting("reminder_day"), "2026-12-29")
            finally:
                store.db.close()
