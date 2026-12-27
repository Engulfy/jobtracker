"""Readable, searchable Telegram batches with intact job entries."""
import re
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


def public_digest(jobs, now=None):
    """Choose up to six recent, currently open graduate roles from ranked listings."""
    now = now or datetime.now(SGT)
    active = [j for j in jobs if j.get("status") == "Open"]
    interns = sum(j.get("category") == "Internship" for j in active)
    employers = len({display_company(j).casefold() for j in active if j.get("company")})
    employer_label = "employer" if employers == 1 else "employers"
    heading = ("🇸🇬 <b>Singapore · Daily picks</b>\n"
               f"{len(active) - interns} #Grad  ·  {interns} #Intern  ·  {employers} {employer_label}")
    picks, companies, links = {}, set(), set()
    # Give different fields the first six slots, then fill gaps with a second pick.
    for per_field in (1, 2):
        if len(companies) == 6:
            break
        for job in active:
            if job.get("category") == "Internship" or not job.get("title") or not job.get("company"):
                continue
            try:
                seen = datetime.fromisoformat(job.get("last_seen") or "")
                if not seen.tzinfo or now - seen > timedelta(days=3):
                    continue
            except ValueError:
                continue
            expiry = job.get("valid_through")
            closing = ""
            if expiry:
                try:
                    deadline = datetime.fromisoformat(expiry)
                except ValueError:
                    continue
                if deadline.tzinfo and deadline <= now:
                    continue
                day = deadline.astimezone(SGT).date() if deadline.tzinfo else deadline.date()
                days_left = (day - now.astimezone(SGT).date()).days
                if days_left < 0:
                    continue
                if days_left <= 3:
                    closing = f" · <b>by {day:%d %b}</b>"
            company = display_company(job).casefold()
            sector = field(job)
            link = job_link(job, 78)
            if (company in companies or job.get("url") in links or not link.startswith("<a ")
                    or len(picks.get(sector, [])) >= per_field):
                continue
            row = f'{escape(display_company(job), quote=False)} · {link}{closing}{attribution(job)}'
            if units(row) > 490:
                continue
            picks.setdefault(sector, []).append(row)
            companies.add(company)
            links.add(job["url"])
            if len(companies) == 6:
                break
    return heading + "".join(f"\n\n<b>{escape(label)}</b>\n" + "\n".join(rows)
                             for label, rows in picks.items())


def attribution(job):
    if job.get("provider") == "Adzuna":
        return ' · <a href="https://www.adzuna.co.uk/">Adzuna</a>'
    if job.get("provider") == "Web discovery":
        return ' · <i>Web discovery · confirm availability</i>'
    return ""


def job_link(job, limit=220):
    title = clean(job.get("title"), limit + 1)
    title = escape(title[:limit - 1] + "…" if len(title) > limit else title, quote=False)
    url = str(job.get('url') or '').strip()
    try:
        parts = urlsplit(url)
        if parts.scheme in ('https', 'http') and parts.hostname and not re.search(r'\s', url):
            return f'<a href="{escape(url)}">{title}</a>'
    except ValueError:
        pass
    return title


def grouped_batches(items, limit=1700):
    """Build complete Telegram HTML messages and their delivery IDs."""
    # Select the highest-ranked jobs first. Group only within a message so that
    # alphabetical sorting cannot move a top job behind the delivery cap.
    items = sorted(items, key=lambda pair: -pair[1].get("score", 0))
    batches, current = [], {}
    for event, job in items:
        category = "Intern" if job.get("category") == "Internship" else "Grad"
        heading = ("🌱 <b>Internships</b> · 🇸🇬 #Intern" if category == "Intern"
                   else "🎓 <b>Graduate &amp; entry-level</b> · 🇸🇬 #Grad")
        sector = field(job)
        name = escape(display_company(job), quote=False)
        entry = job_link(job)
        if job.get("event") == "Reopened" or job.get("reopened_at"):
            entry += " · <i>Reopened</i>"
        location = clean(job.get("location"), 100)
        if location and not re.fullmatch(r"(?:(?:singapore|sg)[,; ]*)+", location, re.I):
            entry += " · <i>" + escape(location, quote=False) + "</i>"
        entry += attribution(job)
        # Fill one message per category at a time, keeping company and field headings intact.
        batch = current.get(category)
        for _ in range(2):
            if batch is None:
                batch = dict(sections={}, events=[], size=units(heading), heading=heading)
                batches.append(batch)
                current[category] = batch
            sections = batch["sections"]
            prefix = "" if sector in sections else f"\n\n<b>{escape(sector)}</b>"
            company = "   ↳ " if name in sections.get(sector, {}) else f"{name} · "
            extra = units(prefix + "\n" + company + entry)
            if len(batch["events"]) < 8 and batch["size"] + extra <= limit:
                sections.setdefault(sector, {}).setdefault(name, []).append(entry)
                batch["size"] += extra
                batch["events"].append(event)
                break
            if not batch["events"]:
                raise ValueError("A job link exceeds the Telegram batch limit; alert remains pending")
            batch = None
    output = []
    for batch in batches:
        text = batch["heading"]
        for sector, companies in batch["sections"].items():
            text += f"\n\n<b>{escape(sector)}</b>"
            for name, entries in companies.items():
                text += f"\n{name} · " + "\n   ↳ ".join(entries)
        output.append((batch["events"], text))
    return output
