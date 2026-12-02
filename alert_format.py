"""Readable, searchable Telegram batches with intact job entries."""
import re


def clean(value, limit):
    return re.sub(r'\s+', ' ', str(value or '')).strip()[:limit]


def units(text):
    return len(text.encode('utf-16-le')) // 2


def grouped_batches(items, limit=1700):
    """Return (delivery IDs, plain text) batches; never mix role categories."""
    groups = {}
    for event, job in items:
        category = 'Intern' if job.get('category') == 'Internship' else 'Grad'
        groups.setdefault(category, []).append((event, job))
    batches = []
    for category in ('Intern', 'Grad'):
        rows = groups.get(category, [])
        rows.sort(key=lambda item: (str(item[1].get('company', '')).casefold(),
                                    str(item[1].get('title', '')).casefold(), str(item[0])))
        heading = ('INTERNSHIPS\n#Intern' if category == 'Intern'
                   else 'GRADUATE / ENTRY-LEVEL ROLES\n#Grad')
        text, events, company = heading, [], None
        for event, job in rows:
            name = clean(job.get('company') or 'Other employers', 100)
            title = clean(job.get('title'), 220)
            reopened = ' [Reopened]' if job.get('event') == 'Reopened' or job.get('reopened_at') else ''
            entry = f"• {title}{reopened}\n{str(job.get('url') or '').strip()}"
            location = clean(job.get('location'), 100)
            if location and location.lower() not in ('singapore', 'sg'):
                entry += '\nLocation: ' + location
            if job.get('provider') == 'Adzuna':
                entry += '\nSource: Adzuna — https://www.adzuna.co.uk/'
            elif job.get('provider') == 'Web discovery':
                entry += '\nWeb discovery — confirm availability on the listing.'
            addition = ('\n\n' + name + '\n' if name != company else '\n\n') + entry
            if units(text + addition) > limit and events:
                batches.append((events, text))
                text, events = heading, []
                addition = '\n\n' + name + '\n' + entry
            if units(text + addition) > limit:
                raise ValueError('A job link exceeds the Telegram batch limit; alert remains pending')
            text += addition
            events.append(event)
            company = name
        if events:
            batches.append((events, text))
    return batches
