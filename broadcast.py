"""Public channel reminder selection and subscriber-independent delivery policy."""
from datetime import datetime, timedelta

from alert_format import available, SGT, field, employer_group


def event(job):
    return job["uid"] + "|" + (job.get("reopened_at") or job.get("first_seen") or "")


def due_reminders(jobs, history, now):
    """Only previously shared, strong roles with fresh open evidence can be reminded."""
    fresh = [j for j in jobs if available(j, now, recent=True) and j.get("category") != "Internship"]
    floor = max(18, max((j.get("score", 0) for j in fresh), default=0) - 18)
    selected = [j for j in fresh if j.get("score", 0) >= floor]
    due = []
    for job in selected:
        key = event(job)
        receipt = history.get(key)
        if not receipt or not available(job, now, recent=True):
            continue
        first = receipt.get("first_sent") or receipt.get("monitoring_since", now.timestamp())
        age = (now.timestamp() - first) / 86400
        # A date-only deadline means the end of that day in Singapore.
        deadline = job.get("valid_through")
        if deadline:
            try:
                end = datetime.fromisoformat(deadline.replace("Z", "+00:00"))
                if end.tzinfo is None:
                    end = datetime.combine(end.date() + timedelta(days=1), datetime.min.time(), SGT)
                hours = (end - now).total_seconds() / 3600
                reminder = "deadline:" + deadline
                if (0 < hours <= 48 and reminder not in receipt.get("reminders", [])
                        and now.timestamp() - receipt.get("last_promoted", 0) >= 12 * 3600):
                    due.append((key, reminder, dict(job, bulletin_note="Closing within 48 hours")))
                    continue
            except ValueError:
                pass
        for day in (7, 3):
            stage = f"day{day}"
            if age >= day and stage not in receipt.get("reminders", []):
                # If both stages were missed, send only the latest one.
                if any(r.startswith("day") and int(r[3:]) >= day for r in receipt.get("reminders", [])):
                    continue
                last = receipt.get("last_promoted", first)
                if now.timestamp() - last >= 2 * 86400:
                    due.append((key, stage, dict(job, bulletin_note=(f"Still open · First shared {int(age)} days ago"
                                                        if receipt.get("first_sent") else "Still open · Previously shared"))))
                break
    # Urgent reminders are sent before ordinary resurfacing.
    ordered = sorted(due, key=lambda row: (not row[1].startswith("deadline:"), -row[2].get("score", 0)))
    picks, employers, fields = [], {}, {}
    for row in ordered:
        company, sector = employer_group(row[2]), field(row[2])
        if employers.get(company, 0) >= 2 or fields.get(sector, 0) >= 4:
            continue
        picks.append(row)
        employers[company] = employers.get(company, 0) + 1
        fields[sector] = fields.get(sector, 0) + 1
        if len(picks) == 12:
            break
    return picks


def record(history, job, timestamp, reminder=None):
    key = event(job)
    entry = history.setdefault(key, {"first_sent": timestamp, "reminders": []})
    entry["last_promoted"] = timestamp
    if reminder and reminder not in entry["reminders"]:
        entry["reminders"].append(reminder)


def daily_due(timestamp, previous, pending=False):
    now = datetime.fromtimestamp(timestamp, SGT)
    last = datetime.fromtimestamp(previous, SGT)
    return pending or (now.hour >= 9 and last.date() < now.date())
