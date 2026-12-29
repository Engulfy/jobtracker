#!/usr/bin/env python3
"""Singapore tech early-career job tracker using public employer career feeds."""
from __future__ import annotations

import argparse
import csv
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from html import escape, unescape
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import time
import traceback
from typing import Any

import requests
from health import observe
from employer_watch import check_all
from alert_format import grouped_batches, public_digest, available, daily_messages, field, reference
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
from job_sources import (fetch_amazon, fetch_apple, fetch_careers_gov, fetch_google, fetch_mcf, fetch_netflix,
                         fetch_workday, fetch_recruitee)
from web_discovery import discover, canonical_url

ROOT = Path(__file__).resolve().parent
LOGGER = logging.getLogger("sg-jobs")
UTC = timezone.utc
HEADERS = {"User-Agent": "SGTechEarlyCareerTracker/1.0 (personal monitoring)", "Accept": "application/json"}

# Match technologies in the actual job title, rather than any incidental skills
# mentioned in a non-technical job's description.
TECH = re.compile(
    r"\b(?:software|swe|sde|tech|technology|developer|programmer|full[ -]?stack|front[ -]?end|back[ -]?end|"
    r"analytics|business intelligence|bi analyst|nlp|natural language processing|mlops|"
    r"banking|private bank|investments?|asset management|wealth management|capital markets|"
    r"global markets|equity research|trading|trader|treasury|(?:market|credit|model) risk|"
    r"risk analyst|fintech|econometrics|"
    r"site reliability|\bsre\b|devops|cloud|platform|infrastructure|\binfra\b|"
    r"cyber(?:security)?|security|penetration|vulnerabilit\w*|malware|"
    r"data|finance|financial|economics?|economist|quant(?:itative)?|"
    r"machine learning|\bml\b|\bai\b|artificial intelligence|deep learning|"
    r"computer vision|\bllm\b|\bgenai\b|automation|robotic\w*|"
    r"(?:test|quality assurance|\bqa\b) engineer|embedded|firmware|"
    r"systems? engineer|network engineer|quant(?:itative)? (?:developer|research(?:er)?|engineer|trading|trader|analyst)|"
    r"research engineer|research scientist|applied scientist|product engineer|product manager|product management|technical product|product design|"
    r"ui\s*[/&-]\s*ux|user experience|technology analyst|technology consultant|technology (?:intern|graduate|trainee)|"
    r"technical analyst|information technology|\bit\b (?:engineer|analyst|support)|"
    r"solutions? engineer|mobile engineer|\bios\b developer|android developer|"
    r"cloud computing|linux|big data|database|algorithm\w*|blockchain|hardware|fpga|semiconductor|computer science|information systems|"
    r"security researcher|computing|web developer)\b",
    re.I,
)
INTERNSHIP = re.compile(
    r"\b(?:interns?|internships?|industrial attachment|co[ -]?op|(?:summer|off[ -]cycle) analyst)\b", re.I)
PROGRAM = re.compile(
    r"\b(?:(?:graduate|young|emerging|early|future|global|technology) talent|"
    r"(?:graduate|management|analyst|talent|technology) (?:development |rotational )?program(?:me)?|"
    r"management associate|apprenticeship|graduate associate|ventures graduate)\b", re.I)
GRAD_TITLE = re.compile(
    r"\b(?:(?:fresh|new|university)[ -]?grad(?:uate)?s?|graduates?|graduating|entry[ -]?level|"
    r"early[ -]?careers?|junior|trainee|apprentice|associate|campus hire|full[ -]time analyst)\b", re.I)
GRAD_DESCRIPTION = re.compile(
    r"\b(?:(?:recent|fresh|new|university)[ -](?:university )?grad(?:uate)?s?|"
    r"entry[ -]?level|early careers?|graduate (?:talent )?program(?:me)?|"
    r"no (?:prior |previous )?(?:relevant |work |professional )?experience (?:is )?(?:required|needed|necessary)|"
    r"(?:up to|less than) [12] years?|(?:graduat(?:ing|ed)|graduation(?: date)?) "
    r"(?:in|between|of|by) (?:[a-z]+ )?20\d{2})\b", re.I)
