---
name: onboarding
description: Use on first run or when profile gaps appear. Collect eligibility and identity details and manage approved answers in my_profile/secrets/answer_bank.txt. Resume discovery/review and job-search preferences are owned by the session-preconditions subagent.
---

# Onboarding

**Goal:** collect once everything needed to search, filter, and fill applications. Ask follow-ups
only for gaps. Never re-ask something already stored in `my_profile/secrets/`. One profile per clone:
the default root is `my_profile/`; `JOB_AGENT_PROFILE_DIR` overrides it for isolated runs/tests.

Commands call the reusable services in `scripts/services/` directly.

## Inputs

- `my_profile/resume/` — original resume (exact filename preserved; discovery/review owned by
  session-preconditions) and `my_profile/user_preferences/user_preferences.md` — approved
  job-search preferences (single source of truth).
- `my_profile/profile.json`, `my_profile/secrets/answer_bank.txt` — existing profile and
  answers, if any.
- Hard rules in `AGENTS.md` (work authorization, no sensitive data).

## Terminal workflow

1. **Initialize safely (idempotent):**
   `python scripts/runtime/onboarding.py init` creates `my_profile/resume/` and the
   `user_preferences.md` skeleton (only when missing, never overwriting), an empty
   `profile.json` skeleton if missing, and an empty answer bank. It never creates a tracker.
2. **Resume setup and review (owned by session-preconditions):** the precondition subagent
   discovers the resume in `my_profile/resume/` (exact filename preserved — never rename it),
   reads/reviews it, and records the current filename + last-reviewed date in
   `user_preferences.md`. Structured extraction into `profile.json` remains available via
   `onboarding.py resume <path>` + `confirm-resume --approve` (extracted fields are not saved
   until that explicit confirmation). Never infer work authorization, sponsorship,
   immigration status, salary, or legal declarations from a resume.
3. **Preferences:** approved job titles live only in
   `my_profile/user_preferences/user_preferences.md` (`## Target Job Titles`, collected and
   approved via session-preconditions) — the sole discovery-title source; no approved-company
   list exists. Other preferences (locations, work modes, relocation, salary floor,
   exclusions) stay under `profile.json` `preferences` via
   `onboarding.py preferences init|show|validate|set <key> <value>` (`set target_titles`
   writes the Markdown file). Empty preferences never block initialization, but discovery
   needs target titles. Avoid invented defaults.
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
- **Targets** — titles, seniority, and automotive companies, collected via the
  session-preconditions recommendations + user approval into `user_preferences.md`.
  Search scope is ADAS/AD validation only; do not broaden to unrelated automotive
  domains or non-automotive robotics.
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

- `my_profile/profile.json`, `my_profile/secrets/answer_bank.txt`, original resume in
  `my_profile/resume/` (exact filename) + review state in `user_preferences.md`, optional
  job preferences, and an explicit tracker state.
