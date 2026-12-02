# Research and maintenance agents

## Private live research

The existing Gemini assistant now accepts `/research Singapore cybersecurity internships`.
It chooses focused web searches (including LinkedIn and employer domains), then calls
the public-page verifier. Search snippets and model prose cannot create verified jobs.
The response is rendered from tool evidence, including unverified leads separately.
Verified candidates are queued in encrypted private state for the next scheduled
web discovery pass, which checks them again before normal deduplication and alerts.

Limits per request: five model rounds, five searches, ten page checks, sixteen tool
calls, and a 120-second soft deadline. An in-flight HTTP/model request can finish
after the deadline. Research shares the existing persistent Gemini request budget
with private chat. It works with the configured web search provider; free search
endpoints can fail. No API key means research reports no verified results.

GitHub Actions secrets:

- `TELEGRAM_BOT_TOKEN`: existing bot token.
- `TELEGRAM_CHANNEL_ID`: public alert destination, such as `@yourchannel`.
  Falls back to the existing `TELEGRAM_CHAT_ID`, so the current channel setup works.
- `TELEGRAM_OWNER_CHAT_ID`: your numeric private chat ID. Required to use private
  commands while the alert destination is a channel. Send `/start` privately first.
- `GEMINI_API_KEY`: existing AI key; never paste it into a chat or commit it.

Only the owner can invoke research. Private responses go to the owner; scheduled
alerts still go to the channel. Replies retain the existing Actions polling delay.

## Maintenance

Every employer scan and daily web pass records sanitized source health inside `data/jobs.json`.
Three consecutive failed scans qualify for investigation. A successful scan resets
the streak. Connector errors include code locations without exception text, secrets,
or local variables. New instrumentation starts counting from deployment; it does not invent
historical failures from the last snapshot.

Set the repository Actions variable `MAINTENANCE_ENABLED` to `true` to enable the
Maintenance agent workflow. It inspects health after scanner workflows finish.
Daily at approximately 08:43 Singapore time, or on a manual workflow run, it can
make one Gemini request to propose a focused repair. This is an additional allowance
to the chat budget; repeated manual runs can consume more quota. No paid fallback.

Only `job_sources.py` and `web_discovery.py` may be edited, plus one new regression
test. Changes to secrets, routing, eligibility, workflows, dependencies, existing
tests, and private state are outside the automatic repair scope. HTTP 401/403/429
issues are reported without asking the model to work around access restrictions.
The model may conclude that more evidence is needed and produce no code change.

The workflow uses three separate jobs:

1. Read trusted repository code and public health; generate a JSON proposal with
   exact text edits. No generated code runs with the Gemini key.
2. Test in a disposable container without network or secrets. The existing suite
   must pass; the proposed regression must fail before the fix; all tests must pass
   after it. Tests are evidence for review, not proof that generated code is safe.
3. Apply the original proposal in a fresh checkout and open a **draft PR**. Generated
   Python is not executed in the publishing job. No merge or deployment is automatic.

Enable GitHub's setting allowing Actions to create pull requests. Only the publish
job receives write permissions. While any `maintenance/repair-` branch exists,
further AI proposals pause. Delete that branch after merging or rejecting the PR.
This deliberately limits the repository to one outstanding repair.

Health reports and proposals are workflow artifacts retained for seven days.
Inspect the workflow summary when no repair is produced. The maintainer must inspect
the diff and perform a limited live source check before merging; the automatic
test stage sends no Telegram messages and has no live network access.

## Deploy and verify

To republish existing open listings, open **Actions → Free cloud job agent → Run
workflow**, select **Repost all currently open jobs**, and run it. This uses the
stored open listings without starting a fresh scan or waiting for the scan interval.
Messages use the normal #Intern / #Grad company groups. No jobs, profiles,
applications, drafts, or previous delivery receipts are deleted.

Each run sends at most 20 grouped messages. Remaining reposts resume on subsequent
scheduled runs before normal scanning resumes. Successful batches are saved in
encrypted state. Re-running the same GitHub workflow run resumes that request;
starting a new manual run with the box checked requests a new repost. A pending
repost must finish before another can start. Do not change the alert destination
mid-repost. Jobs that close before delivery are omitted. As with normal alerts,
a failure after Telegram accepts a message but before state is committed to Git
can cause that batch to repeat. Workflow logs show queued, sent, and remaining jobs.

Push these files to the repository's default branch. Configure owner/channel
secrets, then run the existing cloud-agent workflow and send `/research` privately.
Enable maintenance after reviewing its scope above. After three failing scans,
run Maintenance agent manually or wait for the daily repair pass.

Local offline checks: `python -m unittest -q`.
Local health/proposal command: `python maintenance.py generate` (health only without
a Gemini key; proposals also require `BASE_SHA` set to the current commit).