ENTRY_I = re.compile(r"\b(?:engineer|developer|scientist|analyst)\s+(?:i|1)\b", re.I)
SENIOR = re.compile(r"\b(?:senior|sr\.?|staff|principal|lead|director|head of|vp|vice president|"
                    r"managerial|engineering manager|program(?:me)? manager|(?<!product )manager(?=\s*[,–-])|architect|expert|"
                    r"chief|distinguished|avp|engineer (?:iii|iv|[3-9]))\b", re.I)
SG = re.compile(r"\bsingapore\b|\bsg\b", re.I)
TAG = re.compile(r"<[^>]+>")
SPACE = re.compile(r"\s+")
YEAR_RANGE = re.compile(r"\b(\d{1,2})\s*(?:[-–—~]|to)\s*\d+\s*(?:yrs?|years?)\b", re.I)
EXPERIENCE = re.compile(
    r"\b(?P<low>\d{1,2})(?:\s*(?:[-–—~]|to)\s*\d{1,2})?\s*\+?\s*"
    r"(?:yoe|(?:years?|yrs?)['’]?(?:\s+of)?\s+"
    r"(?:(?:relevant|professional|working|work|industry|software|engineering|development|related|prior|full-time|hands-on)\s+){0,4}"
    r"(?:experience|exp)|(?:years?|yrs?)(?=\s+(?:in|as)\b))\b", re.I)


OFF_TOPIC = re.compile(
    r"\b(?:human resources|hr (?:assistant|executive|intern)|recruiter|sales (?:executive|trainee|"
    r"development representative|personnel)|customer service|financial (?:planner|consultant|advis[eo]r)|"
    r"security (?:guard|officer)|data entry|tech sales|overseas|physical security|lecturer|work-study diploma|industrial security|security outreach)\b", re.I)


def candidate_title(title):
    return (not SENIOR.search(title) and not OFF_TOPIC.search(title)
            and bool(TECH.search(title) or PROGRAM.search(title)))


def tidy(s: Any) -> str:
    return SPACE.sub(" ", unescape(TAG.sub(" ", str(s or "")))).strip()


def iso_utc(value: Any) -> str:
    """Parse timestamps when supplied. Return blank if unknown."""
    if value is None or value == "":
        return ""
    try:
        if isinstance(value, (int, float)):
            timestamp = float(value) / (1000 if float(value) > 1e11 else 1)
            return datetime.fromtimestamp(timestamp, UTC).isoformat(timespec="seconds")
        if isinstance(value, str):
            return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(UTC).isoformat(timespec="seconds")
    except (ValueError, OverflowError, TypeError):
        LOGGER.debug("Unparseable date: %r", value)
    return ""


def make_session() -> requests.Session:
    s = requests.Session()
    retries = Retry(total=2, backoff_factor=1, status_forcelist=[429, 500, 502, 503, 504],
                    allowed_methods=["GET", "POST"])
    s.mount("https://", HTTPAdapter(max_retries=retries))
    s.headers.update(HEADERS)
    return s


def get_json(session: requests.Session, url: str, params: dict | None = None) -> Any:
    response = session.get(url, params=params, timeout=20)
    response.raise_for_status()
    return response.json()


def fetch_greenhouse(session: requests.Session, source: dict) -> list[dict]:
    slug = source["slug"]
    payload = get_json(session, f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs",
                       {"content": "true"})
    if not isinstance(payload, dict) or not isinstance(payload.get("jobs"), list):
        raise ValueError("Unexpected Greenhouse response")
    return [dict(uid=f"greenhouse:{slug.lower()}:{j['id']}", company=source["company"],
                 provider="Greenhouse", source=f"greenhouse:{slug.lower()}", title=j.get("title", ""),
                 location=(j.get("location") or {}).get("name", ""),
                 description=tidy(j.get("content", "")),
                 url=j.get("absolute_url", ""),
                 posted_at="", updated_at=iso_utc(j.get("updated_at")),
                 employment_type=" ".join(str(m.get("value") or "") for m in j.get("metadata") or []
                                          if m.get("name", "").lower() in {"employment type", "job type"}),
                 experience_level=" ".join(str(m.get("value") or "") for m in j.get("metadata") or []
                                           if m.get("name", "").lower() in {"experience level", "job type"}))
            for j in payload["jobs"] if j.get("id")]


