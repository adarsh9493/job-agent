---
name: application-fill
description: Use when completing job applications in a visible browser. Prepare documents and approved answers, complete two-pass review, require explicit human approval before Submit, and never guess legal eligibility.
---

# Application Fill

**Goal:** complete an application accurately, or hand it off safely. The agent never submits
without explicit human approval for that specific application.

## Inputs

- Job folder PDFs prepared from the confirmed master resume.
- `my_profile/profile.json`, `my_profile/career/answers/answers-bank.json`,
  `my_profile/secrets/credentials.txt`.
- Workflow state (`workflow.py inspect <key>`), match analysis, and resume review.

## Steps

1. **Preflight:** run `python scripts/runtime/guard.py --company "<co>" --title "<title>"
   --job-id <id> --url <url> --folder <job-folder>`. If `ok:false`, record the reason and move on;
   do not fill or submit this one.
2. Fill from `profile.json` and the answers bank (`answers.py find "<q>"` or
   `find "<q>" --approved-only`). Reuse only `approved` matches with sufficient relevance and show
   the user the proposed answer and its source. A `needs_review` answer, low-relevance keyword
   match, or any `restricted` (legal/immigration/sensitive) question requires asking the user;
   never auto-answer or infer legal eligibility. Use `workflow.py review-question`,
   `answer-question`, and `confirm-question --approve`. Always attach the resume; attach the cover
   letter when offered. A portal with no cover-letter field is not by itself a reason to stop or
   withhold submission. Confirm visible attachment filenames.
3. Use one browser page at a time (`AGENTS.md` rule 12); reuse the portal session and
   navigate the same page. Save new non-legal answers with `answers.py add "<q>" "<a>"` immediately; they start
   `needs_review` until explicitly approved with `answers.py approve "<q>"` or
   `workflow.py approve-answer`. Support explicit edit and revocation.
4. Never guess a required field. Legal/eligibility unknowns: log to
   `my_profile/career/preferences/legal-blockers.json`, stop this application, and continue to the
   next (`AGENTS.md` rule 4). Restricted legal questions require explicit per-use confirmation even
   if a restricted answer exists.
5. CAPTCHA → `reference/captcha.md`; hand it to the user, never bypass it.
6. Portal quirks (Greenhouse, Ashby, embedded forms) → `reference/portals.md`; Workday →
   `reference/workday.md`.
7. Document checks before upload → `reference/documents.md`; never use a tailored resume with
   unsupported claims or missing review approval.
8. **Two-pass review → `reference/review-checklist.md`.** Save `<job-folder>/review.json` using the
   documented schema; both passes must be clean.
9. **Human approval gate:** before Submit, show the user the application summary (job, company,
   location, URL, attachments, answers, confirmation items) and obtain explicit approval for this
   application. Run `workflow.py submission-review <key>` for blockers and
   `workflow.py approve-submission <key> --approve` only after explicit user approval. The workflow
   never submits by itself.
10. **Before Submit**, run `python scripts/runtime/presubmit.py --company "<co>" --title "<title>"
    --job-id <id> --url <url> --folder <job-folder> --match <0-100>`. Click Submit only if it
    prints `"submit":true`, both review passes are clean, and explicit human approval is recorded.
11. Save the confirmation screenshot, run `python scripts/runtime/archive.py` once, and record with
    `python scripts/runtime/workflow.py record-submission <key> --confirm` (or `tracker.py add`).
    Close the finished page when supported; otherwise reuse it and report at stop.

## Never

- Submit without explicit human approval for that specific application.
- Submit with an unknown legal/eligibility answer or auto-answer a restricted question.
- Reuse an unapproved answer just because keywords overlap.
- Store SSN, government ID numbers, bank or card numbers; pause for manual entry (rule 5).
- Fall back to LinkedIn / Indeed / Glassdoor without the approved exception (rule 1).
- Press Enter/Return inside a form field (rule 9).
- Bypass CAPTCHA or claim a page was closed when the browser exposes no close operation (rule 12).

## Outputs

- Submitted application, confirmation screenshot, archived folder, updated answer bank/tracker, and
  workflow state `Submitted by user`.
