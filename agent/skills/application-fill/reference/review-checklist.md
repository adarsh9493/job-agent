# Pre-submit review checklist — the two mandatory checks

Run **both** mandatory checks on every application before clicking Submit. Never submit when
either check fails. The production gate is `workflow.py submission-review <key>` (state-level
blockers + `mandatory_checks`) re-evaluated on the live form by the browser runner — there is
no folder-level `review.json` and no separate presubmit script.

Resolve gaps from known profile data; log legal/eligibility blockers and continue to the next role.

## Check 1 — Completeness

Every required field and document is present and finished:

1. **Full JD and match analysis complete**; resume prepared and explicitly reviewed; application
   questions reviewed. The job folder exists when documents were prepared.
2. **Every required form field is filled** (verified by browser read-back, not by assumption);
   at least one field was actually filled and verified — a zero-fill form never passes.
3. **Correct documents attached:** the named `<First>_<Last>_Resume.pdf` always attached; `<First>_<Last>_Cover_Letter.pdf` attached when
   the portal offers or requires a cover-letter field. Uploads must be settled and associated —
   the visible attachment filename matches the intended file and processing has finished.
   If no cover-letter field exists, proceed and record the limitation in the tracker — an
   unavailable optional upload is not a completeness failure.
4. **No unresolved blockers:** no CAPTCHA/MFA/login/payment pause, no empty required field,
   no validation error, no session/legal/duplicate blocker from `submission-review`.

## Check 2 — Accuracy

Every entered value is true, approved, and belongs to the intended posting:

5. **No invented facts.** Every work/education/skill claim matches `profile.json` and the master
   resume. A JD skill the user lacks is noted in the tracker/notes; tailoring stays honest and
   the application proceeds (partial matches are fine, goal = interviews).
6. **Legal/eligibility answers are known, approved, and consistent.** Work authorization,
   sponsorship, and the profile's exclusions come from `profile.json` / approved Answer Bank
   answers with content-bound approval valid for this job/JD. The role must not be a
   manager/people-manager role (Manager / Director / Head of / VP / Chief / Supervisor in the
   title, unless a configured target title itself matches) — such a title means
   **abort — do not submit**. Location, salary floor, and freshness were checked at search time.
7. **Read-back matches intended answers exactly**, including select values using the exact
   observed option texts (never a paraphrase), expected compensation within the stated range,
   education matching `profile.json`/master resume, and EEO answers following the approved set
   (or "I don't wish to answer") — nothing invented.
8. **Employer and position identity match the intended posting** on the live form, and the form
   is unchanged since verification (final re-read still matches).
9. **No SSN, government ID, bank, or card numbers** entered; pause for manual entry if asked.

## Submit mechanics

- Click Submit only through the production browser runner (`auto_apply.py run --key <key>
  --submit`) with standing authorization or explicit per-application approval recorded, and
  only when **both** mandatory checks pass on the final form read. Authorization never
  bypasses a failed check.
- **Real-click** the Submit button (never keyboard Enter), wait for the employer's confirmation
  page, save `confirmation_screenshot.png`, then record the submission
  (`workflow.py record-submission <key> --confirm`) and archive the confirmed folder. An
  application is recorded only after confirmation is observed; uncertain outcomes are reported
  without recording or blind retry.
- A visible reCAPTCHA challenge → stop and hand it to the user; never bypass it.

## Evidence (no folder files)

Evidence lives in centralized workflow state, not in the job folder:
`submission-review` returns `mandatory_checks` (`check1_completeness`, `check2_accuracy`, each
with `pass` and `failures`) plus `blockers`; the browser result returns its own final
`mandatory_checks` computed from the live form (required-empty, upload settlement, read-back,
identity, final re-read). Do not create `review.json` or any other per-job review file.
