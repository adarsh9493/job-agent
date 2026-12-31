---
name: onboarding
description: Use on first run or when profile gaps appear. Initialize the profile, review the master resume, collect eligibility and preferences, and manage approved answers under my_profile/career.
---

# Onboarding

**Goal:** collect once everything needed to search, filter, and fill applications. Ask follow-ups
only for gaps. Never re-ask something already stored in `my_profile/secrets/`. One profile per clone:
the default root is `my_profile/`; `JOB_AGENT_PROFILE_DIR` overrides it for isolated runs/tests.

Commands call the reusable services in `scripts/services/` directly.

## Inputs

- `my_profile/secrets/resume/` — master resume and master cover letter (ask the user to add them if
  missing).
- `my_profile/profile.json`, `my_profile/secrets/answer_bank.txt` — existing profile and
  answers, if any.
- Hard rules in `AGENTS.md` (work authorization, no sensitive data).

## Terminal workflow

1. **Initialize safely (idempotent):**
   `python scripts/runtime/onboarding.py init` creates the profile tree, an empty `profile.json`
   skeleton, an empty answer bank, and a header-only company list only when missing. It never
   overwrites existing files and never creates a tracker.
2. **Resume setup and review:**
   `python scripts/runtime/onboarding.py resume <path>` extracts only information present in the
   resume (PDF/DOCX/TXT/MD) into `my_profile/secrets/resume/resume-review.json` and preserves the
   original as the master resume without overwriting an existing one. Review the artifact, edit it
   if needed, then run
   `python scripts/runtime/onboarding.py confirm-resume --approve`. Extracted fields are not saved
   to `profile.json` until that explicit confirmation. Never infer work authorization,
   sponsorship, immigration status, salary, or legal declarations from a resume.
3. **Preferences:** stored under `profile.json` `preferences` (target titles, locations, work modes,
   relocation, salary floor, exclusions). `target_titles` is the sole discovery-title source; no
   approved-company list exists (`companies.md` legacy notes only, never created/filter).
   Use `onboarding.py preferences init|show|validate|set <key> <value>`; empty preferences never block
   initialization, but discovery needs target titles. Avoid invented defaults.
4. **Answer Bank:** `my_profile/secrets/answer_bank.txt` is the single,
   user-edited source of truth (ID/Q/A/"Confirm each application" entries).
   "Confirm: no" entries are approved for reuse; "Confirm: yes" entries are
   confirmed with the user per application (legal/immigration/sensitive
   questions are restricted the same way). Matching stays
   exact/normalized-containment/token-overlap. Commands:
   `python scripts/runtime/answers.py init|find|add|update|delete|review|approve|revoke|needs-review|count`.
   A genuinely new question is asked once, the answer is appended to this
   file, and it is used in the current application; never guess or
   auto-answer new legal/eligibility questions.
5. **Excel tracker:** create only on explicit request with
   `python scripts/runtime/onboarding.py tracker-init` or
   `python scripts/runtime/tracker.py init`; never overwrite or auto-create it from unrelated
   operations.
6. **Readiness check:** run `onboarding.py status` (JSON) or `--text` before job search, tailoring,
   or application fill; resolve Missing/Invalid/Needs review items. Operations are rated
   independently (Ready/Missing/Optional/Needs review/Invalid) and reports never expose profile
   values, answer text, or credentials.

## Ask in small batches (only missing details)

- **Work authorization** — US citizen / green card / visa type, expiry, sponsorship now or later.
  Drives eligibility filters: drop "no sponsorship", "US citizens only", and clearance roles when
  ineligible. Never infer this from a resume.
- **Targets** — titles, seniority, and automotive companies. Search scope is ADAS/AD validation
  only; do not broaden to unrelated automotive domains or non-automotive robotics.
- **Logistics** — locations, remote / hybrid / onsite, relocation, salary floor, notice period,
  start date, exclusions.
- **Application basics** — legal name, phone, job email, full address, LinkedIn/portfolio,
  education, employment details, references, "how did you hear" answer.
- **EEO / demographics** — including "decline to answer" as an option.
- **Cover letter** — tone and any words/claims to avoid.

Write answers to `my_profile/profile.json` (structured), including explicit work authorization.
Summarize the whole profile back for confirmation before continuing. Fix anything wrong.

## Rules

- Never store SSN, government ID numbers, bank or card numbers (`AGENTS.md` rule 5).
- Do not generate fake profile information, fake applications, or fake answers.
- Keep batches small; one topic at a time so answers stay clean.
- If the master resume is missing, do not invent one — ask.

## Outputs

- `my_profile/profile.json`, `my_profile/secrets/answer_bank.txt`, master resume and review
  artifact, optional job preferences, and an explicit tracker state.
