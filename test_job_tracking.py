"""Persistence and delivery tests for field messages and private job tracking."""
import json
from datetime import datetime, timezone
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import agent
import tracker
from alert_format import field, reference, daily_messages, grouped_batches, units


def job(uid, title="Data Analyst", company="Example", **extra):
    return dict(uid=uid, title=title, company=company, url=f"https://example.org/{uid}",
                status="Open", category="New grad / entry-level",
                first_seen="2026-12-01T00:00:00Z", score=40, **extra)


class FieldMessageTests(unittest.TestCase):
    def test_fields_remain_separate_and_ids_survive_multiple_pages(self):
        rows = [job(str(i), "Data Analyst" if i < 20 else "Economist") for i in range(25)]
        batches = grouped_batches([(j["uid"], j) for j in rows])
        self.assertCountEqual([uid for ids, _ in batches for uid in ids], [j["uid"] for j in rows])
        for ids, text in batches:
            self.assertLessEqual(units(text), 3500)
            self.assertLessEqual(len(ids), 12)
            self.assertFalse("Data Analyst" in text and "Economist" in text)
            self.assertNotIn("/save", text)
            self.assertNotIn("<code>", text)

    def test_daily_selection_expands_beyond_six_but_keeps_employer_variety(self):
        now = datetime.now(timezone.utc)
        rows = [job(str(i), title, f"Company {i}", last_seen=now.isoformat())
                for i, title in enumerate(["Data Analyst"] * 7 + ["Economist"] * 7 + ["Software Engineer"] * 7)]
        messages = daily_messages(rows, now)
        self.assertEqual(sum(text.count('<a href=') - 1 for text in messages), 9)
        self.assertEqual(len(messages), 3)
        self.assertTrue(any("#DataAnalyst" in text for text in messages))
        self.assertTrue(any("#Economics" in text for text in messages))
        self.assertTrue(all(units(text) <= 3500 for text in messages))

    def test_classifier_distinguishes_requested_data_fields(self):
        for title, expected in (("Data Analyst", "Data analysis"), ("Economist (Data Analytics)", "Economics"),
                                ("Data Scientist", "Data science"), ("Data Engineer", "Data engineering"),
                                ("Data Analyst, AI Team", "Data analysis"), ("Data Scientist, ML", "Data science"),
                                ("Data Center Technician", "Technology"), ("Software Engineer", "Software engineering")):
            self.assertEqual(field({"title": title}), expected)


class TrackingTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.home = Path(self.temp.name) / "private"
        self.store = agent.Store(self.home)
        self.jobs = {"old": job("old"), "new": job("new"), "closed": dict(job("closed"), status="Closed")}
        self.bot = agent.Agent(self.store)

    def tearDown(self):
        self.store.db.close()
        self.temp.cleanup()

    def test_short_ref_and_legacy_id_point_to_one_record_and_survive_restart(self):
        ref = reference(self.jobs["old"])
        with patch.object(self.store, "jobs", return_value=self.jobs):
            self.bot.handle(f"/save {ref} follow up Friday")
            self.bot.handle("/applied old")
            self.bot.handle(f"/save {ref}")
            record = self.store.applications()[0]
            self.assertEqual(record["uid"], "old")
            self.assertEqual(record["status"], "applied")
            self.assertEqual(record["notes"], "follow up Friday")
            self.assertEqual(len(self.store.applications()), 1)
        self.store.db.close()
        self.store = agent.Store(self.home)
        with patch.object(self.store, "jobs", return_value=self.jobs):
            self.assertEqual(self.store.job(ref)["uid"], "old")
            self.assertEqual(self.store.applications()[0]["status"], "applied")

    def test_history_keeps_closed_jobs_saved_list_is_private(self):
        with patch.object(self.store, "jobs", return_value=self.jobs):
            self.bot.handle("/save old")
            self.assertIn("Closed", self.bot.handle("/history"))
            saved = self.bot.handle("/saved")
            self.assertIn(reference(self.jobs["old"]), saved)
            self.assertNotIn(reference(self.jobs["new"]), saved)
            self.assertIn("SHORTLISTED", self.bot.handle("/applications"))
            with self.assertRaises(ValueError):
                self.bot.handle("/save J0000000000")
            self.assertEqual(len(self.store.applications()), 1)

    def test_daily_retries_resume_and_do_not_change_opening_receipts(self):
        telegram = Mock(chat="@jobs")
        self.store.set_setting("opening_events_v1", '["already-delivered"]')
        with patch.object(self.store, "jobs", return_value={}), \
                patch.object(agent, "daily_batches", return_value=[([], "Data"), ([], "Economics"), ([], "Finance")]):
            telegram.send.side_effect = [None, RuntimeError("offline")]
            with self.assertRaises(RuntimeError):
                agent.notify_daily(self.bot, telegram)
            self.assertEqual(json.loads(self.store.setting("daily_delivery_v1"))["sent"], 1)
            telegram.send.reset_mock()
            telegram.send.side_effect = None
            agent.notify_daily(self.bot, telegram)
            self.assertEqual([c.args[0] for c in telegram.send.call_args_list], ["Economics", "Finance"])
            self.assertEqual(self.store.setting("opening_events_v1"), '["already-delivered"]')
            self.assertEqual(self.store.setting("daily_delivery_v1"), "{}")

    def test_daily_resume_checks_destination(self):
        state = {"messages": ["Data"], "sent": 0, "destination": "@old"}
        self.store.set_setting("daily_delivery_v1", json.dumps(state))
        with self.assertRaises(ValueError):
            agent.notify_daily(self.bot, Mock(chat="@new"))


    def test_queued_daily_field_skips_expired_role_before_retry(self):
        now = datetime.now(timezone.utc)
        row = job("expired", last_seen=now.isoformat(), valid_through="2020-01-01")
        original = "<code>" + reference(row) + "</code>"
        self.store.set_setting("daily_delivery_v1", json.dumps(
            {"messages": [original], "sent": 0, "destination": "@jobs"}))
        telegram = Mock(chat="@jobs")
        with patch.object(self.store, "jobs", return_value={"expired": row}):
            agent.notify_daily(self.bot, telegram)
        telegram.send.assert_not_called()
        self.assertEqual(self.store.setting("daily_delivery_v1"), "{}")
