"""Readable, searchable Telegram batches with intact job entries."""
import re
import hashlib
from datetime import datetime, timedelta, timezone
from html import escape
from urllib.parse import urlsplit


def clean(value, limit):
    return re.sub(r'\s+', ' ', str(value or '')).strip()[:limit]


def units(text):
    return len(text.encode('utf-16-le')) // 2


FIELDS = (
    ("Economics", r"econom\w*"),
    ("Quant & markets", r"quant\w*|trading|trader|global markets|capital markets|derivatives"),
    ("Data science", r"data scien\w*|decision scien\w*"),
    ("Data engineering", r"data engineer\w*|data warehouse|etl"),
    ("Data analysis", r"data analys\w*|business intelligence|bi analyst"),
    ("AI & ML", r"ai|genai|ml|machine learning|artificial intelligence|deep learning|nlp|llm|computer vision|mlops"),
    ("Software engineering", r"software|swe|sde|developer|programmer|back[ -]?end|front[ -]?end|full[ -]?stack|android|ios"),
    ("Data analysis", r"analytics|data(?!\s+cent(?:er|re))"),
    ("Finance & banking", r"financ\w*|fintech|bank\w*|investment\w*|wealth|treasury|risk|credit|asset management"),
    ("Graduate programmes", r"talent|program(?:me)?|management associate"),
)

SGT = timezone(timedelta(hours=8))
ARCHIVE_FOOTER = ('\n\n<a href="https://github.com/Engulfy/jobtracker/blob/main/docs/jobs.csv">'
                  'Browse current &amp; past openings</a>')


def field(job):
    for label, pattern in FIELDS:
        if re.search(r"\b(?:" + pattern + r")\b", job.get("title", ""), re.I):
            return label
    return "Technology"


def display_company(job):
    company = clean(job.get("company") or "Other employers", 100)
    return {"TIKTOK": "TikTok", "BYTEDANCE": "ByteDance", "UBS AG": "UBS",
            "BARCLAYS BANK PLC": "Barclays", "Government Technology Agency": "GovTech",
            "Centre for Strategic Infocomm Technologies": "CSIT"}.get(company, company)


def available(job, now=None, recent=False):
    """Use the expiry instant where supplied, otherwise the Singapore closing day."""
    now = now or datetime.now(SGT)
    if job.get("status") != "Open":
        return False
    try:
        expiry = job.get("valid_through")
        if expiry:
            deadline = datetime.fromisoformat(expiry.replace("Z", "+00:00"))
            if deadline.tzinfo:
                if deadline <= now:
                    return False
            elif deadline.date() < now.astimezone(SGT).date():
                return False
        if recent:
            seen = datetime.fromisoformat((job.get("last_seen") or "").replace("Z", "+00:00"))
            if not seen.tzinfo or not timedelta(0) <= now - seen <= timedelta(days=3):
                return False
    except (ValueError, TypeError):
        return False
    return True


def employer_group(job):
    name = display_company(job).casefold()
    return "bytedance" if name in ("tiktok", "bytedance") else name


def closing_note(job, now):
    try:
        value = datetime.fromisoformat((job.get("valid_through") or "").replace("Z", "+00:00"))
    except ValueError:
        return ""
    day = value.astimezone(SGT).date() if value.tzinfo else value.date()
    days = (day - now.astimezone(SGT).date()).days
    if 0 <= days <= 3:
        return f"Closes {day:%d %b}"
    return ""


