import unittest
from datetime import datetime, timezone
import tracker
from unittest.mock import patch, Mock

import agent

from alert_format import grouped_batches, units, public_digest, daily_selection, available


class AlertFormatTests(unittest.TestCase):
    def job(self, company, title, category='Internship', **extra):
        return dict(company=company, title=title, category=category,
                    url='https://example.com/jobs/1', **extra)

    def test_categories_separate_fields_grouped_by_company_and_ids_preserved(self):
        items = [('1', self.job('Zebra', 'Software Intern')),
                 ('2', self.job('Alpha', 'Software Intern A', score=12)),
                 ('3', self.job('Alpha', 'Software Intern B', score=10)),
                 ('4', self.job('Alpha', 'Graduate Engineer', 'New grad / entry-level'))]
        batches = grouped_batches(items)
        self.assertEqual(len(batches), 2)
        self.assertEqual(batches[0][0], ['2', '3', '1'])
        self.assertEqual(batches[0][1].count('Alpha'), 1)
        self.assertIn('#Intern', batches[0][1])
        self.assertNotIn('Graduate Engineer', batches[0][1])
        self.assertIn('#Grad', batches[1][1])

    def test_split_repeats_category_company_and_preserves_entries(self):
        items = [(str(i), self.job('Example', 'Software Intern ' + str(i) + '😀' * 40)) for i in range(10)]
        batches = grouped_batches(items, limit=400)
        self.assertGreater(len(batches), 1)
        self.assertCountEqual([uid for ids, _ in batches for uid in ids], [str(i) for i in range(10)])
        for _, message in batches:
            self.assertLessEqual(units(message), 400)
            self.assertTrue(message.startswith('<b>Software engineering</b>\n🆕 New openings · Singapore\nInternships · #Intern #SoftwareEngineering\n\n<b>Example</b>\n• '))
            self.assertIn('https://example.com/jobs/1', message)

    def test_attribution_uncertainty_and_reopened_are_kept(self):
        rows = [('1', self.job('A', 'Data Intern', provider='Adzuna', event='Reopened')),
                ('2', self.job('A', 'Software Intern', provider='Web discovery'))]
        message = grouped_batches(rows)[0][1]
        self.assertIn('Reopened', message)
        self.assertIn('https://www.adzuna.co.uk/', message)
        self.assertTrue(any('confirm availability' in text for _, text in grouped_batches(rows)))

    def test_links_escape_html_and_hide_repeated_location(self):
        job = self.job("R&D <SG>", "AI <b> & ML", location="Singapore, Singapore")
        job["url"] = 'https://example.org/?a=1&b="hello"'
        message = grouped_batches([("x", job)])[0][1]
        self.assertIn("<b>R&amp;D &lt;SG&gt;</b>", message)
        self.assertIn('href="https://example.org/?a=1&amp;b=&quot;hello&quot;"', message)
        self.assertIn("AI &lt;b&gt; &amp; ML</a>", message)
        self.assertNotIn("Singapore, Singapore", message)
        job["url"] = "javascript:alert(1)"
        self.assertNotIn("javascript:", grouped_batches([("x", job)])[0][1])

    def test_short_roles_are_capped_and_delivery_is_html_only_for_alerts(self):
        rows = [(i, self.job("A", "AI Intern")) for i in range(13)]
        batches = grouped_batches(rows)
        self.assertEqual([len(events) for events, _ in batches], [12, 1])
        with patch.dict("os.environ", {"TELEGRAM_CHAT_ID": "1", "TELEGRAM_BOT_TOKEN": "test"}), \
                patch.object(agent.Telegram, "call") as send, patch.object(agent.time, "sleep"):
            bot = agent.Telegram()
            bot.send(batches[0][1], formatted=True)
            self.assertEqual(send.call_args.args[1]["parse_mode"], "HTML")
            bot.send("<private>")
            self.assertNotIn("parse_mode", send.call_args.args[1])


    def test_digest_repeats_open_grads_only_and_highlights_deadlines(self):
        now = datetime(2026, 12, 27, 7, tzinfo=timezone.utc)
        job = self.job("Top & Co", "Software Engineer", category="Graduate", status="Open",
                       notified=True, score=30, last_seen=now.isoformat(), valid_through="2026-12-28")
        jobs = [dict(job, title="Hidden", company="Hidden", url="https://example.org/hidden", **change)
                for change in (dict(category="Internship"), dict(status="Closed"),
                               dict(last_seen="2026-12-20T00:00:00Z"), dict(valid_through="2026-12-26"))]
        jobs.append(job)
        for _ in range(2):
            text = public_digest(jobs, now)
            self.assertIn("Top &amp; Co", text)
            self.assertIn("Closes 28 Dec", text)
            self.assertNotIn("Hidden", text)
        self.assertTrue(job["notified"])

    def test_rank_survives_grouping_and_digest_diversifies(self):
        now = datetime.now(timezone.utc)
        jobs = [dict(self.job(company, title, "Graduate"), status="Open", last_seen=now.isoformat(),
                     uid=str(i), url=f"https://example.org/job/{i}") for i, (company, title) in enumerate(
                         [("A", "SWE"), ("B", "SWE"), ("C", "SWE"), ("Z", "Graduate SWE"),
                          ("D", "Data Analyst"), ("E", "Economist"), ("Z", "AI Graduate"),
                          ("F", "AI Engineer"), ("G", "Quantitative Analyst"), ("H", "Finance Analyst")])]
        ranked = tracker.ranked_jobs(jobs, {"priority_companies": ["Z", "A", "B", "C", "D", "E", "F", "G", "H"], "priority_keywords": ["SWE", "Data Analyst", "Economist", "AI Engineer", "Quantitative Analyst", "Finance Analyst"]})
        batch = grouped_batches([(j["uid"], j) for j in ranked])[0]
        self.assertEqual(batch[0][0], "3")
        digest = public_digest(ranked, now)
        self.assertEqual(digest.count("<a href="), 6)
        self.assertEqual(digest.count("<b>Z</b>"), 1)
        self.assertIn("ECONOMICS", digest)
        self.assertIn("FINANCE &amp; BANKING", digest)
        self.assertLess(units(digest), 4096)


    def test_expiry_checks_instant_and_singapore_day(self):
        now = datetime(2026, 12, 28, 10, tzinfo=timezone.utc)
        for expiry, expected in (("2026-12-28", True), ("2026-12-27", False),
                                 ("2026-12-28T09:00:00Z", False), ("bad", False)):
            self.assertEqual(available({"status": "Open", "valid_through": expiry}, now), expected)

    def test_daily_rotation_stays_near_best_score_and_limits_employer_family(self):
        jobs = [self.job(company, "Graduate AI Engineer", "Graduate", uid=str(i), status="Open",
                         last_seen="2026-12-01T00:00:00Z", score=score)
                for i, (company, score) in enumerate((("TikTok", 50), ("ByteDance", 50),
                                                       ("Alpha", 48), ("Weak match", 20)))]
        for i, row in enumerate(jobs):
            row["url"] += str(i)
        winners = set()
        for day in range(1, 12):
            now = datetime(2026, 12, day, tzinfo=timezone.utc)
            current = [dict(j, last_seen=now.isoformat()) for j in jobs]
            result = daily_selection(current, now)
            winners.add(result[0]["uid"])
            self.assertNotIn("Weak match", [j["company"] for j in result])
            self.assertLessEqual(sum(j["company"] in ("TikTok", "ByteDance") for j in result), 1)
            self.assertEqual(result, daily_selection(current, now))
        self.assertGreater(len(winners), 1)


    def test_expired_roles_are_not_delivered_from_existing_queue(self):
        bot, telegram = Mock(), Mock()
        bot.store.setting.side_effect = lambda name, default="": default
        bot.store.jobs.return_value = {
            "expired": dict(self.job("A", "SWE"), uid="expired", status="Open",
                            first_seen="2026-01-01T00:00:00Z", valid_through="2020-01-01"),
            "open": dict(self.job("B", "SWE"), uid="open", status="Open",
                         first_seen="2026-01-01T00:00:00Z")
        }
        agent.notify_openings(bot, telegram)
        telegram.send.assert_called_once()
        message = telegram.send.call_args.args[0]
        self.assertIn("<b>B</b>", message)
        self.assertNotIn("<b>A</b>", message)
        receipts = bot.store.set_setting.call_args.args[1]
        self.assertIn("open", receipts)
        self.assertNotIn("expired", receipts)


if __name__ == '__main__':
    unittest.main()
