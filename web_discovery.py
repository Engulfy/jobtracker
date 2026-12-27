"""Bounded, daily public-web discovery. Search snippets never establish job facts."""
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from html import unescape
from html.parser import HTMLParser
from itertools import zip_longest
import ipaddress
import json
import os
import re
import socket
import time
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit, urlunsplit
import xml.etree.ElementTree as ET

import requests

UTC = timezone.utc
MAX_BYTES = 2 * 1024 * 1024
TRACKING = re.compile(r"^(?:utm_|gclid$|fbclid$|msclkid$)", re.I)
JOB_WORDS = re.compile(
    r"\b(?:interns?|internships?|graduates?|graduating|grads?|new[ -]grad|junior|early.careers?|"
    r"entry.level|apprentice(?:ship)?|trainee|(?:summer|full.time|off.cycle) analyst|"
    r"(?:talent|analyst|management|technology) (?:development )?program(?:me)?|"
    r"no (?:prior )?experience|[012]\s*(?:[-–—]|to)\s*\d+\s*(?:yrs?|years?|yoe))\b", re.I)
# A specific role can have its experience requirement only on the detail page.
ROLE_WORDS = re.compile(
    r"\b(?:swe|sde|software engineer|data (?:analyst|scientist|engineer)|(?:ai|ml|machine learning) engineer|"
    r"economist|(?:investment banking|finance|financial|quantitative|business intelligence) analyst)\b", re.I)
SG = re.compile(r"\bsingapore\b|\bsg\b", re.I)


def canonical_url(url):
    parts = urlsplit(unescape(url))
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username or parts.password:
        raise ValueError("Not a public web URL")
    if parts.port not in (None, 80, 443):
        raise ValueError("Unsupported port")
    query = [(k, v) for k, values in parse_qs(parts.query, keep_blank_values=True).items()
             if not TRACKING.search(k) for v in values]
    host = parts.hostname.lower()
    if ":" in host:
        host = f"[{host}]"
    if parts.port and parts.port != (443 if parts.scheme == "https" else 80):
        host += f":{parts.port}"
    return urlunsplit((parts.scheme, host, parts.path or "/", urlencode(sorted(query)), ""))


def public_url(url):
    """Reject loopback/private targets, including redirects discovered on public pages."""
    url = canonical_url(url)
    host = urlsplit(url).hostname
    addresses = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    if not addresses or any(not ipaddress.ip_address(a[4][0]).is_global for a in addresses):
        raise ValueError("Non-public destination")
    return url


def fetch(session, url, headers=None):
    # Do not follow redirects until the new destination has passed validation.
    original_origin = (urlsplit(url).scheme, urlsplit(url).netloc)
    deadline = time.monotonic() + 30
    for _ in range(6):
        url = public_url(url)
        request_headers = headers if (urlsplit(url).scheme, urlsplit(url).netloc) == original_origin else {}
        with session.get(url, headers=request_headers or {}, timeout=15, allow_redirects=False, stream=True) as response:
            if response.status_code in (301, 302, 303, 307, 308):
                location = response.headers.get("Location")
                if not location:
                    raise ValueError("Redirect without location")
                url = urljoin(url, location)
                continue
            response.raise_for_status()
            data = bytearray()
            for chunk in response.iter_content(32768):
                if time.monotonic() > deadline:
                    raise ValueError("Page exceeded time limit")
                data.extend(chunk)
                if len(data) > MAX_BYTES:
                    raise ValueError("Page exceeds download limit")
            try:
                decoded = data.decode(response.encoding or "utf-8", errors="replace")
            except LookupError:
                decoded = data.decode("utf-8", errors="replace")
            return url, decoded
    raise ValueError("Too many redirects")


