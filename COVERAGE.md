# Singapore employer coverage

The tracker has 67 direct employer boards covering 66 employers. It monitors Singapore technical, data, AI, quantitative, finance and economics internships and graduate / entry-level roles. Direct coverage does not imply that matching openings exist today.

Your complete 63-company target list and supplied career links are in [EMPLOYERS.md](EMPLOYERS.md), with machine-readable entries in [employers.json](employers.json). Of those employers, 42 have direct monitoring. Other employers may appear via MyCareersFuture, optional Adzuna or public web searches.

## Direct employer monitoring

| Connection | Employers |
| --- | --- |
| lever | Binance, CSIT, CoinGecko, Crypto.com, Palantir |
| ashby | OpenAI, Airwallex, BlockTech, Simular, Venti Technologies |
| greenhouse | Anthropic, Databricks, Adyen, Cloudflare, Coinbase, Datadog, GitLab, HRT, Jane Street, Jump Trading, Marshall Wace, MongoDB, OKX, Optiver, Point72, Pure Storage, QRT, Ripple, Rubrik, SimplifyNext, Squarepoint, Stripe, Virtu, Workato |
| smartrecruiters | Bosch, Foodpanda, Grab, NCS, SAP, ServiceNow, Wise |
| amazon | Amazon / AWS |
| google | Google |
| apple | Apple |
| netflix | Netflix |
| workday | Adobe, Autodesk, BlackRock, Broadcom, Cisco, Citi, CrowdStrike, HP, HPE, Intel, Manulife, Mastercard, Micron, NVIDIA, PayPal, Red Hat, Salesforce, Samsung, Workday, Zendesk |
| recruitee | OGP |

Workday and Amazon feeds are paginated. Workday details verify actual and secondary locations. Google uses public early-career search pages. Recruitee supplies OGP roles. Greenhouse employment metadata supplies internship and new-graduate evidence when it is missing from the title. Failed or incomplete feeds preserve existing statuses.

## Careers@Gov

The scanner reads the public [Careers@Gov Singapore](https://jobs.careers.gov.sg/) listings on each full scan. It uses agency names, experience bands, availability and closing dates. A band starting at zero can include applicants with more experience. Check the full posting for degree, citizenship and other requirements.

## MyCareersFuture Singapore

The scanner runs 15 searches without an API key. It checks technology and banking
entry-level categories, graduate programmes, data science, analytics, economics
and AI, plus JPMorgan, Meta (Facebook Singapore), Anthropic, Apple, Netflix,
Google and Amazon. Search terms can match other companies. The posting determines
the actual employer. Overseas, expired and closed listings are excluded.

Overlapping searches share a single ID per posting. Company and title matches
prefer direct employer links. Search matches are incomplete and a rate-limited
source may temporarily retain older listings. The health totals include
individual searches as well as direct feeds.

## Optional Adzuna employer searches

These run only when both `ADZUNA_APP_ID` and `ADZUNA_APP_KEY` are set as GitHub Actions secrets. The `adzuna_companies` list includes:

Microsoft, Meta, Apple, TikTok, ByteDance, Shopee, Sea, Lazada, Alibaba, Tencent, Oracle, IBM, Dell, AMD, Qualcomm, ServiceNow, Netflix, Spotify, Snap, Snowflake, Databricks, Salesforce, Adobe, NVIDIA, Amazon, Google, Samsung, Micron, Broadcom, Citadel, LinkedIn, Sea Limited, Government Technology Agency, GIC, Goldman Sachs, JPMorgan Chase, Morgan Stanley, UBS, Visa, Revolut, DBS, OCBC, UOB, Standard Chartered.

Adzuna coverage is incomplete, employer names may differ, and truncated descriptions can fail eligibility checks. Employers marked optional are not directly monitored. Each role query and each employer search uses one API request per scan; manage the lists and frequency according to your account quota. The `company` parameter is documented in [Adzuna API reference](https://developer.adzuna.com/activedocs).

## LinkedIn Jobs

Daily web discovery includes targeted searches for public LinkedIn job pages. Only pages passing normal verification and eligibility checks enter bot alerts; coverage is incomplete. See [LINKEDIN.md](LINKEDIN.md) for details and supplementary native alerts, which remain separate from this bot.

## Schedule

Scans run every two hours, with new/reopened job alerts and a periodic summary every 24 hours. GitHub may delay runs. Push local changes to the default branch and run the workflow once to activate them.

## Delivery behavior

The cloud agent queues every open qualifying role on first activation and every new or reopened role afterward, independently of any profile. Up to 20 message batches are delivered each run; remaining alerts stay pending. Daily digests report feed failures and coverage gaps. AI fit assessment is optional. The standalone tracker also keeps unsent initial roles pending.

## Daily public-web discovery

Enabled by default, with Singapore internship and graduate queries covering technology, data, AI, quant, finance and economics, independent of employer targets and profile facts. Up to 24 queries run per daily pass, rotating from the last attempted query so later queries get coverage even when the time budget runs out. Individual pages with a single qualifying JobPosting enter the normal alert queue after checks. Uncertain pages are kept in `docs/web-discovery.json` and `/discoveries`, not promoted to confirmed openings. Free search endpoints may be blocked or return irrelevant results; daily summaries report degraded coverage. See [WEB_DISCOVERY.md](WEB_DISCOVERY.md).

## Every-scan employer checks

All 63 companies in employers.json are included on each full scan. The automatic
fallback visits the supplied careers URL and searches for this employer when
any configured direct feed fails, or when no direct feed is configured.
It verifies up to two candidate job pages. Other employers returned by search
are excluded. Successful direct feeds can legitimately have zero eligible jobs.

This does not establish exhaustive coverage of all jobs. Dynamic pages, blocked
requests, search ranking and missing JobPosting markup limit discovery.
The employer_watch entries in data/jobs.json distinguish completed direct-feed
checks from incomplete fallback checks and queued checks interrupted by a timeout.
