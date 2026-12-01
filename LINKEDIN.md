# LinkedIn Jobs as a complementary source

The tracker includes five daily search-engine queries targeting public LinkedIn
`linkedin.com/jobs/view` pages for Singapore early-career tech roles. These run
before the broader web queries within the existing discovery time and page budgets.
Public pages that pass the normal JobPosting verification and eligibility checks
enter the regular Telegram alert queue. Blocked pages or missing job facts are
kept for manual review in `docs/web-discovery.json` and `/discoveries`.

This is best-effort public-web discovery, not a direct LinkedIn API integration
or a complete scan of LinkedIn Jobs. No login or access-control bypass is used.
The links below open searches in your LinkedIn account. Their saved alerts remain
separate from Telegram alerts and can supplement the bot's incomplete coverage.

| Search | Link |
| --- | --- |
| Software internships | [Search LinkedIn](https://www.linkedin.com/jobs/search/?keywords=software+engineer+internship&location=Singapore&f_TPR=r604800&sortBy=DD) |
| Graduate software roles | [Search LinkedIn](https://www.linkedin.com/jobs/search/?keywords=software+engineer+graduate&location=Singapore&f_TPR=r604800&sortBy=DD) |
| Data internships | [Search LinkedIn](https://www.linkedin.com/jobs/search/?keywords=data+engineer+internship&location=Singapore&f_TPR=r604800&sortBy=DD) |
| Quant research internships | [Search LinkedIn](https://www.linkedin.com/jobs/search/?keywords=quantitative+research+internship&location=Singapore&f_TPR=r604800&sortBy=DD) |
| Security internships | [Search LinkedIn](https://www.linkedin.com/jobs/search/?keywords=cybersecurity+internship&location=Singapore&f_TPR=r604800&sortBy=DD) |
| Product internships | [Search LinkedIn](https://www.linkedin.com/jobs/search/?keywords=product+management+internship&location=Singapore&f_TPR=r604800&sortBy=DD) |

1. Open a search and check that the location is Singapore. Adjust the experience filter to Internship / Entry level as appropriate.
2. Turn on the Job alert toggle on the search results page.
3. Under Jobs > Preferences > Job alerts, choose Daily and email/app notifications.
4. Use employer filters or separate employer searches for firms that lack direct coverage in [EMPLOYERS.md](EMPLOYERS.md).

LinkedIn supports daily or weekly alerts and up to 20 saved job alerts. See [LinkedIn help: Job alerts](https://www.linkedin.com/help/linkedin/answer/a511279) and [Manage job alerts](https://www.linkedin.com/help/linkedin/answer/a1420165). Its Talent Solutions API integrations require LinkedIn approval; they are not a general public job-search feed ([official API access documentation](https://learn.microsoft.com/en-us/linkedin/talent/recruiter-system-connect)).