class Page(HTMLParser):
    def __init__(self):
        super().__init__()
        self.scripts, self.links, self.text = [], [], []
        self.script = None
        self.hidden = 0
        self.anchor = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag in ("script", "style"):
            self.hidden += 1
        if tag == "script" and attrs.get("type", "").lower().split(";")[0] == "application/ld+json":
            self.script = []
        if tag == "a":
            self.anchor = [attrs.get("href", ""), []]

    def handle_data(self, data):
        if self.script is not None:
            self.script.append(data)
        if not self.hidden:
            self.text.append(data)
            if self.anchor:
                self.anchor[1].append(data)

    def handle_endtag(self, tag):
        if tag == "script" and self.script is not None:
            self.scripts.append("".join(self.script))
            self.script = None
        if tag in ("script", "style"):
            self.hidden = max(0, self.hidden - 1)
        if tag == "a" and self.anchor:
            self.links.append((self.anchor[0], " ".join(self.anchor[1])))
            self.anchor = None


def relevant(result):
    title = result["title"]
    return bool(JOB_WORDS.search(title + " " + result.get("snippet", "")) or ROLE_WORDS.search(title))


def search(session, query, provider):
    if provider == "brave":
        key = os.getenv("BRAVE_SEARCH_API_KEY", "")
        if not key:
            raise ValueError("BRAVE_SEARCH_API_KEY missing")
        _, raw = fetch(session, "https://api.search.brave.com/res/v1/web/search?" +
                       urlencode({"q": query, "count": 20, "country": "SG"}),
                       {"Accept": "application/json", "X-Subscription-Token": key})
        payload = json.loads(raw)
        if not isinstance(payload, dict) or not isinstance(payload.get("web"), dict) or not isinstance(payload["web"].get("results"), list):
            raise ValueError("Invalid Brave search response")
        return [{"url": r["url"], "title": r.get("title", ""), "snippet": r.get("description", "")}
                for r in payload["web"]["results"]]
    if provider == "bing":
        _, raw = fetch(session, "https://www.bing.com/search?" + urlencode({"q": query, "format": "rss"}))
        root = ET.fromstring(raw)
        if root.tag != "rss" or root.find("channel") is None:
            raise ValueError("Search did not return RSS")
        return [{"url": item.findtext("link", ""), "title": item.findtext("title", ""),
                 "snippet": item.findtext("description", "")} for item in root.findall("./channel/item")]
    if provider != "duckduckgo":
        raise ValueError("Unknown web search provider")
    _, raw = fetch(session, "https://html.duckduckgo.com/html/?" + urlencode({"q": query}))
    if re.search(r"anomaly|challenge-form|captcha", raw, re.I):
        raise ValueError("Search blocked by a bot challenge")
    page = Page()
    page.feed(raw)
    results = []
    for href, title in page.links:
        if not href:
            continue
        parts = urlsplit(urljoin("https://duckduckgo.com", href))
        target = parse_qs(parts.query).get("uddg", [""])[0]
        if not target and parts.scheme in ("http", "https") and parts.hostname and not (
                parts.hostname == "duckduckgo.com" or parts.hostname.endswith(".duckduckgo.com")):
            target = parts.geturl()
        if target and title.strip():
            results.append({"url": target, "title": title, "snippet": ""})
    if not results and "No results" not in raw:
        raise ValueError("Unrecognized search response")
    return results


def search_query(session, query, provider):
    providers = ("duckduckgo", "bing") if provider == "auto" else (provider,)
    errors = []
    for name in providers:
        try:
            results = search(session, query, name)
            useful = [r for r in results if relevant(r)]
            if results and not useful:
                raise ValueError("Search returned no early-career results")
            return useful, name
        except (requests.RequestException, ValueError, KeyError, TypeError, ET.ParseError, OSError):
            # Never persist exception strings: request errors can contain credentials.
            errors.append(name)
    raise ValueError("Search unavailable or irrelevant: " + ", ".join(errors))


def objects(value):
    if isinstance(value, list):
        for item in value:
            yield from objects(item)
    elif isinstance(value, dict):
        types = value.get("@type", [])
        if isinstance(types, str):
            types = [types.rsplit("/", 1)[-1]]
        if any(isinstance(t, str) and t.rsplit("/", 1)[-1] == "JobPosting" for t in types):
            yield value
        for item in value.values():
            if isinstance(item, (dict, list)):
                yield from objects(item)