def fetch_lever(session: requests.Session, source: dict) -> list[dict]:
    slug = source["slug"]
    all_rows = []
    # Lever endpoint pages with skip/limit rather than returning everything at once.
    limit = 100
    for skip in range(0, 2000, limit):
        rows = get_json(session, f"https://api.lever.co/v0/postings/{slug}",
                        {"mode": "json", "skip": skip, "limit": limit})
        if not isinstance(rows, list):
            raise ValueError("Unexpected Lever response")
        for j in rows:
            cats = j.get("categories") or {}
            desc = " ".join([str(j.get("descriptionPlain") or j.get("description") or ""),
                             str(j.get("additionalPlain") or ""),
                             str(j.get("lists") or "")])
            all_rows.append(dict(uid=f"lever:{slug.lower()}:{j['id']}", company=source["company"],
                                 provider="Lever", source=f"lever:{slug.lower()}",
                                 title=j.get("text", ""), location=cats.get("location", ""),
                                 description=tidy(desc), url=j.get("hostedUrl") or j.get("applyUrl") or "",
                                 posted_at=iso_utc(j.get("createdAt")),
                                 updated_at=iso_utc(j.get("updatedAt")),
                                 employment_type=cats.get("commitment", "")))
        if len(rows) < limit:
            return all_rows
        time.sleep(0.3)
    raise ValueError("Lever pagination exceeded 2,000 jobs: expand page limit")


def fetch_ashby(session: requests.Session, source: dict) -> list[dict]:
    slug = source["slug"]
    payload = get_json(session, f"https://api.ashbyhq.com/posting-api/job-board/{slug}")
    if not isinstance(payload, dict) or not isinstance(payload.get("jobs"), list):
        raise ValueError("Unexpected Ashby response")
    found = []
    for j in payload["jobs"]:
        if j.get("isListed") is False:
            continue
        other = []
        for loc in j.get("secondaryLocations") or []:
            if isinstance(loc, dict):
                address = loc.get("address") or {}
                other.append(loc.get("location") or address.get("addressLocality") or "")
            elif isinstance(loc, str):
                other.append(loc)
        job_url = j.get("jobUrl") or j.get("applyUrl") or ""
        job_id = j.get("id") or hashlib.sha256(job_url.encode()).hexdigest()[:20]
        found.append(dict(uid=f"ashby:{slug.lower()}:{job_id}", company=source["company"],
                          provider="Ashby", source=f"ashby:{slug.lower()}",
                          title=j.get("title", ""), location="; ".join([j.get("location") or "", *other]).strip("; "),
                          description=tidy(j.get("descriptionPlain") or j.get("descriptionHtml") or ""),
                          url=job_url, posted_at=iso_utc(j.get("publishedAt")),
                          updated_at=iso_utc(j.get("updatedAt")),
                          employment_type=j.get("employmentType") or ""))
    return found



