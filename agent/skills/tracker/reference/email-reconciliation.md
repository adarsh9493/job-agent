# Email reconciliation runbook (explicit trigger only)

Run **only** when the user says: **"Update the Excel sheet."** Never during
discovery, preparation, or filling. This runbook searches email (read-only)
for application confirmations and lets the Python service update the tracker.
You never edit the Excel file yourself.

## Allowed operations (configured mail tools, read-only)

- Mail **search** tool — initial search, always `includeBody=false`, `limit=5`.
- Mail **read** tool — only for plausible candidates, always `markSeen=false`.
- Mailbox **list** tool — only when a mailbox name is unclear.

**Never invoke** any mail send, reply, thread-continue, delete, move, or
attachment-saving operation, or any other write-capable mail operation.
Never mark mail as read.

## Procedure

1. **Candidates.** Read tracker rows (via the tracker service/CLI slices,
   never by loading the workbook into conversation). Eligible statuses:
   `Ready for Manual Submission`, `Manual Submission Required — CAPTCHA`,
   legacy `Manual Application Submission Needed`, `Application In Progress`.
   Applied/Interview/Offer/Rejected rows are never candidates. For each
   candidate, get identity from its job folder manifest (`job.json`:
   opportunity_key, job_id, company, title, URLs) and dates from the tracker
   row + workflow entry.
2. **Search (one narrow search first).** Derive the sender filter from the
   posting URL: ATS domain (`lever.co` incl. `hire.lever.co`, `greenhouse.io`,
   `myworkday.com`, …) or the employer domain. `since` = earliest of
   (posted date, tracker row date) minus 3 days (ISO date). `limit=5`,
   `includeBody=false`. Do not broaden automatically if results are ambiguous.
   A company-domain follow-up search is allowed only when the ATS-domain
   search returns nothing plausible.
3. **Filter client-side.** Parse each returned ISO date; keep only messages
   within [reference − 2 days, today + 2 days] (reference = earliest job
   timestamp). Deduplicate by Message-ID and by
   (sourceMailbox, uidValidity, uid) — INBOX and Sent copies of one message
   are one message.
4. **Fetch bodies sparingly.** Only for plausible candidates (confirmation-like
   subject from a matching sender), read the message with the exact source
   mailbox and UID (UIDVALIDITY when supported) and `markSeen=false`.
5. **Classify conservatively** (mirrors the Python policy — Python re-checks):
   actual submission confirmation → `confirmed`; interview invitations,
   recruiter outreach, job alerts, account creation, incomplete-application
   reminders, generic acknowledgements → not confirmed; unclear identity or
   wording → `ambiguous`. A recognized ATS sender domain alone is **never**
   sufficient: the message must carry genuine submission language
   ("thank you for your application to…", "application was submitted", …)
   *and* identify this employer/role/requisition. Recruiter/interview/alert
   wording overrides.
6. **Evidence file.** Write one new temp JSON file per run (never overwrite),
   named `email-evidence-<YYYYMMDD-HHMMSS>.json` in the session temp directory,
   with `{"schema_version": 1, "records": [...]}`. Each record: `opportunity_key`,
   `job_id`, `employer`, `job_title`, `posting_url`, `application_url`, `sender`,
   `subject`, `date`, `message_id`, `mailbox` (= sourceMailbox), `uidValidity`,
   `uid`, `verdict`, `excerpt` (≤300 chars of supporting lines only — never a
   full body, never OTPs/codes/credentials/attachments), `rationale` (one line).
   Validate it parses and has `schema_version: 1` before invoking Python.
7. **Reconcile.** Run:
   `.\.venv\Scripts\python scripts/runtime/workflow.py reconcile-email --evidence <file>`
   Report **confirmed / ambiguous / rejected / duplicate / unmatched** counts
   separately, listing ambiguous items for manual review. Unmatched/ambiguous
   records stay unchanged — that is correct behavior, not a failure to hide.

## Hard rules

- A one-off smoke-search result from earlier exploration is **not** evidence
  and must never be placed in an evidence file; already-Applied records
  (including historical manual applications) are skipped by eligibility.
- Do not touch historical/manual applications already recorded as Applied.
- OTP retrieval is out of scope for this runbook (separate procedure).
- If mail tools are unavailable, say so and stop — do not invent evidence
  and do not edit the Excel file by hand.