def text(value):
    if isinstance(value, list):
        return " ".join(text(item) for item in value)
    if isinstance(value, dict):
        return text(value.get("name") or value.get("value") or "")
    return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", str(value or "")))).strip()


def date(value):
    try:
        result = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return result.replace(tzinfo=UTC) if result.tzinfo is None else result.astimezone(UTC)
    except (ValueError, TypeError):
        return None


def parse_postings(raw, url, now):
    """Require page-level JobPosting evidence; never infer facts from search snippets."""
    page = Page()
    page.feed(raw)
    visible = " ".join(page.text)
    if re.search(r"(?:this (?:job|position|vacancy) (?:is |has been )?(?:closed|filled|expired|no longer available)|"
                 r"no longer accepting applications|job (?:has expired|not found))", visible, re.I):
        return [], "closed"
    postings = []
    for script in page.scripts:
        try:
            postings.extend(objects(json.loads(script)))
        except (ValueError, RecursionError):
            continue
    # Search/category pages are not evidence that a particular requisition is open.
    if len(postings) != 1:
        return [], "No single JobPosting on page; manual review required"
    posting = postings[0]
    deadline = date(posting.get("validThrough"))
    if deadline and deadline <= now:
        return [], "closed"
    if posting.get("validThrough") and deadline is None:
        return [], "Unparseable expiry; manual review required"
    posted = date(posting.get("datePosted"))
    if posted and posted > now + timedelta(days=1):
        return [], "Future posting date; manual review required"
    organization = posting.get("hiringOrganization", {})
    company = text(organization)
    locations = posting.get("jobLocation", [])
    if not isinstance(locations, list):
        locations = [locations]
    location_parts = []
    for place in locations:
        address = place.get("address", {}) if isinstance(place, dict) else {}
        if isinstance(address, dict):
            location_parts.extend(text(address.get(k)) for k in ("addressLocality", "addressRegion", "addressCountry"))
        elif isinstance(address, str):
            location_parts.append(address)
    if posting.get("jobLocationType") == "TELECOMMUTE":
        location_parts.append(text(posting.get("applicantLocationRequirements", [])))
    location = ", ".join(dict.fromkeys(p for p in location_parts if p))
    if SG.search(location):
        location = re.sub(r"\bSG\b", "Singapore", location)
    title, description = text(posting.get("title")), text(posting.get("description"))
    if not all((company, title, description, location)):
        return [], "Missing job facts; manual review required"
    requirements = posting.get("experienceRequirements")
    if isinstance(requirements, dict):
        months = requirements.get("monthsOfExperience")
        level = text(requirements.get("description"))
    else:
        months, level = None, text(requirements)
    description = " ".join(filter(None, (description, text(posting.get("qualifications")), level)))
    canonical = canonical_url(url)
    row = dict(uid="web:" + sha256(canonical.encode()).hexdigest()[:24], source="web",
               provider="Web discovery", title=title, company=company, location=location,
               description=description, url=canonical, posted_at=posted.isoformat() if posted else "",
               updated_at="", employment_type=text(posting.get("employmentType")),
               minimum_years=int(months) / 12 if str(months).isdigit() else None,
               verification="Public page JobPosting checked; employer availability not guaranteed",
               verified_at=now.isoformat(), valid_through=deadline.isoformat() if deadline else "")
    return [row], "checked"


