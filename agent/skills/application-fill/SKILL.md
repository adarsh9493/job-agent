---
name: application-fill
description: Use when completing job applications in a visible browser. Prepare documents and approved answers, pass both mandatory submission checks, require explicit authorization before Submit, and never guess legal eligibility.
---

# Application Fill

**Goal:** complete an application accurately, or hand it off safely. The agent never submits
without explicit human approval for that specific application.

## Inputs

- Job folder PDFs prepared from the confirmed master resume.
- `my_profile/profile.json`, `my_profile/secrets/answer_bank.txt`,
  `my_profile/secrets/credentials.txt`.
- Workflow state (`workflow.py inspect <key>`), match analysis, and resume review.

## Steps

1. **Preflight:** run `python scripts/runtime/workflow.py submission-review <key>`. If blockers are
   present or either mandatory check fails, record the reason and move on; do not fill or submit
   this one. (The retired `guard.py`/`presubmit.py` parallel gate is replaced by this production
   submission review plus the browser-side mandatory checks below.)
2. Fill from `profile.json` and the answers bank (`answers.py find "<q>" --approved-only`). Reuse
   only `approved` matches with sufficient relevance; show the proposed answer and source. A
   `needs_review`, low-relevance, or `restricted` question requires asking the user — never
   auto-answer or infer eligibility. Use `workflow.py review-question`, `answer-question`, and
   `confirm-question --approve`. Always attach the resume; attach the cover letter when offered —
   a portal with no cover-letter field is not by itself a reason to stop or withhold submission
   (record it). Confirm visible attachment filenames.
3. Use one browser page at a time (`AGENTS.md` rule 12); reuse the portal session and
   navigate the same page. Save new non-legal answers with `answers.py add "<q>" "<a>"` immediately; they start
   `needs_review` until explicitly approved with `answers.py approve "<q>"` or
   `workflow.py approve-answer`. Support explicit edit and revocation.
4. Never guess a required field. Legal/eligibility unknowns: log to
   `my_profile/secrets/preferences/legal-blockers.json`, stop this application, and continue to the
   next (`AGENTS.md` rule 4). Restricted legal questions require explicit per-use confirmation even
   if a restricted answer exists.
5. CAPTCHA → `reference/captcha.md`; hand it to the user, never bypass it.
6. Portal quirks (Greenhouse, Ashby, embedded forms) → `reference/portals.md`; Workday →
   `reference/workday.md`.
7. Document checks before upload → `reference/documents.md`; never use a tailored resume with
   unsupported claims or missing review approval.
8. **Two mandatory checks → `reference/review-checklist.md`.** Check 1 completeness (every required
   field/document complete, uploads settled) and Check 2 accuracy (entered values match approved
   profile/Answer Bank answers; employer/position identity matches). Both must pass in
   `submission-review` **and** again on the live form before Submit. There is no folder-level
   `review.json` — evidence lives in workflow state and the browser verification result.
9. **Human approval gate:** show the user the summary (job, company, location, URL, attachments,
   answers, confirmation items) and obtain explicit approval for this application. Run
   `workflow.py submission-review <key>` (both mandatory checks must pass), then
   `approve-submission <key> --approve` only after explicit approval (or standing auth, guide §9).
10. **Submit only through the production browser runner** (`auto_apply.py run --key <key> --submit`)
    when standing authorization or explicit per-application approval is recorded. It re-runs
    `submission-review`, fills only with approved answers, verifies read-back/uploads/identity,
    re-evaluates both mandatory checks on the final form read, and clicks Submit only if both
    pass. Either check failing blocks the click — authorization never bypasses a failed check.
11. Save the confirmation screenshot as a record, record with
    `python scripts/runtime/workflow.py record-submission <key> --confirm` (or `tracker.py add`),
    then run `python scripts/runtime/archive.py` once — it archives only on workflow/tracker
    Applied evidence, never on screenshots.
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