def daily_selection(jobs, now=None, limit=6, per_field=2, per_employer=1):
    """Rotate within eight points of each field's best role, preserving quality."""
    now = now or datetime.now(SGT)
    candidates = [j for j in jobs if available(j, now, recent=True)
                  and j.get("category") != "Internship" and j.get("title") and j.get("company")
                  and job_link(j).startswith("<a ")]
    if not candidates:
        return []
    # Do not fill a field with weak matches simply to occupy six slots.
    floor = max(18, max(j.get("score", 0) for j in candidates) - 18)
    fields = {}
    for job in sorted(candidates, key=lambda j: -j.get("score", 0)):
        if job.get("score", 0) >= floor:
            fields.setdefault(field(job), []).append(job)
    day = now.astimezone(SGT).date().isoformat()
    chosen, employers, urls = [], {}, set()
    # Hashing is stable across process restarts and changes once a day.
    def rotation(job):
        identity = job.get("uid") or job["url"]
        return hashlib.sha256((day + identity).encode()).hexdigest()
    for cap in range(1, per_field + 1):
        for sector, rows in fields.items():
            if len(chosen) >= limit:
                return chosen
            if sum(field(j) == sector for j in chosen) >= cap:
                continue
            usable = [j for j in rows if employers.get(employer_group(j), 0) < per_employer and j["url"] not in urls]
            if not usable:
                continue
            best = max(j.get("score", 0) for j in usable)
            pool = [j for j in usable if j.get("score", 0) >= best - 8]
            pool = [j for j in pool if units(render_sections("", {sector: {display_company(j): [j]}},
                                                           now, details=True)) <= 650]
            if not pool:
                continue
            job = min(pool, key=rotation)
            chosen.append(job)
            group = employer_group(job)
            employers[group] = employers.get(group, 0) + 1
            urls.add(job["url"])
    return chosen


def public_digest(jobs, now=None):
    now = now or datetime.now(SGT)
    selected = daily_selection(jobs, now)
    heading = f"⭐ <b>Daily shortlist</b> · {now.astimezone(SGT):%d %b}\nSingapore · Graduate &amp; entry-level"
    if not selected:
        return heading + "\n\nNo recent qualifying picks today.\n#Grad #DailyPicks"
    sections = {}
    for job in selected:
        sections.setdefault(field(job), {}).setdefault(display_company(job), []).append(job)
    message = render_sections(heading, sections, now, details=True)
    # URLs count towards our conservative raw-text budget as well as visible text.
    while sections and units(message) > 3600:
        sector = next(reversed(sections))
        companies = sections[sector]
        companies.pop(next(reversed(companies)))
        if not companies:
            del sections[sector]
        message = render_sections(heading, sections, now, details=True)
    return message + "\n\n#Grad #DailyPicks"


def attribution(job):
    if job.get("provider") == "Adzuna":
        return ' · <a href="https://www.adzuna.co.uk/">Adzuna</a>'
    if job.get("provider") == "Web discovery":
        return ' · <i>Web discovery · confirm availability</i>'
    return ""


def job_link(job, limit=220):
    title = clean(job.get("title"), limit + 1)
    if len(title) > limit:
        title = title[:limit - 1].rsplit(" ", 1)[0] + "…"
    title = escape(title, quote=False)
    url = str(job.get('url') or '').strip()
    try:
        parts = urlsplit(url)
        if parts.scheme in ('https', 'http') and parts.hostname and not re.search(r'\s', url):
            return f'<a href="{escape(url)}">{title}</a>'
    except ValueError:
        pass
    return title


def render_sections(heading, sections, now=None, details=False, show_field=True):
    now = now or datetime.now(SGT)
    parts = [heading]
    for sector, companies in sections.items():
        blocks = []
        for company, jobs in companies.items():
            lines = [f"<b>{escape(company, quote=False)}</b>"]
            for job in jobs:
                lines.append("• " + job_link(job, 220))
                notes = []
                if details:
                    years = job.get("minimum_years")
                    if years is not None:
                        notes.append("0 years accepted" if years == 0 else f"Min. {years:g} {'year' if years == 1 else 'years'}")
                    closing = closing_note(job, now)
                    if closing:
                        notes.append(closing)
                if job.get("event") == "Reopened" or job.get("reopened_at"):
                    notes.append("Reopened")
                location = clean(job.get("location"), 90)
                if location and not re.fullmatch(r"(?:(?:singapore|sg)[,; ]*)+", location, re.I):
                    notes.append(location)
                if job.get("bulletin_note"):
                    notes.append(job["bulletin_note"])
                if notes:
                    lines.append("<i>" + escape(" · ".join(notes), quote=False) + "</i>")
                if attribution(job):
                    lines.append(attribution(job).removeprefix(" · "))
            blocks.append("\n".join(lines))
        prefix = f"<i>{escape(sector.upper())}</i>\n" if show_field else ""
        parts.append(prefix + "\n\n".join(blocks))
    return "\n\n".join(parts)


