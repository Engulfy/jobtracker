"""Bounded live research. Only deterministic page checks can verify a candidate."""
from datetime import datetime, timezone
import time

import requests
import web_discovery as web


class Research:
    def __init__(self, config, eligible, clock=time.monotonic):
        self.provider = config.get('web_discovery', {}).get('provider', 'auto')
        self.eligible, self.clock = eligible, clock
        self.deadline = clock() + 120
        self.searches = self.pages = 0
        self.candidates, self.verified = {}, {}
        self.session = requests.Session()
        self.session.headers['User-Agent'] = 'SGTechEarlyCareerTracker/1.0'

    def close(self):
        self.session.close()

    def check_budget(self):
        if self.clock() >= self.deadline:
            raise ValueError('Research time budget reached')

    def search_web(self, query):
        self.check_budget()
        if not isinstance(query, str) or not 1 <= len(query.strip()) <= 300:
            raise ValueError('Provide a query of 1-300 characters')
        if self.searches >= 5:
            raise ValueError('Research search budget reached')
        self.searches += 1
        try:
            results, provider = web.search_query(self.session, query, self.provider)
        except (ValueError, OSError, requests.RequestException):
            return {'error': 'Search unavailable; no conclusion about job availability'}
        output = []
        for result in results[:10]:
            try:
                url = web.canonical_url(result['url'])
            except ValueError:
                continue
            self.candidates.setdefault(url, {'url': url, 'title': result['title'][:300],
                                             'status': 'unverified'})
            output.append(self.candidates[url])
        return {'provider': provider, 'results': output}

    def verify_candidate(self, url):
        self.check_budget()
        url = web.canonical_url(url)
        if url not in self.candidates:
            raise ValueError('Use an exact URL returned by search_web')
        if self.pages >= 10:
            raise ValueError('Research page budget reached')
        self.pages += 1
        try:
            final, raw = web.fetch(self.session, url)
            rows, reason = web.parse_postings(raw, final, datetime.now(timezone.utc))
        except (ValueError, OSError, requests.RequestException, RecursionError):
            reason, rows = 'Page unavailable; manual review required', []
        accepted = [row for row in rows if self.eligible(row)]
        if accepted:
            row = accepted[0]
            self.verified[row['uid']] = row
            result = {k: row[k] for k in ('uid', 'title', 'company', 'location', 'url', 'verification')}
            result['status'] = 'public page verified; employer availability not guaranteed'
        else:
            result = {'url': url, 'status': 'unverified' if not rows else 'ineligible', 'reason': reason}
        self.candidates[url].update(result)
        return result

    def report(self):
        # Evidence comes from tools, not the model's final prose.
        lines = [f'Live research: {self.searches} searches, {self.pages} page checks.',
                 'Verified eligible public pages (confirm availability before applying):']
        for job in self.verified.values():
            lines.append(f"{job['title']} — {job['company']}\n{job['url']}")
        if not self.verified:
            lines.append('None verified in this bounded search.')
        uncertain = [r for r in self.candidates.values() if r['status'] == 'unverified']
        if uncertain:
            lines.append('Unverified leads — not confirmed openings:')
            lines.extend(f"{r['title']}\n{r['url']}" for r in uncertain[:10])
        return '\n\n'.join(lines)