def fetch_smartrecruiters(session: requests.Session, source: dict) -> list[dict]:
    """Read public postings on SmartRecruiters; country filter keeps volume low."""
    slug = source["slug"]
    out = []
    for offset in range(0, 2000, 100):
        payload = get_json(session, f"https://api.smartrecruiters.com/v1/companies/{slug}/postings",
                           {"limit": 100, "offset": offset, "country": "sg", "destination": "PUBLIC"})
        if not isinstance(payload, dict) or not isinstance(payload.get("content"), list):
            raise ValueError("Unexpected SmartRecruiters response")
        rows = payload["content"]
        def description_for(j: dict) -> tuple[str, str]:
            loc = j.get("location") or {}
            location = ", ".join(str(loc.get(k) or "") for k in ("city", "region", "country"))
            title = j.get("name") or ""
            if not SG.search(location) or not candidate_title(title):
                return str(j["id"]), ""
            # Explicit internship/graduate metadata already supplies eligibility.
            metadata = " ".join(str(j.get(k) or "") for k in ("experienceLevel", "typeOfEmployment"))
            if TECH.search(title) and (INTERNSHIP.search(title + " " + metadata)
                                       or GRAD_TITLE.search(title + " " + metadata) or ENTRY_I.search(title)):
                return str(j["id"]), ""
            detail = get_json(session, f"https://api.smartrecruiters.com/v1/companies/{slug}/postings/{j['id']}")
            sections = (detail.get("jobAd") or {}).get("sections") or {}
            return str(j["id"]), tidy(" ".join(str(v.get("text") or "") for v in sections.values() if isinstance(v, dict)))

        # Bound parallel requests so larger boards still fit the workflow timeout.
        with ThreadPoolExecutor(max_workers=4) as pool:
            descriptions = dict(pool.map(description_for, rows))
        for j in rows:
            loc = j.get("location") or {}
            parts = [loc.get("city") or "", loc.get("region") or "", loc.get("country") or ""]
            description = descriptions[str(j["id"])]
            url = j.get("jobAdUrl") or j.get("applyUrl") or f"https://jobs.smartrecruiters.com/{slug}/{j['id']}"
            out.append(dict(uid=f"smartrecruiters:{slug.lower()}:{j['id']}",
                            company=source["company"], provider="SmartRecruiters",
                            source=f"smartrecruiters:{slug.lower()}", title=j.get("name") or "",
                            location=", ".join(x for x in parts if x), description=description,
                            url=url, posted_at=iso_utc(j.get("releasedDate")),
                            updated_at="", employment_type=(j.get("typeOfEmployment") or {}).get("label", "")
                            if isinstance(j.get("typeOfEmployment"), dict) else j.get("typeOfEmployment", ""),
                            experience_level=(j.get("experienceLevel") or {}).get("label", "")
                            if isinstance(j.get("experienceLevel"), dict) else j.get("experienceLevel", "")))
        if len(rows) < 100 or offset + len(rows) >= int(payload.get("totalFound", 0)):
            return out
        time.sleep(0.3)
    raise ValueError("SmartRecruiters pagination exceeded 2,000 Singapore jobs")

def fetch_adzuna(session: requests.Session, config: dict) -> list[dict]:
    app_id = os.getenv("ADZUNA_APP_ID")
    app_key = os.getenv("ADZUNA_APP_KEY")
    if not app_id or not app_key:
        LOGGER.info("Adzuna skipped: add ADZUNA_APP_ID and ADZUNA_APP_KEY to expand coverage")
        return []
    all_rows = []
    searches = [(query, {}) for query in config.get("adzuna_queries", [])]
    searches += [(f"employer: {company}", {"company": company}) for company in config.get("adzuna_companies", [])]
    for query, employer_filter in searches:
        try:
            payload = get_json(session, "https://api.adzuna.com/v1/api/jobs/sg/search/1", {
                "app_id": app_id, "app_key": app_key, "results_per_page": 50,
                "what": "" if employer_filter else query, "where": "Singapore", "sort_by": "date", "content-type": "application/json",
                **employer_filter,
            })
            if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
                raise ValueError("Unexpected Adzuna response")
            for j in payload["results"]:
                location = j.get("location") or {}
                company = j.get("company") or {}
                all_rows.append(dict(uid=f"adzuna:{j['id']}",
                                     company=company.get("display_name") or "Unknown company",
                                     provider="Adzuna", source="adzuna", title=j.get("title") or "",
                                     location=location.get("display_name") or "Singapore",
                                     description=tidy(j.get("description")),
                                     url=j.get("redirect_url") or "",
                                     posted_at=iso_utc(j.get("created")), updated_at="", employment_type=""))
        except (requests.RequestException, ValueError, KeyError) as exc:
            LOGGER.warning("Adzuna query %r failed: %s", query, exc)
        time.sleep(0.25)
    return all_rows