def discover(session, config, db, timestamp, eligible):
    """Run once per interval; recheck old web listings independently of search ranking."""
    options = config.get("web_discovery", {})
    state = db.setdefault("web_discovery", {})
    if not options.get("enabled", False):
        state["status"] = "disabled"
        return []
    now = date(timestamp)
    previous = date(state.get("last_attempt"))
    interval = max(1, float(options.get("interval_hours", 24)))
    if previous and now - previous < timedelta(hours=interval):
        return []
    state.update(last_attempt=timestamp, status="running", failed_queries=[], checked_pages=0,
                 page_failures=0, matched=0, uncertain=[], providers_used=[])
    all_queries = list(dict.fromkeys(options.get("queries", [])))
    cursor = int(state.get("query_cursor", 0)) % max(1, len(all_queries))
    priority = list(dict.fromkeys(options.get("daily_queries", [])))[:10]
    # Rotate the search field daily for each board without displacing employer searches.
    topics = options.get("board_queries", [])
    boards = options.get("job_boards", [])[:6]
    board_queries = []
    if topics and boards:
        start = int(state.get("board_cursor", 0))
        board_queries = [f"site:{board} Singapore {topics[(start + i) % len(topics)]}"
                         for i, board in enumerate(boards)]
        state["board_cursor"] = (start + 1) % len(topics)
    queries = board_queries + priority + (all_queries[cursor:] + all_queries[:cursor])[:24]
    limit = min(120, max(1, int(options.get("max_pages", 80))))
    deadline = time.monotonic() + min(600, max(15, float(options.get("max_seconds", 300))))
    search_deadline = time.monotonic() + max(5, (deadline - time.monotonic()) / 2)
    candidates = {}
    existing = sorted((j for j in db["jobs"].values() if j.get("source") == "web" and j.get("status") != "Closed"),
                      key=lambda j: (j.get("verified_at", ""), j["uid"]))
    # Reserve half the budget for previously found pages so jobs are not lost when
    # search rankings change. Remaining listings rotate by last verification time.
    for job in existing[:max(1, limit // 2)]:
        candidates[job["url"]] = {"url": job["url"], "title": job["title"]}
    for result in state.pop("pending", []):
        candidates.setdefault(result["url"], result)
    completed = 0
    discovered = {}
    for query in queries:
        if time.monotonic() >= search_deadline:
            state["failed_queries"].append(query)
            continue
        # Rotate even failed attempts so a blocked query cannot starve the rest.
        if query in all_queries:
            state["query_cursor"] = (all_queries.index(query) + 1) % len(all_queries)
        try:
            results, provider = search_query(session, query, options.get("provider", "auto"))
            completed += 1
            if provider not in state["providers_used"]:
                state["providers_used"].append(provider)
            for result in results:
                try:
                    url = canonical_url(result["url"])
                    discovered.setdefault(url, {"url": url, "title": result["title"][:300]})
                except ValueError:
                    continue
        except (ValueError, requests.RequestException):
            state["failed_queries"].append(query)
        time.sleep(0.25)
    # Interleave the deferred queue with fresh results so old links cannot starve discovery.
    fresh_links = (item for url, item in discovered.items() if url not in candidates)
    links = zip_longest(candidates.values(), fresh_links)
    ordered = (item for pair in links for item in pair if item is not None)
    rows, pending = [], []
    for result in ordered:
        url = result["url"]
        if state["checked_pages"] >= limit or time.monotonic() >= deadline:
            pending.append(result)
            continue
        state["checked_pages"] += 1
        old = next((j for j in existing if j["url"] == url), None)
        try:
            final_url, raw = fetch(session, url)
            found, reason = parse_postings(raw, final_url, now)
            if reason == "closed":
                if old:
                    old.update(status="Closed", closed_at=timestamp)
                continue
            for row in found:
                if eligible(row):
                    if old:
                        row["uid"] = old["uid"]
                    rows.append(row)
            if not found and len(state["uncertain"]) < 50:
                state["uncertain"].append({**result, "reason": reason})
        except requests.HTTPError as exc:
            if old and exc.response is not None and exc.response.status_code in (404, 410):
                old.update(status="Closed", closed_at=timestamp)
            else:
                state["page_failures"] += 1
                if len(state["uncertain"]) < 50:
                    state["uncertain"].append({**result, "reason": "Page unavailable; manual review required"})
        except (requests.RequestException, ValueError, OSError, RecursionError):
            state["page_failures"] += 1
            if len(state["uncertain"]) < 50:
                state["uncertain"].append({**result, "reason": "Page could not be checked; manual review required"})
        time.sleep(0.25)
    state.update(pending=pending[:250], matched=len(rows), queries_succeeded=completed, queries_total=len(queries))
    state["status"] = "ok" if queries and not state["failed_queries"] and not state["page_failures"] else "degraded"
    if completed:
        state["last_success"] = timestamp
    return rows
