"""Employer checks must not be starved by daily search limits or conceal failures."""
import json
from pathlib import Path
import unittest
import tempfile
from unittest.mock import Mock, patch

import employer_watch as watch
import tracker

STAMP = "2026-12-28T01:00:00+00:00"


def target(name, sources=None):
    return dict(company=name, careers_url="https://careers.example.org/", sources=sources or [])


class EmployerWatchTests(unittest.TestCase):
    def test_all_63_considered_each_scan_and_failed_direct_gets_fallback(self):
        targets = json.loads((Path(__file__).parent / "employers.json").read_text("utf8"))
        keys = {key for t in targets for key in t.get("sources", [])}
        failed = next(t["sources"][0] for t in targets if t["company"] == "Jane Street")
        keys.remove(failed)
        fallback_count = sum(not set(t.get("sources", [])) <= keys or not t.get("sources") for t in targets)
        db = {"jobs": {}}
        report = dict(status="needs_review", last_attempt=STAMP, complete=False, matched=0)
        with patch.object(watch, "fallback", return_value=([], report)) as fallback:
            for _ in range(2):
                watch.check_all(targets, keys, [], db, STAMP, tracker.eligible)
                self.assertEqual(db["employer_watch"]["attempted"], 63)
                self.assertEqual(db["employer_watch"]["fallback_checked"], fallback_count)
                self.assertEqual(set(db["employer_watch"]["companies"]), {t["company"] for t in targets})
            self.assertEqual(fallback.call_count, fallback_count * 2)
        self.assertFalse(db["employer_watch"]["companies"]["Jane Street"]["complete"])

    def test_unavailable_and_partial_checks_are_checkpointed(self):
        targets = [target("Partial", ["good", "bad"]), target("Failed")]
        db = {"jobs": {}}
        checkpoints = []
        def fallback(t, *args):
            if t["company"] == "Failed":
                raise ValueError("blocked")
            return [], dict(status="needs_review", complete=False, last_attempt=STAMP)
        with patch.object(watch, "fallback", side_effect=fallback):
            watch.check_all(targets, {"good"}, [], db, STAMP, tracker.eligible,
                            checkpoint=lambda: checkpoints.append(db["employer_watch"]["attempted"]))
        states = db["employer_watch"]["companies"]
        self.assertEqual(states["Partial"]["status"], "direct_partial")
        self.assertEqual(states["Failed"]["status"], "unavailable")
        self.assertEqual(checkpoints[-1], 2)
        self.assertGreater(len(checkpoints), 2)

    def test_landing_page_and_search_snippet_never_become_job(self):
        with patch.object(watch.web, "fetch", return_value=("https://example.org/", "<h1>Singapore graduate jobs</h1>")), \
             patch.object(watch.web, "search_query", return_value=([
                 dict(title="Graduate SWE Singapore", url="https://example.org/role")], "bing")):
            jobs, report = watch.fallback(target("Example"), STAMP, "auto")
        self.assertEqual(jobs, [])
        self.assertEqual(report["status"], "needs_review")
        self.assertFalse(report["complete"])

    def test_verified_job_must_match_employer_location_and_seniority(self):
        def html(name, title, country):
            row = {"@type": "JobPosting", "title": title, "description": "Build software",
                   "hiringOrganization": {"name": name},
                   "jobLocation": {"address": {"addressCountry": country}}}
            return '<script type="application/ld+json">' + json.dumps(row) + '</script>'
        for name, title, country, count in (
                ("Other Employer", "Graduate SWE", "SG", 0),
                ("Example", "Senior SWE", "SG", 0),
                ("Example", "Graduate SWE", "US", 0),
                ("Example", "Graduate SWE", "SG", 1)):
            db = {"jobs": {}}
            with patch.object(watch.web, "fetch", return_value=("https://example.org/job", html(name, title, country))), \
                 patch.object(watch.web, "search_query", return_value=([], "bing")):
                jobs = watch.check_all([target("Example")], set(), [], db, STAMP, tracker.eligible)
            self.assertEqual(len(jobs), count)
            self.assertEqual(db["employer_watch"]["companies"]["Example"]["matched"], count)
            self.assertFalse(db["employer_watch"]["companies"]["Example"]["complete"])

    def test_employer_aliases_do_not_match_similar_words(self):
        self.assertTrue(watch.same_employer("Meta", "Facebook Singapore Pte. Ltd."))
        self.assertTrue(watch.same_employer("JPMorgan", "J.P. Morgan Chase Bank"))
        self.assertFalse(watch.same_employer("Sea", "Seagate"))
        self.assertFalse(watch.same_employer("GIC", "Strategic Consulting"))


class ScanIntegrationTests(unittest.TestCase):
    def test_target_watch_runs_on_every_full_scan_and_survives_export(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "employers.json").write_text(json.dumps([target("Tracked", ["greenhouse:demo"]),
                                                           target("Missing")]), encoding="utf8")
            config = {"sources": [{"type": "greenhouse", "slug": "demo", "company": "Tracked"}],
                      "employer_watch": {"enabled": True}}
            row = dict(uid="greenhouse:demo:1", source="greenhouse:demo", provider="Greenhouse",
                       company="Tracked", title="Graduate SWE", location="Singapore",
                       description="Develop software", url="https://example.org/role")
            report = dict(status="needs_review", complete=False, last_attempt=STAMP)
            with patch.object(tracker, "ROOT", root), patch.object(tracker, "make_session", return_value=Mock()), \
                 patch.object(tracker, "fetch_greenhouse", return_value=[row]), \
                 patch.object(watch, "fallback", return_value=([], report)) as fallback, \
                 patch.object(tracker.time, "sleep"), \
                 patch.dict("os.environ", {"ADZUNA_APP_ID": "", "JOB_AGENT_CACHE": ""}):
                for _ in range(2):
                    tracker.run(config, notify=False)
                    saved = json.loads((root / "data/jobs.json").read_text("utf8"))
                    self.assertEqual(saved["employer_watch"]["attempted"], 2)
                    self.assertEqual(saved["employer_watch"]["companies"]["Tracked"]["status"], "direct_checked")
                    self.assertFalse(saved["employer_watch"]["companies"]["Missing"]["complete"])
                self.assertEqual(fallback.call_count, 2)
