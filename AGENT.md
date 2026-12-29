# Free cloud job agent

This setup uses a public GitHub repository, standard GitHub Actions runners,
Telegram, and Gemini's free API tier. Your laptop can be off. No OpenAI key,
paid server, paid database, Actions artifact storage, or paid fallback is used.
The local `serve` command remains available but is not needed for cloud hosting.

## Activate once

1. Create a Gemini API key in [Google AI Studio](https://aistudio.google.com/api-keys).
   Use a project on the **Free tier**, without a linked billing account. Do not
   enable paid billing or upgrade the project. The app cannot inspect your billing
   status: a key from a paid project could incur charges despite these limits.
2. Install requirements and generate your private encryption key:

   ```powershell
   pip install -r requirements.txt
   python agent.py init
   python cloud.py keygen
   ```

   `keygen` writes `private/cloud-key.txt` and refuses to overwrite it. Keep a secure
   backup: losing this key means losing access to the encrypted cloud history.
3. A profile is optional. Add structured career facts to `private/profile.json`
   only if you want on-demand `/assess` or `/draft`. Discovery and alerts never
   use portfolio, skills, preferences or excluded profile keywords.
4. In your **public** GitHub repository, open **Settings > Secrets and variables >
   Actions > Secrets**. Add:

   | Secret | Contents |
   | --- | --- |
   | `GEMINI_API_KEY` | Optional, for AI chat, `/assess` and `/draft` |
   | `AGENT_STATE_KEY` | Contents of `private/cloud-key.txt` |
   | `AGENT_PROFILE_JSON` | Optional structured career profile |
   | `TELEGRAM_BOT_TOKEN` | Existing Telegram bot token |
   | `TELEGRAM_CHAT_ID` | Legacy alert destination; can remain your channel username |
   | `TELEGRAM_CHANNEL_ID` | Optional explicit channel alert destination; overrides `TELEGRAM_CHAT_ID` |
   | `TELEGRAM_OWNER_CHAT_ID` | Your numeric private chat ID, for private commands when alerts go to a channel |

   Send `/start` to the bot first. See README.md for creating a bot and finding
   your chat ID. Secrets belong in GitHub's secret store, never in config.json,
   the public example profile, commits, or chat messages here.
5. Under **Variables**, create `AGENT_ENABLED` with value `true`. The new workflow
   will then run and the older scan workflow will skip its job, avoiding duplicate
   alerts. Optionally set `GEMINI_MODEL`; the default is `gemini-3.5-flash-lite`.
   Check that any replacement model is supported on your project's free tier.
6. Commit and push the implementation files, then open **Actions > Free cloud job
   agent > Run workflow**. It must be on your default branch for scheduling. The first updated run queues all currently open roles, so expect an initial backlog of alerts.
   Allow Actions **Read and write permissions** under repository Actions settings
   if the workflow cannot push state. Branch rules may also need to allow the bot.
7. Check that the run succeeds and `data/agent-state.enc` appears in the repository.
   You should receive a daily digest on the first run. The bot is now hosted by
   GitHub; your laptop does not need to stay on.

If using the GitHub CLI, these commands read secrets from local files without
putting the values directly into command arguments:

```powershell
Get-Content -Raw private/cloud-key.txt | gh secret set AGENT_STATE_KEY
Get-Content -Raw private/profile.json | gh secret set AGENT_PROFILE_JSON
gh secret set GEMINI_API_KEY
gh variable set AGENT_ENABLED --body true
```

The API-key command prompts for the value. Add Telegram secrets if they are not
already configured. Running `keygen` and editing local files does not itself
configure GitHub or activate the hosted agent.

## What runs automatically

- Telegram messages are checked around every 15 minutes (`:07`, `:22`, `:37`, `:52`).
  GitHub can delay scheduled runs; replies are periodic rather than instant.
- All 63 employers in employers.json are considered on every full scan. Successful
  direct feeds count as checked. Missing or failed feeds trigger a visit to the
  listed careers page and an employer-specific web search, checking up to two
  detail pages. Page-level JobPosting evidence, employer identity, Singapore
  location and role eligibility are required before an opening joins the queue.
  Fallback searches are incomplete coverage. The owner's /digest reports how many
  employer checks finished and how many remain incomplete.
- Employer feeds are scanned when at least two hours have passed since the last
  successful cloud scan. Failed scans preserve listings and retry next run.
- Every open qualifying role is queued on first activation, including existing listings.
  Subsequent alerts include newly discovered and reopened roles. No profile ranking
  or shortlist limit applies. Each #Intern or #Grad message contains one field and up to twelve linked
  titles by field and employer, with higher-ranked openings first. Regular runs send up to five opening messages. Manual reposts
  send up to 20 per run. Remaining events stay queued even without a fresh scan.
- Each successful batch is recorded in encrypted state. Failed sends remain pending.
  A crash after delivery but before state persistence can cause duplicate messages.
- Public daily picks can repeat good graduate roles, with up to eighteen roles total
  and three per field. They run on the first scheduled tick after 09:00 Singapore
  time each day. Each field has its own message and hashtag.
- A separate public reminder bulletin can resurface strong roles around day three
  and day seven after they were shared, plus confirmed deadlines within 48 hours.
  Reminders run after 09:00, at most once per Singapore day, with up to twelve
  roles. Recent promotions suppress repeat reminders. Each successful batch is
  recorded so failed sends can retry without repeating completed batches.
- Subscriber recommendations are independent of the owner's private saved, applied
  and hidden records. Public posts contain no personal tracking prompts or job
  references. They link to the CSV archive for current and historical openings.
- Repeated jobs require fresh open evidence within three days and must pass expiry
  checks. Legacy delivery receipts have no timestamp, so their first-sharing date
  remains unknown. Reminders say previously shared rather than inventing a date.
- A daily public-web pass searches beyond the employer list and checks individual
  job pages before adding roles. `/discoveries` lists uncertain results separately.
  Free search endpoints can block automation; failures are visible in `/digest`.
  See [WEB_DISCOVERY.md](WEB_DISCOVERY.md) for limits and optional API configuration.
- Add optional `ADZUNA_APP_ID` and `ADZUNA_APP_KEY` secrets to enable broader searches.
- At most ten queued Telegram updates are processed in one run. Other messages
  remain queued. Telegram generally retains updates for no longer than 24 hours,
  so a prolonged hosting outage may lose unanswered messages.

The default AI limits are **15 requests per UTC day** and **six per run**. Calls
are spaced at least 13 seconds apart in a process. A quota response pauses AI for
one hour; nothing switches to a paid provider or retries in a loop. Requests that
fail or time out still count against the local allowance. Quotas provided by Google
can be lower than this app's limits and may change. A natural-language question
can use multiple requests; cached assessments and explicit commands conserve them.

These controls limit usage; **remaining on an unbilled free-tier project is what
prevents API charges**. The workflow skips private repositories to avoid private
runner-minute charges. It uses no Actions cache or artifacts. GitHub may disable
public scheduled workflows after 60 days without qualifying repository activity.
The state commits generally create activity, but check Actions periodically.
Free services have no uptime or capacity guarantee.

## Telegram commands

```text
/jobs backend
/job JOB_ID
/assess JOB_ID
/digest
/discoveries
/status JOB_ID shortlisted
/status JOB_ID applied Applied through the employer website
/status JOB_ID interviewing
/status JOB_ID hidden No longer interested
/applications
/draft JOB_ID
/forget
/help
```

Use the exact ID from `/top`. You can also ask questions naturally, such as
"Compare these two jobs against my skills". The model can search jobs, retrieve
cached details, assess fit, and read your application pipeline. Status updates and
draft creation require `/status` and `/draft` commands so untrusted job descriptions
cannot authorize writes. Applications are never automatically submitted.

When AI is unavailable, natural-language chat falls back to the open-role list.
Daily digests and automatic alerts do not use AI. `/assess` and `/draft` report unavailable instead of inventing results.
`/top`, `/job`, `/applications`, `/status`, and `/forget` work without AI.

AI scores are optional judgments of evidenced fit, not hiring probabilities. Missing descriptions and unknown
eligibility should be reported as uncertainties. Existing tracker eligibility rules
still control which early-career Singapore jobs enter the database. Always check
last-seen dates and employer application pages.

## Private state and recovery

Profile JSON stays in GitHub Secrets. The workflow encrypts application notes,
conversation history, model-request counters, drafts, cached descriptions and
assessments into `data/agent-state.enc` using authenticated Fernet encryption.
Only ciphertext is committed. Public `docs/jobs.json` and CSV keep their original
allowlist of job fields. Plaintext local files stay in Git-ignored `private/`.

The encrypted state persists across runs without a database service. It is rewritten
only when its contents change. Keep `AGENT_STATE_KEY` private; repository history
retains previous encrypted snapshots. Someone with both the key and repository
access could read those snapshots. This is not protection against a compromised
GitHub account or malicious code changes in the workflow.

A bad key or missing initialized state fails rather than silently resetting your
applications. Restore the original key or restore `data/agent-state.enc` from Git.
Do not delete `data/agent-state.initialized` to bypass recovery unless you deliberately
want a fresh agent. There is an 8 MiB uncompressed state limit; disposable assessments
are capped at 250 and closed-job description caches are pruned. Applications and
drafts are retained. If the size limit is reached, export/trim old data before running.

Only one workflow uses the state at a time. Do not run a local bot against the same
Telegram token while cloud mode is enabled. A webhook must not be active for the
bot: remove an existing webhook if polling fails. Failures after sending a reply but
before saving/pushing state can cause duplicate replies or drafts on a later run.
Push failures appear as failed Actions runs; resolve them before relying on the bot.

The free Gemini service may use submitted content to improve Google products.
The app excludes top-level name, contact fields and raw `cv_text` from structured
profile requests, but sends your selected career facts, relevant jobs and recent
conversation. Avoid including sensitive data in those fields or chat messages.
It retains the last 20 conversation messages; `/forget` clears active history,
not old encrypted Git snapshots. Telegram also processes messages sent there.

## Local use and testing

```powershell
$env:GEMINI_API_KEY = "your-free-tier-key"
python agent.py chat
python agent.py scan
python agent.py digest
python agent.py draft-export 1
python -m unittest -v
```

`draft-export` writes `private/draft-1.md` for an existing local draft ID. Cloud
drafts are returned in Telegram; they are not automatically downloaded to the
local database. Local and cloud databases are separate unless explicitly restored.
Set `JOB_AGENT_HOME` or `--home` to change local storage; ignore any custom directory
inside the repository before using it.

The test suite mocks API and Telegram requests. It covers tool signatures, request
limits, quota fallback, batch caching, private/public boundaries, encrypted state
round trips, wrong-key recovery, scheduling and Telegram authorization. Live API
and hosted operation still require your accounts and secrets.

References: [Gemini free-tier pricing](https://ai.google.dev/gemini-api/docs/pricing),
[function calling](https://ai.google.dev/gemini-api/docs/function-calling),
[GitHub Actions billing](https://docs.github.com/en/actions/concepts/billing-and-usage),
and [scheduled workflows](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule).

## Employer coverage diagnostics

The employer_watch section in data/jobs.json records each employer's careers URL,
attempt time, status, verified match count and completeness. Checks run independently
of the daily web search cursor and are checkpointed as each employer finishes.
A successful landing-page response alone is marked needs_review. Blocked checks
are unavailable. Interrupted runs can retain pending entries. Previous job status
is preserved when a search fails. The scan workflows allow 45 minutes for the
expanded work. GitHub scheduling and upstream failures can still delay checks.

## Revisiting jobs

Use /history [page] [company or field] to browse stored jobs, including closed
listings, and find their stable short references. Use /save JOB_REF [notes] to
shortlist a role, /applied JOB_REF [notes] to record an application, and /status
JOB_REF interviewing (or another supported status) to update progress. /saved
shows saved roles and /applications shows the pipeline. Notes and statuses stay
in the existing encrypted cloud state. Owner-chat authorization is required.

The public dashboard adds field filtering and displays references. Select All
statuses to include historical closed roles, or download the CSV. Personal
application records are available through the private bot, not the public dashboard.