def reference(job):
    identity = job.get("uid") or job.get("url") or ""
    return "J" + hashlib.sha256(identity.encode()).hexdigest()[:10].upper()


FIELD_TAGS = {
    "Data analysis": "#DataAnalyst", "Data science": "#DataScience",
    "Data engineering": "#DataEngineering", "Economics": "#Economics",
    "Finance & banking": "#Finance", "Software engineering": "#SoftwareEngineering",
    "AI & ML": "#AI", "Quant & markets": "#Quant",
    "Graduate programmes": "#GraduateProgrammes", "Technology": "#Technology",
}


def grouped_batches(items, limit=3500, *, daily=False, now=None, kind=None):
    """Each message contains one field and career stage, with complete job entries."""
    now = now or datetime.now(SGT)
    items = sorted(items, key=lambda pair: -pair[1].get("score", 0))
    batches, current = [], {}
    for event, job in items:
        category = "Intern" if job.get("category") == "Internship" else "Grad"
        sector = field(job)
        key = (category, sector)
        stage = "Internships" if category == "Intern" else "Graduate &amp; entry-level"
        label = (f"⏳ Closing soon · {now:%d %b}" if kind == "deadline" else
                 f"🔁 Worth another look · {now:%d %b}" if kind == "reminder" else
                 f"⭐ Daily picks · {now:%d %b}" if daily else "🆕 New openings")
        heading = f"<b>{escape(sector)}</b>\n{label} · Singapore\n{stage} · #{category} {FIELD_TAGS[sector]}"
        batch = current.get(key)
        while True:
            if batch is None:
                batch = dict(heading=heading, sections={}, events=[])
                batches.append(batch)
                current[key] = batch
            sections = batch["sections"]
            company = display_company(job)
            entries = sections.setdefault(sector, {}).setdefault(company, [])
            entries.append(job)
            body = render_sections(heading, sections, now, details=True, show_field=False)
            footer = ARCHIVE_FOOTER
            if len(batch["events"]) < 12 and units(body + footer) <= limit:
                batch["events"].append(event)
                break
            entries.pop()
            if not entries:
                del sections[sector][company]
            if not sections[sector]:
                del sections[sector]
            if not batch["events"]:
                raise ValueError("A job link exceeds the Telegram batch limit; alert remains pending")
            batch = None
    return [(b["events"], render_sections(b["heading"], b["sections"], now, details=True, show_field=False)
             + ARCHIVE_FOOTER)
            for b in batches]


def daily_batches(jobs, now=None):
    now = now or datetime.now(SGT)
    selected = daily_selection(jobs, now, limit=18, per_field=3, per_employer=2)
    # No employer family gets more than two of a field's three slots.
    counts, picks = {}, []
    for job in selected:
        key = field(job), employer_group(job)
        if counts.get(key, 0) < 2:
            counts[key] = counts.get(key, 0) + 1
            picks.append(dict(job, bulletin_note=age_note(job, now)))
    if not picks:
        return [([], public_digest([], now) + ARCHIVE_FOOTER)]
    return grouped_batches([(j["uid"], j) for j in picks], daily=True, now=now)


def daily_messages(jobs, now=None):
    return [text for _, text in daily_batches(jobs, now)]


def age_note(job, now):
    try:
        age = max(0, (now - datetime.fromisoformat(job.get("first_seen") or "")).days)
    except (ValueError, TypeError):
        return "Still open · Recently checked"
    return "Newly found" if age == 0 else f"Still open · First found {age} day{'s' if age != 1 else ''} ago"
