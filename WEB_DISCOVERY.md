# Daily web discovery

The scanner runs a public web search at the first scan at least 24 hours after the
last attempt. Employer boards and MyCareersFuture searches run on each full scan.

## Search and verification

Each pass also tries five targeted searches on LinkedIn, Indeed, Glassdoor,
JobStreet and Careers@Gov. The field changes daily on each board. A blocked page
or an unverified snippet cannot trigger a notification. Careers@Gov has a separate
direct source, independent of search engine coverage.

The ten daily queries in config.json target JPMorgan, Meta, Apple, Netflix,
Anthropic, Amazon, Google, talent programmes, fresh graduates and experience
ranges. Up to 24 additional searches rotate each day across disciplines, job
boards and employer sites. Links with specific job titles can reach verification
even when the search result omits seniority. The job page must still provide
evidence of eligibility, including any structured experience requirements.

The default `auto` provider tries public DuckDuckGo HTML search, then Bing RSS
when DuckDuckGo is blocked or returns unusable results. These endpoints are best
effort and have no availability guarantee. Live development checks encountered a
DuckDuckGo bot challenge and irrelevant Bing RSS results; neither was treated as
a successful job search. Captchas, login pages and access controls are not bypassed.

Search snippets are used only to discover candidate links. Each candidate page is
fetched and checked for a single Schema.org `JobPosting` with a title, description,
employer and location. The existing Singapore, technical-title and early-career
rules then apply. Expired postings, explicit closure notices, and future posting
dates are rejected. Search/category pages, missing job facts and pages requiring
JavaScript are listed for manual review, not automatically announced as openings.

Page checks establish what the public page says, not a guarantee that the employer
is still hiring. Web alerts and dashboard entries say this explicitly. Missing
expiry dates are allowed; stale markup can still slip through. See the
[Schema.org definition](https://schema.org/JobPosting) and
[Google's JobPosting guidance](https://developers.google.com/search/docs/appearance/structured-data/job-posting).

## Delivery and lifecycle

Qualifying web roles use the normal database and Telegram alert queue. Tracking
parameters/fragments are removed before assigning stable URL-based IDs. Direct
employer feeds take precedence over matching web results. Reopened listings alert
again. The scanner interleaves new candidates with deferred results and previously
found web roles, ordered by oldest verification time. A page disappearing from
search does not close it. Explicit expiry/closure or HTTP 404/410 on recheck closes
a known web role. After 14 days without a successful qualifying check, a role
becomes `Unverified` and is excluded from open-role alerts.

Defaults limit discovery to 110 page checks and approximately five minutes per pass,
with half the time reserved for checking pages. Requests have time and download
limits; redirects are checked before following them. No automatic request retries
are used. Deferred pages are retained for subsequent daily passes (up to 250).
Queries are capped at 39 per pass. Network requests already in progress may finish
after the time budget. Search engines return limited result windows, so coverage
is always incomplete.

## Monitoring

- `/digest`: web search status, last attempt, successful query counts, page failures
  and deferred/review counts, alongside normal employer feed health.
- `/discoveries`: up to 50 explicitly unverified results from the latest pass, with
  source links and review reasons. These are not confirmed vacancies.
- `docs/web-discovery.json`: the same public diagnostics and pending links, also
  linked from the dashboard. The scheduled workflows commit this file.

Blocked/irrelevant search responses produce `degraded` status rather than claiming
that no jobs exist. Existing employer scans and alerts continue when web search
fails. Failure diagnostics are saved even if all other sources also fail.

## Optional dedicated search API

For an alternative to the unreliable free endpoints, an explicitly selected Brave
Search API connector is included. It is never an automatic fallback.

1. Obtain your own Brave Search API key and review your plan's price and limits.
   This integration does not enforce a provider billing cap.
2. Add `BRAVE_SEARCH_API_KEY` to GitHub Actions secrets (or the local environment).
   Both scheduled workflows pass it through. Never place it in `config.json`.
3. Set `web_discovery.provider` to `brave` in `config.json`.

The connector makes at most one API request per configured query per daily pass
(21 with the default query list), with no automatic retries or paid fallback.
Simply adding a key while the provider remains `auto` does not use the API.
Authentication follows the
[official Brave Search API documentation](https://api-dashboard.search.brave.com/app/documentation/web-search/get-started).

To disable web discovery, set `web_discovery.enabled` to `false`. Employer feeds,
optional Adzuna searches and the Telegram queue continue to work.