def eligible(job: dict) -> bool:
    title, description = tidy(job.get("title")), tidy(job.get("description"))
    location = tidy(job.get("location"))
    if not SG.search(location) or not candidate_title(title):
        return False
    if re.search(r"\bmanager\b", title, re.I) and job.get("provider") == "Careers@Gov":
        if not re.search(r"\b(?:graduate|trainee|junior|assistant manager|product manager)\b", title, re.I):
            return False
    # A generic graduate scheme must offer a relevant track.
    if not TECH.search(title) and not TECH.search(description + " " + job.get("discipline", "")):
        return False
    if (INTERNSHIP.search(title) or INTERNSHIP.search(str(job.get("employment_type", "")))
            or INTERNSHIP.search(str(job.get("experience_level") or ""))):
        job["category"] = "Internship"
        return True
    minimum = job.get("minimum_years")
    if re.search(r"\bmanager\b", title, re.I) and minimum != 0 and not GRAD_TITLE.search(title):
        return False
    if minimum is not None and minimum > 2:
        return False
    level = str(job.get("experience_level") or "")
    if re.search(r"\b(?:senior|director|executive management|experienced professional)\b", level, re.I):
        return False
    years = [int(m["low"]) for m in EXPERIENCE.finditer(" ".join((title, description, level)))]
    # A compact range can stand alone, e.g. "Experience: 0–5 years".
    for field in (title, description, level):
        years.extend(int(y) for y in YEAR_RANGE.findall(field))
    graduate = GRAD_DESCRIPTION.search(description)
    if years and min(years) > 2:
        return False
    if (minimum is not None or years or PROGRAM.search(title) or GRAD_TITLE.search(title)
            or ENTRY_I.search(title) or graduate or GRAD_TITLE.search(level)):
        job["category"] = "New grad / entry-level"
        return True
    return False


def priority(job: dict, config: dict) -> int:
    """Public relevance estimate, independent of private profile and AI scores."""
    title = job.get("title", "")
    company = re.sub(r"[^\w]+", " ", job.get("company", "").casefold()).strip()
    score = 10 if job.get("category") != "Internship" else 0
    for employer in config.get("priority_companies", []):
        key = re.sub(r"[^\w]+", " ", employer.casefold()).strip()
        if key and (company == key or company.startswith(key + " ")):
            score += 14
            break
    if any(re.search(r"(?<!\w)" + re.escape(term) + r"(?!\w)", title, re.I)
           for term in config.get("priority_keywords", [])):
        score += 7
    if PROGRAM.search(title) or re.search(r"\b(grad(?:uate)?s?|early careers?|entry.level|full.time analyst)\b", title, re.I):
        score += 9
    if job.get("minimum_years") == 0 or ENTRY_I.search(title):
        score += 5
    if job.get("provider") not in ("Web discovery", "Adzuna", "MyCareersFuture"):
        score += 3
    if re.search(r"\b(?:contract|temporary|sales|recruitment|technician|support|data cent(?:re|er))\b", title, re.I):
        score -= 6
    if re.search(r"\b(?:ph\.?d|doctorate|manager)\b", title, re.I):
        score -= 8
    return score


def ranked_jobs(jobs, config, now=None):
    # Recompute so configuration changes apply even to already-delivered jobs.
    ranked = [dict(job, score=priority(job, config)) for job in jobs]
    today = (now or datetime.now(UTC)).astimezone(timezone(timedelta(hours=8))).date()
    for job in ranked:
        if job.get("valid_through"):
            try:
                days_left = (datetime.fromisoformat(job["valid_through"]).date() - today).days
            except ValueError:
                continue
            if 0 <= days_left <= 3:
                job["score"] += 4
    return sorted(ranked, key=lambda job: (job["score"], job.get("posted_at") or job.get("first_seen", "")),
                  reverse=True)


def dedupe_run(rows: list[dict]) -> list[dict]:
    """Prefer employer links, then Careers@Gov, MyCareersFuture, Adzuna and web search.

    Never collapse two different requisition IDs from the *same* ATS: they may
    represent separate application cycles. Repeated IDs are always removed.
    """
    unique: dict[str, dict] = {}
    priority = {"Careers@Gov": 1, "MyCareersFuture": 2, "Adzuna": 3, "Web discovery": 4}
    for j in sorted(rows, key=lambda x: priority.get(x.get("provider"), 0)):
        unique.setdefault(j["uid"], j)

    def signature(j: dict) -> tuple[str, str]:
        company = {"Centre for Strategic Infocomm Technologies": "CSIT",
                   "Government Technology Agency": "GovTech"}.get(j["company"], j["company"])
        company = re.sub(r"\b(?:pte|ltd|limited|inc|technologies|technology|corp|corporation)\b", "", company, flags=re.I)
        company = re.sub(r"\b(?:singapore|asia pacific|south asia)\b", "", company, flags=re.I)
        return re.sub(r"[^a-z0-9]", "", company.lower()), re.sub(r"[^a-z0-9]", "", j["title"].lower())

    preferred_urls = set()
    preferred_signatures = set()
    kept = []
    for job in unique.values():
        try:
            url = canonical_url(job["url"]) if job.get("url") else ""
        except ValueError:
            url = ""
        if job["provider"] in priority and (
                signature(job) in preferred_signatures or url in preferred_urls):
            continue
        kept.append(job)
        if job["provider"] != "Web discovery":
            if url:
                preferred_urls.add(url)
            preferred_signatures.add(signature(job))
    return kept


