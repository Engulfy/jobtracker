"""Offline regressions for graduate screening and additional career sources."""
from datetime import datetime, timezone
import json
from unittest import TestCase
from unittest.mock import Mock, patch

import job_sources as sources
import tracker
import web_discovery as web


def job(title, description="", **fields):
    return dict(title=title, description=description, location="Singapore", **fields)


class GraduateTests(TestCase):
    def test_early_experience_signals(self):
        for requirement in ("0-5 years of experience", "0 to 8 years", "0–3 yrs relevant experience",
                            "0—4 YOE", "1+ years’ working experience", "fresh graduates welcome",
                            "No prior experience is required", "2 years in software development"):
            with self.subTest(requirement=requirement):
                self.assertTrue(tracker.eligible(job("SWE", requirement)))
        for requirement in ("10 years of experience", "3–5 years of experience", "12+ YOE"):
            self.assertFalse(tracker.eligible(job("AI Engineer", requirement)))
        self.assertFalse(tracker.eligible(job("Data Analyst", minimum_years=5)))
        self.assertFalse(tracker.eligible(job("Software Engineer", "Build a platform")))

    def test_programme_and_sector_matching(self):
        for title in ("OCBC Graduate Talent Programme", "Management Associate Programme",
                      "Analyst Development Program", "Global Private Bank Program - Full Time Analyst",
                      "University Grad, SWE", "Graduate Business Intelligence Analyst",
                      "New Grad Applied Scientist", "Graduate Econometrics Analyst"):
            row = job(title, "Rotation through banking and analytics")
            self.assertTrue(tracker.eligible(row), title)
            self.assertEqual(row["category"], "New grad / entry-level")
        summer = job("Investment Banking Summer Analyst")
        self.assertTrue(tracker.eligible(summer))
        self.assertEqual(summer["category"], "Internship")
        for title in ("Sales Executive, Graduate Talent Programme", "Senior Data Analyst",
                      "Human Resources Graduate Programme", "Data Entry Assistant", "Technology Program Manager"):
            self.assertFalse(tracker.eligible(job(title, "0 to 2 years in finance")))
        self.assertFalse(tracker.eligible(job("Graduate Talent Programme", "Retail buying rotations")))

    def test_web_experience_metadata_and_snippet_gate(self):
        for title in ("AI Engineer", "Software Engineer", "Graduate Talent Programme", "Analyst 0-5 years"):
            self.assertTrue(web.relevant({"title": title}))
        posting = {"@type": "JobPosting", "title": "Data Scientist", "description": "Build models",
                   "jobLocation": {"address": {"addressCountry": "SG"}}, "hiringOrganization": {"name": "A"}}
        for months, accepted in ((0, True), (24, True), (36, False)):
            posting["experienceRequirements"] = {"monthsOfExperience": months}
            html = '<script type="application/ld+json">' + json.dumps(posting) + '</script>'
            rows, _ = web.parse_postings(html, "https://example.org/job", datetime.now(timezone.utc))
            self.assertEqual(tracker.eligible(rows[0]), accepted)

    def test_daily_priority_does_not_replace_rotation(self):
        db = {"jobs": {}}
        config = {"web_discovery": {"enabled": True, "queries": list(map(str, range(25))),
                                    "daily_queries": ["employer"]}}
        with patch.object(web.time, "sleep"), patch.object(web, "search_query", return_value=([], "bing")) as search:
            for day, first in ((1, "0"), (2, "24")):
                search.reset_mock()
                web.discover(Mock(), config, db, f"2026-01-0{day}T00:00:00Z", tracker.eligible)
                self.assertEqual([c.args[1] for c in search.call_args_list[:2]], ["employer", first])

    def test_direct_result_link_and_deferred_candidates(self):
        raw = '<a href="https://example.org/job">Singapore Software Engineer</a>'
        with patch.object(web, "fetch", return_value=("https://duckduckgo.com", raw)):
            self.assertEqual(web.search(Mock(), "query", "duckduckgo")[0]["url"], "https://example.org/job")
        db = {"jobs": {}, "web_discovery": {"pending": [{"url": f"https://example.org/{i}"} for i in range(3)]}}
        config = {"web_discovery": {"enabled": True, "queries": ["query"], "max_pages": 2}}
        item = {"title": "SWE", "url": "https://example.org/new"}
        with patch.object(web.time, "sleep"), patch.object(web, "search_query", return_value=([item], "bing")), \
                patch.object(web, "fetch", side_effect=lambda session, url: (url, "")) as fetch:
            web.discover(Mock(), config, db, "2026-01-01T00:00:00Z", tracker.eligible)
            self.assertEqual(fetch.call_args_list[1].args[1], item["url"])


