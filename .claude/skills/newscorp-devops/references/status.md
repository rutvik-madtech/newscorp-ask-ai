# Open items (as of 21 December 2026)

Check each one live before acting on it; this list isn't updated automatically.

| Item | State | Next |
|---|---|---|
| NWS1-218, email through SES | Identity `cdl-dev.newscorp.com`, MAIL FROM `bounce.cdl-dev.newscorp.com`, configuration set `cdl-api-dev-email` and the API's send permission are in `terraform/cdl-api`. News Corp hasn't added the five DNS records (three DKIM CNAMEs, an MX and an SPF TXT for the bounce domain; `terraform output email_dns_records`), so SES verification timed out and shows failed. The account is in the SES sandbox | Venkat gets News Corp to add the records; then restart verification and request production access; Vaibhav switches the API to SES |
| NWS1-352, id-matching least-privilege roles | Every criterion met except "analysis match proven on its first real upload": its runs so far were rejected as `identifier_not_hashed` (bad input), with no access errors | Close after one successful analysis-match run |
| NWS1-239, Ask AI question sets | `cdl-ask-ai` `evals/cases.json` has 49 cases (BU User, Agency, BU Admin); the ticket asks for 100 plus red-team sets | Grow the set |
| NWS1-318, dev pipelines for the roots | Built for cdl-api, cdl-ui, compute and id-matching, plus the approval pipelines. Two criteria differ: `access` has no pipeline (nct-admin applies it), and every infra pipeline, id-matching included, asks for approval only on deletes or replacements, where the ticket wanted id-matching to approve every apply | The user decides whether to close it with those two decisions recorded |
| NWS1-319, state storage in its own root | Not started | Needs the id-matching owner's agreement |
| NWS1-320, prod account | Not started | Waits on News Corp creating the account |
| Approval pipeline notifications | `notification_emails` is empty in `terraform/cicd/approvals`, so approval requests show only in CodePipeline | Add addresses if the user wants email |
