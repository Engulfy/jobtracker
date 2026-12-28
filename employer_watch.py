"""Check every requested employer on each full scan, with explicit coverage results."""
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import urljoin, urlsplit
import re

import requests
import web_discovery as web


ALIASES = {
    "Amazon / AWS": ["Amazon", "Amazon Web Services"],
    "HRT": ["Hudson River Trading"],
    "QRT": ["Qube Research", "Qube Research and Technologies"],
    "OGP": ["Open Government Products"],
    "Meta": ["Facebook"],
    "GovTech": ["Government Technology Agency"],
    "JPMorgan": ["JPMorgan Chase", "J.P. Morgan", "JPMorganChase"],
    "GIC": ["Government of Singapore Investment Corporation"],
    "OCBC": ["Oversea Chinese Banking Corporation"],
    "UOB": ["United Overseas Bank"],
    "Sea": ["Sea Limited", "Sea Group"],
}


def same_employer(expected, actual):
    def normal(value):
        value = re.sub(r"\b(?:pte|ltd|limited|inc|corporation|corp|the)\b", "", value, flags=re.I)
        return re.sub(r"[^a-z0-9]", "", value.casefold())
    actual = normal(actual)
    return any(actual == normal(name) or (len(normal(name)) >= 4 and actual.startswith(normal(name)))
               for name in [expected, *ALIASES.get(expected, [])])


def fallback(target, timestamp, provider):
    """Visit the supplied career page and check up to two candidate detail pages."""
    report = {"status": "unavailable", "last_attempt": timestamp, "careers_url": target["careers_url"],
              "complete": False, "matched": 0, "page_checked": False,
              "search_checked": False, "page_failures": 0}
    rows, candidates = [], {}
    now = web.date(timestamp)
    company = target["company"]

    def verify(raw, url):
        found, _ = web.parse_postings(raw, url, now)
        return [job for job in found if same_employer(company, job["company"])]

    with requests.Session() as session:
        session.headers.update({"User-Agent": "SGTechEarlyCareerTracker/1.0", "Accept": "text/html"})
        try:
            url, raw = web.fetch(session, target["careers_url"])
            report["page_checked"] = True
            rows.extend(verify(raw, url))
            page = web.Page()
            page.feed(raw)
            # A linked external ATS is permitted. Its JobPosting must name this employer.
            for href, title in page.links:
                if web.relevant({"title": title}):
                    try:
                        link = web.canonical_url(urljoin(url, href))
                        if link != url:
                            candidates.setdefault(link, None)
                    except ValueError:
                        continue
        except (requests.RequestException, ValueError, TypeError, KeyError, OSError, RecursionError):
            report["page_failures"] += 1
        # A successful HTTP response from a landing page is not complete job coverage.
        host = urlsplit(target["careers_url"]).hostname
        query = f'site:{host} "{company}" Singapore graduate internship entry level'
        try:
            results, used = web.search_query(session, query, provider)
            report.update(search_checked=True, provider=used)
            for item in results:
                try:
                    link = web.canonical_url(item["url"])
                    candidates.setdefault(link, None)
                except ValueError:
                    continue
        except (requests.RequestException, ValueError, TypeError, KeyError, OSError):
            pass
        for link in list(candidates)[:2]:
            try:
                url, raw = web.fetch(session, link)
                rows.extend(verify(raw, url))
            except (requests.RequestException, ValueError, TypeError, KeyError, OSError, RecursionError):
                report["page_failures"] += 1
    report["status"] = "needs_review" if report["page_checked"] or report["search_checked"] else "unavailable"
    return rows, report


def check_all(targets, succeeded, fetched, db, timestamp, eligible, provider="auto", checkpoint=None):
    """Direct feed results count as checks. Missing or failed feeds get a fresh fallback."""
    previous = db.get("employer_watch", {}).get("companies", {})
    reports = {t["company"]: {"status": "pending", "last_attempt": "", "complete": False,
                              "careers_url": t["careers_url"], "matched": 0}
               for t in targets}
    state = db["employer_watch"] = {"last_scan": timestamp, "total": len(targets), "companies": reports}
    additions = []

    def save():
        state["attempted"] = sum(r["status"] != "pending" for r in reports.values())
        state["direct_checked"] = sum(r["status"].startswith("direct_") for r in reports.values())
        state["fallback_checked"] = sum(r.get("fallback_attempted", False) for r in reports.values())
        state["incomplete"] = sum(not r["complete"] for r in reports.values())
        if checkpoint:
            checkpoint()

    pending = []
    for target in targets:
        company = target["company"]
        keys = set(target.get("sources") or [])
        good = keys & succeeded
        if good:
            reports[company].update(status="direct_checked" if good == keys else "direct_partial",
                                    last_attempt=timestamp, complete=good == keys,
                                    matched=sum(j.get("source") in good for j in fetched))
        if not keys or good != keys:
            pending.append(target)
    save()
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = {pool.submit(fallback, target, timestamp, provider): target for target in pending}
        for future in as_completed(futures):
            target = futures[future]
            company = target["company"]
            try:
                rows, report = future.result()
                rows = [job for job in rows if eligible(job)]
                additions.extend(rows)
                report["matched"] = len(rows)
                report["fallback_attempted"] = True
                if rows:
                    report["status"] = "verified_matches"
                report["last_success"] = (timestamp if rows else previous.get(company, {}).get("last_success", ""))
                if reports[company]["status"] == "direct_partial":
                    report.update(fallback_status=report["status"], status="direct_partial",
                                  matched=report["matched"] + reports[company]["matched"])
                reports[company] = report
            except (requests.RequestException, ValueError, TypeError, KeyError, OSError, RecursionError):
                reports[company].update(status="unavailable", last_attempt=timestamp, fallback_attempted=True)
            save()
    return additions