class BoardTests(TestCase):
    def test_mcf_status_location_expiry_and_identity(self):
        source = dict(type="mcf", slug="tech", company="MyCareersFuture", filters={"search": "SWE"})
        meta = {"jobDetailsUrl": "https://www.mycareersfuture.gov.sg/job/tech/swe-1", "expiryDate": "2099-01-01"}
        item = dict(uuid="1", title="SWE", status={"jobStatus": "Re-open"}, minimumYearsExperience=0,
                    postedCompany={"name": "FACEBOOK SINGAPORE PTE. LTD."}, metadata=meta,
                    address={"isOverseas": False})
        results = [item, dict(item, uuid="2", address={"isOverseas": True}),
                   dict(item, uuid="3", status={"jobStatus": "Closed"}),
                   dict(item, uuid="4", metadata=dict(meta, expiryDate="2020-01-01"))]
        with patch.object(sources, "get_data", return_value={"results": results, "total": 4}):
            jobs = sources.fetch_mcf(Mock(), source)
            other = sources.fetch_mcf(Mock(), dict(source, slug="meta"))
        self.assertEqual(len(jobs), 1)
        self.assertTrue(tracker.eligible(jobs[0]))
        self.assertEqual(jobs[0]["company"], "Meta")
        self.assertEqual(len(tracker.dedupe_run(jobs + other)), 1)
        direct = dict(jobs[0], provider="Greenhouse", uid="direct")
        self.assertEqual(tracker.dedupe_run(jobs + [direct]), [direct])
        old = dict(jobs[0], status="Open", valid_through="2026-01-01")
        tracker.reconcile({"jobs": {"mcf:1": old}}, [], set(), "2026-01-01T16:00:00+00:00", {})
        self.assertEqual(old["status"], "Closed")

    def test_missing_and_repeated_pages_fail(self):
        for page in ([], [{"id": 1}]):
            with self.assertRaises(ValueError):
                list(sources.pages(lambda p, n: {"total": 2, "jobs": page}, "jobs", "total", "id"))

    def test_apple_search_and_qualification(self):
        source = dict(type="apple", slug="apple", company="Apple")
        row = dict(id="123-1", postingTitle="Software Engineer", transformedPostingTitle="swe",
                   locations=[{"countryName": "Singapore"}])
        details = dict(jobNumber=row["id"], postingTitle=row["postingTitle"], minimumQualifications="0-5 years")
        session = Mock()
        def page(data):
            raw = json.dumps(json.dumps({"loaderData": data}))
            return Mock(text="window.__staticRouterHydrationData = JSON.parse(" + raw + ")")
        session.get.side_effect = [page({"search": {"totalRecords": 1, "searchResults": [row]}}),
                                   page({"jobDetails": {"jobsData": details}})]
        jobs = sources.fetch_apple(session, source, tracker.candidate_title)
        self.assertTrue(tracker.eligible(jobs[0]))
        self.assertEqual(jobs[0]["url"], "https://jobs.apple.com/en-sg/details/123-1/swe")

    def test_netflix_uses_actual_locations_and_fetches_details(self):
        source = dict(type="netflix", slug="netflix", company="Netflix")
        row = dict(id=9, name="AI Engineer")
        data = dict(row, locations=["Singapore"], job_description="Fresh graduates welcome",
                    canonicalPositionUrl="https://explore.jobs.netflix.net/careers/job/9")
        with patch.object(sources, "get_data", side_effect=[{"count": 1, "positions": [row]}, data]):
            jobs = sources.fetch_netflix(Mock(), source, tracker.candidate_title)
        self.assertTrue(tracker.eligible(jobs[0]))


class GovernmentAndBoardTests(TestCase):
    def test_feed_spans_scripts_and_checks_location_source_and_deadline(self):
        item = dict(id="14/abc-123", jobSource="hrp", name="Data Scientist", agency="Agency",
                    experienceLevels=["0 - 1 year", "4 - 6 years"], isAvailable=True,
                    closingTimestamp=253402128000000)
        payload = json.dumps({"jobs": [item, dict(item, id="15", closingTimestamp=1000),
                                      dict(item, id="16", isAvailable=False),
                                      dict(item, id="17", experienceLevels=["4 - 6 years"])]})
        session = Mock()
        session.get.return_value.content = "".join(
            "<script>self.__next_f.push([1," + json.dumps(chunk) + "])</script>"
            for chunk in (payload[:33], payload[33:])).encode()
        spec = dict(type="careersgov", slug="singapore", company="Careers@Gov")
        jobs = sources.fetch_careers_gov(session, spec)
        self.assertEqual(len(jobs), 2)
        self.assertTrue(tracker.eligible(jobs[0]))
        self.assertFalse(tracker.eligible(jobs[1]))
        self.assertEqual(jobs[0]["company"], "Agency")
        self.assertEqual(jobs[0]["url"], "https://jobs.careers.gov.sg/jobs/hrp/14/abc-123")
        session.get.return_value.content = b"Unavailable"
        with self.assertRaises(ValueError):
            sources.fetch_careers_gov(session, spec)

    def test_board_topics_rotate_and_sources_stay_distinct(self):
        config = {"web_discovery": {"enabled": True, "job_boards": ["one", "two"],
                                    "board_queries": ["AI", "finance"], "daily_queries": ["fixed"]}}
        db = {"jobs": {}}
        with patch.object(web.time, "sleep"), patch.object(web, "search_query", return_value=([], "bing")) as search:
            for day, topic in ((1, "AI"), (2, "finance")):
                search.reset_mock()
                web.discover(Mock(), config, db, f"2026-01-0{day}T00:00:00Z", tracker.eligible)
                self.assertEqual(search.call_args_list[0].args[1], f"site:one Singapore {topic}")
                self.assertEqual(search.call_args_list[-1].args[1], "fixed")

    def test_experience_metadata_excludes_mid_senior_even_with_boilerplate(self):
        self.assertFalse(tracker.eligible(job("Data Scientist", "Early careers", experience_level="Mid-Senior Level")))
        self.assertFalse(tracker.eligible(job("Associate Data Analyst", "Minimum 5 years experience. Early careers.")))
