"""Persistent per-source observations, stored with the public job database."""


def observe(db, key, timestamp, success, count=0, error=''):
    sources = db.setdefault('maintenance_health', {})
    previous = sources.get(key, {})
    sources[key] = {
        'last_attempt': timestamp,
        'last_success': timestamp if success else previous.get('last_success', ''),
        'consecutive_failures': 0 if success else previous.get('consecutive_failures', 0) + 1,
        'raw_count': count,
        'error': error,
    }


def candidates(db):
    return [{'source': key, **value} for key, value in sorted(db.get('maintenance_health', {}).items())
            if value.get('consecutive_failures', 0) >= 3]