def load_state(path: Path) -> dict:
    if not path.exists():
        return {"version": 1, "initialized": False, "initial_digest_sent": False, "jobs": {}}
    db = json.loads(path.read_text(encoding="utf-8"))
    if db.get("version") != 1 or not isinstance(db.get("jobs"), dict):
        raise ValueError("Invalid or unsupported state file")
    db.setdefault("initial_digest_sent", False)
    return db


def reconcile(db: dict, fetched: list[dict], succeeded: set[str], now: str, config: dict) -> list[dict]:
    created = []
    seen = set()
    for job in fetched:
        uid = job["uid"]
        seen.add(uid)
        job["score"] = priority(job, config)
        old = db["jobs"].get(uid)
        if old:
            was_closed = old.get("status") == "Closed"
            old.update(job)
            old.update(last_seen=now, missing_scans=0, status="Open")
            if was_closed:
                old["notified"] = False
                old["reopened_at"] = now
                old["event"] = "Reopened"
                created.append(old)
        else:
            job.update(first_seen=now, last_seen=now, missing_scans=0, status="Open",
                       notified=False, event="New")
            db["jobs"][uid] = job
            created.append(job)
    singapore_date = datetime.fromisoformat(now).astimezone(timezone(timedelta(hours=8))).date().isoformat()
    for uid, job in db["jobs"].items():
        if uid in seen:
            continue
        if (job.get("provider") in ("MyCareersFuture", "Careers@Gov") and job.get("valid_through")
                and job["valid_through"][:10] < singapore_date):
            job.update(status="Closed", closed_at=job.get("closed_at") or now)
            continue
        if job.get("source") in succeeded and job.get("provider") != "Adzuna" and job.get("status") != "Closed":
            job["missing_scans"] = job.get("missing_scans", 0) + 1
            if job["missing_scans"] >= 2:
                job["status"] = "Closed"
                job["closed_at"] = now
        elif job.get("provider") in ("Adzuna", "Web discovery") and job.get("status") == "Open":
            last = datetime.fromisoformat(job["last_seen"])
            if datetime.fromisoformat(now) - last >= timedelta(days=14):
                job["status"] = "Unverified"
    db["initialized"] = True
    db["last_scan"] = now
    return created


def telegram_message(session: requests.Session, token: str, chat_id: str, message: str) -> None:
    result = session.post(f"https://api.telegram.org/bot{token}/sendMessage",
                          json={"chat_id": chat_id, "text": message, "parse_mode": "HTML",
                                "disable_web_page_preview": True}, timeout=20)
    result.raise_for_status()
    if not result.json().get("ok"):
        raise RuntimeError(f"Telegram failed: {result.text[:200]}")


def alert_jobs(session: requests.Session, db: dict, config: dict, notify: bool) -> None:
    if not notify:
        return
    token, chat_id = os.getenv("TELEGRAM_BOT_TOKEN"), os.getenv("TELEGRAM_CHAT_ID")
    if not token or not chat_id:
        LOGGER.info("Telegram disabled: set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID")
        return
    now = datetime.fromisoformat(db.get("last_scan") or datetime.now(UTC).isoformat())
    active = ranked_jobs((j for j in db["jobs"].values() if available(j, now)), config, now)
    dashboard = config.get("dashboard_url", "").strip()
    suffix = f'\n<a href="{escape(dashboard, quote=True)}">View all jobs on dashboard</a>' if dashboard.startswith("https://") else ""
    pending = [j for j in active if not j.get("notified")]
    pending = pending[:config.get("max_alerts_per_scan", 200)]
    for events, message in grouped_batches([(j['uid'], j) for j in pending]):
        telegram_message(session, token, chat_id, message)
        for uid in events:
            db["jobs"][uid]["notified"] = True
        time.sleep(0.5)
    db["initial_digest_sent"] = True
    if pending:
        LOGGER.info("Delivered %d new/reopened job alerts", len(pending))
    previous = db.get("last_summary_at")
    interval = float(config.get("summary_interval_hours", 24))
    if interval > 0 and (not previous or now - datetime.fromisoformat(previous) >= timedelta(hours=interval)):
        for message in daily_messages(active, now):
            telegram_message(session, token, chat_id, message + suffix)
        db["last_summary_at"] = now.isoformat(timespec="seconds")


