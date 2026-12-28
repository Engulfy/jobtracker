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
    ("Quant & markets", r"quant\w*|trading|trader|global markets|capital markets|derivatives"),
    ("Economics", r"econom\w*"),
    ("AI & ML", r"ai|genai|ml|machine learning|artificial intelligence|deep learning|nlp|llm|computer vision|mlops"),
    ("Software", r"software|swe|sde|developer|programmer|back[ -]?end|front[ -]?end|full[ -]?stack|android|ios"),
    ("Data & analytics", r"data (?!cent(?:er|re))\w+|analytics|business intelligence|bi analyst"),
    ("Finance & banking", r"financ\w*|fintech|bank\w*|investment\w*|wealth|treasury|risk|credit|asset management"),
    ("Graduate programmes", r"talent|program(?:me)?|management associate"),
)
SGT = timezone(timedelta(hours=8))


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


def daily_selection(jobs, now=None):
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
    chosen, employers, urls = [], set(), set()
    # Hashing is stable across process restarts and changes once a day.
    def rotation(job):
        identity = job.get("uid") or job["url"]
        return hashlib.sha256((day + identity).encode()).hexdigest()
    for cap in (1, 2):
        for sector, rows in fields.items():
            if len(chosen) >= 6:
                return chosen
            if sum(field(j) == sector for j in chosen) >= cap:
                continue
            usable = [j for j in rows if employer_group(j) not in employers and j["url"] not in urls]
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
            employers.add(employer_group(job))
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


def render_sections(heading, sections, now=None, details=False):
    now = now or datetime.now(SGT)
    parts = [heading]
    for sector, companies in sections.items():
        blocks = []
        for company, jobs in companies.items():
            lines = [f"<b>{escape(company, quote=False)}</b>"]
            for job in jobs:
                lines.append("• " + job_link(job, 90 if details else 140))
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
                if notes:
                    lines.append("<i>" + escape(" · ".join(notes), quote=False) + "</i>")
                if attribution(job):
                    lines.append(attribution(job).removeprefix(" · "))
            blocks.append("\n".join(lines))
        parts.append(f"<i>{escape(sector.upper())}</i>\n" + "\n\n".join(blocks))
    return "\n\n".join(parts)


def grouped_batches(items, limit=1700):
    """Preserve ranked delivery order and never split a job across messages."""
    items = sorted(items, key=lambda pair: -pair[1].get("score", 0))
    batches, current = [], {}
    for event, job in items:
        category = "Intern" if job.get("category") == "Internship" else "Grad"
        heading = ("🌱 <b>Internship openings</b>\nSingapore · #Intern" if category == "Intern"
                   else "🎓 <b>Graduate openings</b>\nSingapore · #Grad")
        batch = current.get(category)
        while True:
            if batch is None:
                batch = dict(heading=heading, sections={}, events=[])
                batches.append(batch)
                current[category] = batch
            sections = batch["sections"]
            sector, company = field(job), display_company(job)
            entries = sections.setdefault(sector, {}).setdefault(company, [])
            entries.append(job)
            body = render_sections(heading, sections)
            if len(batch["events"]) < 8 and units(body) <= limit:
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
    return [(batch["events"], render_sections(batch["heading"], batch["sections"])) for batch in batches]
