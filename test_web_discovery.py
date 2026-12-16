"""Web discovery regressions; no network calls or Telegram messages."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import socket
import tempfile
import unittest
from unittest.mock import Mock, patch

import requests
import agent
import tracker
import web_discovery as web

NOW = datetime(2026, 12, 1, tzinfo=timezone.utc)
STAMP = NOW.isoformat()
URL = "https://careers.example.com/jobs/123"


def posting(**changes):
    value = {"@type": "JobPosting", "title": "Software Engineer Intern",
             "description": "Build software with our engineers.", "hiringOrganization": {"name": "Startup"},
             "jobLocation": {"address": {"addressCountry": "SG"}}, "datePosted": "2026-11-30",
             "validThrough": "2027-01-01", "employmentType": "INTERN"}
    value.update(changes)
    return value


def html(value=None):
    return '<html><script type="application/ld+json">' + json.dumps(value or posting()) + '</script></html>'


class ParsingTests(unittest.TestCase):
    def test_graph_extracts_real_facts_and_stable_tracking_free_identity(self):
        rows, reason = web.parse_postings(html({"@graph": [posting()]}), URL + "?utm_source=search#apply", NOW)
        self.assertEqual(reason, "checked")
        self.assertTrue(tracker.eligible(rows[0]))
        self.assertEqual(rows[0]["company"], "Startup")
        self.assertEqual(rows[0]["location"], "Singapore")
        self.assertEqual(rows[0]["url"], URL)
        self.assertEqual(rows[0]["uid"], web.parse_postings(html(), URL, NOW)[0][0]["uid"])
        self.assertIn("not guaranteed", rows[0]["verification"])

    def test_expired_closed_and_invalid_dates(self):
        for raw in (html(posting(validThrough="2026-11-01")), html() + "This job has been filled"):
            self.assertEqual(web.parse_postings(raw, URL, NOW), ([], "closed"))
        self.assertIn("Unparseable", web.parse_postings(html(posting(validThrough="tomorrow")), URL, NOW)[1])
        self.assertIn("Future", web.parse_postings(html(posting(datePosted="2027-01-01")), URL, NOW)[1])

    def test_snippets_category_pages_and_missing_details_are_not_jobs(self):
        for raw in ("<h1>Software intern Singapore</h1>", html([posting(), posting()]),
                    html(posting(hiringOrganization={})), '<script type="application/ld+json">broken</script>'):
            self.assertEqual(web.parse_postings(raw, URL, NOW)[0], [])

    def test_non_singapore_and_senior_roles_are_rejected(self):
        for item in (posting(jobLocation={"address": {"addressCountry": "US"}}),
                     posting(title="Senior Software Engineer")):
            row = web.parse_postings(html(item), URL, NOW)[0][0]
            self.assertFalse(tracker.eligible(row))

    def test_remote_location_requires_explicit_singapore_eligibility(self):
        item = posting(jobLocation=[], jobLocationType="TELECOMMUTE",
                       applicantLocationRequirements={"name": "Singapore"})
        self.assertTrue(tracker.eligible(web.parse_postings(html(item), URL, NOW)[0][0]))


class SearchTests(unittest.TestCase):
    def test_bing_rss_and_duckduckgo_redirect_links(self):
        rss = '<rss><channel><item><title>Software intern Singapore</title><link>' + URL + '</link></item></channel></rss>'
        with patch.object(web, "fetch", return_value=(URL, rss)):
            self.assertEqual(web.search(Mock(), "query", "bing")[0]["url"], URL)
        raw = '<a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fcareers.example.com%2Fjobs%2F123">Software Intern Singapore</a>'
        with patch.object(web, "fetch", return_value=(URL, raw)):
            self.assertEqual(web.search(Mock(), "query", "duckduckgo")[0]["url"], URL)

    def test_challenges_and_irrelevant_results_are_failures(self):
        with patch.object(web, "fetch", return_value=(URL, '<form id="challenge-form">captcha</form>')):
            with self.assertRaises(ValueError):
                web.search(Mock(), "query", "duckduckgo")
        with patch.object(web, "search", return_value=[{"url": URL, "title": "Singapore tourism"}]):
            with self.assertRaisesRegex(ValueError, "unavailable or irrelevant"):
                web.search_query(Mock(), "query", "auto")
        self.assertFalse(web.relevant({"title": "Singapore Airlines International Flight Tickets"}))

    def test_auto_fallback_and_no_implicit_paid_api(self):
        result = [{"url": URL, "title": "Software intern Singapore"}]
        with patch.object(web, "search", side_effect=[ValueError("challenge"), result]) as search:
            self.assertEqual(web.search_query(Mock(), "query", "auto"), (result, "bing"))
            self.assertEqual([call.args[2] for call in search.call_args_list], ["duckduckgo", "bing"])

    def test_brave_is_explicit_and_uses_header_authentication(self):
        with patch.dict("os.environ", {"BRAVE_SEARCH_API_KEY": ""}):
            with self.assertRaisesRegex(ValueError, "missing"):
                web.search(Mock(), "query", "brave")
        with patch.dict("os.environ", {"BRAVE_SEARCH_API_KEY": "private-key"}), \
             patch.object(web, "fetch", return_value=(URL, json.dumps({"web": {"results": [
                 {"url": URL, "title": "Software Intern"}]}}))) as fetch:
            self.assertEqual(len(web.search(Mock(), "query", "brave")), 1)
            self.assertNotIn("private-key", fetch.call_args.args[1])
            self.assertEqual(fetch.call_args.args[2]["X-Subscription-Token"], "private-key")


class FetchTests(unittest.TestCase):
    def test_private_and_mixed_dns_targets_rejected(self):
        for addresses in (["127.0.0.1"], ["10.0.0.1"], ["::1"], ["8.8.8.8", "192.168.1.1"]):
            with patch.object(socket, "getaddrinfo", return_value=[(2, 1, 6, "", (ip, 0)) for ip in addresses]):
                with self.assertRaisesRegex(ValueError, "Non-public"):
                    web.public_url("https://example.com/job")
        for url in ("file:///private", "https://user:pass@example.com", "http://example.com:8000/job"):
            with self.assertRaises(ValueError):
                web.canonical_url(url)

    def test_redirect_revalidated_and_sensitive_headers_not_forwarded(self):
        redirect = Mock(status_code=302, headers={"Location": "https://other.example.com/job"})
        final = Mock(status_code=200, encoding="utf-8")
        final.iter_content.return_value = [b"hello"]
        session = Mock()
        session.get.side_effect = [Mock(__enter__=Mock(return_value=r), __exit__=Mock(return_value=False))
                                   for r in (redirect, final)]
        with patch.object(web, "public_url", side_effect=lambda url: url) as validate:
            self.assertEqual(web.fetch(session, URL, {"X-Subscription-Token": "secret"})[1], "hello")
            self.assertEqual(validate.call_count, 2)
            self.assertEqual(session.get.call_args.kwargs["headers"], {})

    def test_download_size_is_bounded(self):
        response = Mock(status_code=200, encoding="utf-8")
        response.iter_content.return_value = [b"x" * (web.MAX_BYTES + 1)]
        session = Mock()
        session.get.return_value.__enter__ = Mock(return_value=response)
        session.get.return_value.__exit__ = Mock(return_value=False)
        with patch.object(web, "public_url", side_effect=lambda url: url):
            with self.assertRaisesRegex(ValueError, "limit"):
                web.fetch(session, URL)


class DiscoveryTests(unittest.TestCase):
    def test_queries_beyond_cap_rotate_into_next_run(self):
        queries = [f"Singapore intern {i}" for i in range(30)]
        self.config["web_discovery"]["queries"] = queries
        with patch.object(web, "search_query", return_value=([], "bing")) as search:
            web.discover(Mock(), self.config, self.db, STAMP, tracker.eligible)
            self.assertEqual([c.args[1] for c in search.call_args_list], queries[:24])
            search.reset_mock()
            web.discover(Mock(), self.config, self.db, (NOW + timedelta(days=1)).isoformat(), tracker.eligible)
            self.assertEqual([c.args[1] for c in search.call_args_list][:6], queries[24:])

    def setUp(self):
        self.config = {"web_discovery": {"enabled": True, "queries": ["Singapore software intern"], "max_pages": 2}}
        self.db = {"jobs": {}}
        self.result = {"url": URL, "title": "Software Engineer Intern Singapore"}
        self.sleep = patch.object(web.time, "sleep")
        self.sleep.start()

    def tearDown(self):
        self.sleep.stop()

    def test_daily_schedule_and_pending_pages(self):
        results = [{**self.result, "url": URL + str(i)} for i in range(3)]
        with patch.object(web, "search_query", return_value=(results, "bing")) as search, \
             patch.object(web, "fetch", side_effect=lambda session, url: (url, html())):
            rows = web.discover(Mock(), self.config, self.db, STAMP, tracker.eligible)
            self.assertEqual(len(rows), 2)
            self.assertEqual(len(self.db["web_discovery"]["pending"]), 1)
            self.assertEqual(web.discover(Mock(), self.config, self.db, STAMP, tracker.eligible), [])
            self.assertEqual(search.call_count, 1)
            search.return_value = ([], "bing")
            rows = web.discover(Mock(), self.config, self.db, (NOW + timedelta(days=1)).isoformat(), tracker.eligible)
            self.assertEqual(len(rows), 1)

    def test_failed_queries_are_visible_and_do_not_close_existing_roles(self):
        old = web.parse_postings(html(), URL, NOW)[0][0]
        old.update(status="Open", first_seen=STAMP, last_seen=STAMP)
        self.db["jobs"][old["uid"]] = old
        with patch.object(web, "search_query", side_effect=ValueError("secret token in error")), \
             patch.object(web, "fetch", side_effect=requests.ConnectionError("offline")):
            self.assertEqual(web.discover(Mock(), self.config, self.db, STAMP, tracker.eligible), [])
        self.assertEqual(old["status"], "Open")
        self.assertEqual(self.db["web_discovery"]["status"], "degraded")
        self.assertNotIn("secret token", json.dumps(self.db))
        self.assertEqual(len(self.db["web_discovery"]["uncertain"]), 1)

    def test_explicit_closure_and_reopening(self):
        old = web.parse_postings(html(), URL, NOW)[0][0]
        old.update(status="Open", first_seen=STAMP, last_seen=STAMP)
        self.db["jobs"][old["uid"]] = old
        with patch.object(web, "search_query", return_value=([], "bing")), \
             patch.object(web, "fetch", return_value=(URL, html(posting(validThrough="2026-11-01")))):
            web.discover(Mock(), self.config, self.db, STAMP, tracker.eligible)
        self.assertEqual(old["status"], "Closed")
        with patch.object(web, "search_query", return_value=([self.result], "bing")), \
             patch.object(web, "fetch", return_value=(URL, html())):
            tomorrow = (NOW + timedelta(days=1)).isoformat()
            rows = web.discover(Mock(), self.config, self.db, tomorrow, tracker.eligible)
            tracker.reconcile(self.db, rows, set(), tomorrow, {})
        self.assertEqual(old["event"], "Reopened")
        self.assertEqual(old["reopened_at"], tomorrow)

    def test_uncertain_pages_are_kept_separate_from_alerts(self):
        with patch.object(web, "search_query", return_value=([self.result], "bing")), \
             patch.object(web, "fetch", return_value=(URL, "<h1>Software intern Singapore</h1>")):
            self.assertEqual(web.discover(Mock(), self.config, self.db, STAMP, tracker.eligible), [])
        self.assertIn("manual review", self.db["web_discovery"]["uncertain"][0]["reason"])

    def test_http_410_closes_known_role_but_403_preserves_it(self):
        for code in (410, 403):
            old = web.parse_postings(html(), URL, NOW)[0][0]
            old.update(status="Open", first_seen=STAMP, last_seen=STAMP)
            db = {"jobs": {old["uid"]: old}}
            error = requests.HTTPError(response=Mock(status_code=code))
            with patch.object(web, "search_query", return_value=([], "bing")), \
                 patch.object(web, "fetch", side_effect=error):
                web.discover(Mock(), self.config, db, STAMP, tracker.eligible)
            self.assertEqual(old["status"], "Closed" if code == 410 else "Open")

    def test_duplicates_prefer_employer_feed_and_keep_separate_requisitions(self):
        row = web.parse_postings(html(), URL, NOW)[0][0]
        direct = {**row, "provider": "Lever", "uid": "lever:startup:123", "source": "lever:startup"}
        self.assertEqual(tracker.dedupe_run([row, direct]), [direct])
        other = {**row, "uid": "web:another", "url": URL + "4"}
        self.assertEqual(len(tracker.dedupe_run([row, other])), 2)

    def test_web_absence_is_not_a_complete_feed_and_eventually_becomes_unverified(self):
        old = web.parse_postings(html(), URL, NOW)[0][0]
        old.update(status="Open", first_seen=STAMP, last_seen=STAMP)
        self.db["jobs"][old["uid"]] = old
        tracker.reconcile(self.db, [], set(), (NOW + timedelta(days=1)).isoformat(), {})
        self.assertEqual(old["status"], "Open")
        tracker.reconcile(self.db, [], set(), (NOW + timedelta(days=15)).isoformat(), {})
        self.assertEqual(old["status"], "Unverified")

    def test_tracker_persists_discovery_and_telegram_queue_integration(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            config = {**self.config, "sources": []}
            with patch.object(tracker, "ROOT", root), patch.object(tracker, "make_session", return_value=Mock()), \
                 patch.dict("os.environ", {"ADZUNA_APP_ID": "", "JOB_AGENT_CACHE": ""}), \
                 patch.object(web, "search_query", return_value=([self.result], "bing")), \
                 patch.object(web, "fetch", return_value=(URL, html(posting(validThrough="2099-01-01", datePosted="2020-01-01")))):
                tracker.run(config, notify=False)
            db = json.loads((root / "data/jobs.json").read_text())
            self.assertEqual(len(db["jobs"]), 1)
            self.assertEqual(db["web_discovery"]["status"], "ok")
            self.assertTrue((root / "docs/web-discovery.json").exists())
            store = agent.Store(root / "private")
            try:
                with patch.object(store, "jobs", return_value=db["jobs"]):
                    telegram = Mock()
                    agent.notify_openings(agent.Agent(store), telegram)
                    self.assertIn("Web discovery", telegram.send.call_args.args[0])
                    agent.notify_openings(agent.Agent(store), telegram)
                    telegram.send.assert_called_once()
            finally:
                store.db.close()

    def test_total_upstream_outage_still_persists_search_health(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with patch.object(tracker, "ROOT", root), patch.object(tracker, "make_session", return_value=Mock()), \
                 patch.dict("os.environ", {"ADZUNA_APP_ID": "", "JOB_AGENT_CACHE": ""}), \
                 patch.object(web, "search_query", side_effect=ValueError("blocked")):
                with self.assertRaisesRegex(RuntimeError, "Existing listings retained"):
                    tracker.run({**self.config, "sources": []}, notify=False)
            db = json.loads((root / "data/jobs.json").read_text())
            self.assertEqual(db["web_discovery"]["status"], "degraded")
            self.assertEqual(db["jobs"], {})
            self.assertNotIn("last_scan", db)

    def test_uncertain_results_are_explicit_in_telegram_command(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            tracker.atomic_json(root / "data/jobs.json", {"jobs": {}, "web_discovery": {"uncertain": [
                {**self.result, "reason": "No job facts; manual review required"}]}})
            store = agent.Store(root / "private")
            try:
                with patch.object(agent, "ROOT", root):
                    response = agent.Agent(store).handle("/discoveries")
                    self.assertIn("not confirmed openings", response)
                    self.assertIn(URL, response)
                    self.assertIn("manual review", response)
            finally:
                store.db.close()


if __name__ == "__main__":
    unittest.main()