def atomic_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(obj, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    temp.replace(path)


def write_exports(db: dict) -> None:
    records = list(db["jobs"].values())
    records.sort(key=lambda j: (j.get("status") != "Open", -j.get("score", 0), j.get("company", "")))
    public_fields = ["uid", "company", "title", "location", "category", "provider", "url", "posted_at",
                     "updated_at", "first_seen", "last_seen", "status", "score", "verification",
                     "verified_at", "valid_through", "field", "reference"]
    public = [{k: field(j) if k == "field" else reference(j) if k == "reference" else j.get(k, "") for k in public_fields} for j in records]
    atomic_json(ROOT / "docs" / "jobs.json", {"last_scan": db.get("last_scan", ""), "jobs": public})
    atomic_json(ROOT / "docs" / "web-discovery.json", db.get("web_discovery", {"status": "disabled"}))
    csv_path = ROOT / "docs" / "jobs.csv"
    with csv_path.open("w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=public_fields)
        writer.writeheader()
        writer.writerows(public)


def run(config: dict, notify: bool) -> None:
    session = make_session()
    now = datetime.now(UTC).isoformat(timespec="seconds")
    db = load_state(ROOT / "data" / "jobs.json")
    fetched, succeeded = [], set()
    providers = {"greenhouse": fetch_greenhouse, "lever": fetch_lever, "ashby": fetch_ashby,
                 "smartrecruiters": fetch_smartrecruiters,
                 "mcf": fetch_mcf, "careersgov": fetch_careers_gov,
                 "apple": lambda session, source: fetch_apple(session, source, candidate_title),
                 "netflix": lambda session, source: fetch_netflix(session, source, candidate_title),
                 "workday": lambda session, source: fetch_workday(session, source, candidate_title),
                 "amazon": fetch_amazon, "google": fetch_google, "recruitee": fetch_recruitee}
    for source in config["sources"]:
        key = f"{source['type']}:{source['slug'].lower()}"
        try:
            rows = providers[source["type"]](session, source)
            # Search feeds can legitimately have zero results; employer boards may be broken.
            if not rows and source["type"] != "mcf" and any(j.get("source") == key and j.get("status") == "Open" for j in db["jobs"].values()):
                LOGGER.warning("Empty response for %s; preserving previous statuses", key)
                observe(db, key, now, False, error='unexpected_empty')
            else:
                succeeded.add(key)
                observe(db, key, now, True, len(rows))
            fetched.extend([j for j in rows if eligible(j) and str(j.get("url", "")).startswith(("https://", "http://"))])
            LOGGER.info("%s: %d raw openings", key, len(rows))
        except (requests.RequestException, ValueError, KeyError, TypeError, AttributeError) as exc:
            response = getattr(exc, 'response', None)
            error = 'http_' + str(response.status_code) if response is not None else type(exc).__name__
            observe(db, key, now, False, error=error)
            db['maintenance_health'][key]['trace'] = [
                {'file': Path(frame.filename).name, 'function': frame.name, 'line': frame.lineno}
                for frame in traceback.extract_tb(exc.__traceback__)
                if Path(frame.filename).name in ('tracker.py', 'job_sources.py', 'web_discovery.py')]
            LOGGER.warning("Failed source %s; preserving old results: %s", key, exc)
        time.sleep(0.25)
    watch = config.get("employer_watch", {})
    if watch.get("enabled"):
        targets = json.loads((ROOT / "employers.json").read_text(encoding="utf-8"))
        fetched.extend(check_all(targets, succeeded, fetched, db, now, eligible,
                                 config.get("web_discovery", {}).get("provider", "auto"),
                                 checkpoint=lambda: atomic_json(ROOT / "data/jobs.json", db)))
    if os.getenv("ADZUNA_APP_ID") and os.getenv("ADZUNA_APP_KEY"):
        for job in fetch_adzuna(session, config):
            if eligible(job) and str(job.get("url", "")).startswith(("https://", "http://")):
                fetched.append(job)
    else:
        LOGGER.info("Adzuna optional search is not configured")
    # Discovery uses no automatic retries/backoff so blocked search engines cannot
    # consume the workflow's time budget or repeatedly hit third-party pages.
    with requests.Session() as web_session:
        web_session.headers.update(HEADERS)
        previous_web_attempt = db.get('web_discovery', {}).get('last_attempt')
        fetched.extend(discover(web_session, config, db, now, eligible))
        web_state = db.get('web_discovery', {})
        if web_state.get('last_attempt') and web_state.get('last_attempt') != previous_web_attempt:
            observe(db, 'web:discovery', now, web_state.get('status') == 'ok',
                    web_state.get('matched', 0),
                    '' if web_state.get('status') == 'ok' else 'web_discovery_degraded')
    if not succeeded and not fetched:
        # Retain discovery diagnostics even when every upstream source is down.
        # Existing listing timestamps/statuses are not inferred from failed feeds.
        db["source_health"] = {"succeeded": 0, "total": len(config["sources"]),
                               "failed": [f"{s['type']}:{s['slug'].lower()}" for s in config["sources"]]}
        atomic_json(ROOT / "data" / "jobs.json", db)
        write_exports(db)
        raise RuntimeError("No job sources returned data successfully. Existing listings retained; see source health.")
    fetched = dedupe_run(fetched)
    # Prefer known direct feeds even when they temporarily failed this scan.
    known_direct = [j for j in db["jobs"].values() if j.get("status") == "Open"
                    and j.get("provider") not in ("Web discovery", "Adzuna", "MyCareersFuture", "Careers@Gov")]
    allowed = {j["uid"] for j in dedupe_run(known_direct + fetched)}
    fetched = [j for j in fetched if j["uid"] in allowed]
    for old in db["jobs"].values():
        if old.get("provider") == "Web discovery" and old.get("status") == "Open":
            if old["uid"] not in {j["uid"] for j in dedupe_run(known_direct + fetched + [old])}:
                old.update(status="Closed", closed_at=now)
    # Optional private cache for the agent; never included in public exports.
    if os.getenv("JOB_AGENT_CACHE") == "1":
        cache_path = Path(os.getenv("JOB_AGENT_HOME", str(ROOT / "private"))) / "descriptions.json"
        cache = json.loads(cache_path.read_text(encoding="utf-8")) if cache_path.exists() else {}
        for job in fetched:
            cache[job["uid"]] = {"description": job.get("description", "")[:24000],
                                  "fetched_at": now}
        atomic_json(cache_path, cache)
    # Keep long descriptions out of the public database and Git history.
    for job in fetched:
        job.pop("description", None)
        job.pop("experience_level", None)
        job.pop("discipline", None)
    changes = reconcile(db, fetched, succeeded, now, config)
    db["source_health"] = {"succeeded": len(succeeded), "total": len(config["sources"]),
                           "failed": [f"{s['type']}:{s['slug'].lower()}" for s in config["sources"]
                                      if f"{s['type']}:{s['slug'].lower()}" not in succeeded]}
    LOGGER.info("Matched %d unique jobs; %d new/reopened; %d stored total", len(fetched), len(changes), len(db["jobs"]))
    try:
        alert_jobs(session, db, config, notify)
    except (requests.RequestException, RuntimeError, ValueError) as exc:
        LOGGER.error("Telegram alert failed; unsent jobs will be retried next scan: %s", exc)
    finally:
        atomic_json(ROOT / "data" / "jobs.json", db)
        write_exports(db)
    LOGGER.info("Dashboard and CSV exported")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default=str(ROOT / "config.json"), help="Config file path")
    parser.add_argument("--no-notify", action="store_true", help="Refresh database without Telegram")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    with open(args.config, encoding="utf-8") as f:
        configuration = json.load(f)
    run(configuration, notify=not args.no_notify)
