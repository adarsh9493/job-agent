# Onboarding backend services

Reusable, UI-ready backend logic for profile onboarding and management. The terminal adapter
`scripts/runtime/onboarding.py` (and the extended `scripts/runtime/answers.py`) is only a thin
CLI over these modules. A future web UI/API layer should import these functions directly and can
pass an explicit profile root (or rely on `JOB_AGENT_PROFILE_DIR` / the repo `my_profile/`).

Import from the repository root or add `scripts/` to `sys.path`:

```python
from services import (
    answer_bank_service,
    preferences_service,
    privacy,
    profile_service,
    readiness,
    resume_service,
    tracker_service,
)
```

All services return JSON-serializable dictionaries, never write on import/path resolution, create
directories only when writing, never overwrite existing profile/tracker/resume files, and never
read legacy `data/` or the backup ZIP. Optional `root=` parameters isolate temporary profiles.

## Modules

### `profile_service`

- `initialize_profile(root=None)` — idempotently creates the simplified profile tree and an empty
  `profile.json` skeleton (no invented personal data). Returns created/existing directories and
  whether `profile.json` was created or preserved.
- `load_profile(root=None, default=None)` / `save_profile(profile, root=None)` — structured
  load/save; `save_profile` validates before an atomic write.
- `validate_profile(profile=None, root=None)` — structural/safety validation (`valid`, `status`
  Valid/Missing/Invalid, `errors`, `warnings`); rejects forbidden identifiers such as SSN,
  passport/government ID, bank account, or card numbers without echoing values.
- `completeness(profile=None, root=None)` — field/section statuses (`Ready`, `Missing`, `Optional`,
  `Invalid`) and missing-required/optional lists.
- `read_profile(root=None)` — `{exists, valid, status, profile, errors, warnings, path}`.

### `resume_service`

- `extract_resume(path)` — pure extraction for PDF/DOCX/TXT/MD; returns `extracted` structured
  fields (identity/contact, education, experience entries with title/employer/dates/details,
  employers, job titles, employment dates, skills, projects, certifications, professional
  experience) plus `not_inferred` and `requires_review`. It never writes.
- `create_review_artifact(path, root=None)` — preserves the original as master resume (refuses to
  overwrite an existing one) and writes `career/resume/resume-review.json` with
  `status: needs_review`; does not save extracted data to `profile.json`.
- `confirm_review(root=None, approve=False, review_path=None)` — requires explicit
  `approve=True`; merges reviewed resume-derived fields into `profile.json`, preserves
  `work_authorization`/`preferences`, and marks the artifact `confirmed`.
- `resume_status(root=None)` — `Ready` / `Missing` / `Needs review` status for readiness.

Resume extraction never infers work authorization, sponsorship, immigration status, salary
expectations, or legal declarations.

### `answer_bank_service`

Preserves schema version 1 (`version`, `updated_at`, `answers` as `question -> answer`) and the
existing matching algorithm (exact, normalized containment, token overlap). Approval metadata lives
in an optional top-level `metadata` map keyed by question, so legacy files stay readable and are
never auto-approved.

Statuses:

- `approved` — explicitly approved by the user; may be reused automatically.
- `needs_review` — new, edited, or legacy unapproved answer; ask the user before use.
- `restricted` — legal/immigration/sensitive question; requires explicit confirmation per use and
  can never be approved for automatic reuse.

Functions:

- `initialize(path=None, root=None)` — create an empty bank only if missing; never overwrite.
- `add_question(question, answer, ...)` — add/replace; starts `needs_review` or `restricted`.
- `update_answer`, `delete_answer`, `list_answers`, `count`.
- `find_similar(question, limit=3, approved_only=False, ...)` — ranked matches with `status`,
  `approved`, `needs_confirmation`, `restricted`, timestamps.
- `retrieve_approved_answers(question, ...)` — approved-only results.
- `answer_for_application(question, ...)` — returns an approved answer or
  `requires_confirmation: true` with pending candidates and a next step.
- `confirm_new_answer(question, answer, approve=False, ...)` — save a user answer; only
  explicit `approve=True` approves it (sensitive questions stay restricted).
- `approve_answer`, `revoke_approval`, `needs_review_questions`, `review`.
- `summary(path=None, root=None)` — safe readiness counts only (no question/answer text).
- `setup_guidance(...)` — setup instructions for a missing bank.

### `preferences_service`

Preferences stay in `profile.json` under `preferences` (no invented defaults) and the approved
company list stays in `career/preferences/companies.md` / `companies.json` for job-search
compatibility.

- `initialize_preferences(root=None)` — creates header-only `companies.md` only if missing and
  initializes blank `profile.json` if absent; never rewrites existing preference files.
- `load_preferences`, `validate_preferences` (`Ready` / `Optional` / `Invalid`), `save_preferences`,
  `update_preferences`.
- `companies_status(root=None)` — `Ready` / `Missing` / `Invalid` with company count.

### `tracker_service`

Delegates workbook creation/schema to the existing `scripts/runtime/tracker.py` implementation.

- `initialize_tracker(root=None)` — explicit creation only; never overwrites; no fake rows.
- `validate_tracker(root=None)` — checks workbook presence, Applications/Legend sheets, exact
  12-column header, and Legend header without exposing row data (`Ready` / `Missing` / `Invalid`).
- `has_applied`, `add_application`, `update_application`, `summary` — wrappers over the existing
  `scripts/runtime/tracker.py` operations with the resolved path; a missing tracker returns a
  structured `Missing` result instead of creating or raising.

### `readiness`

- `build_readiness_report(root=None)` — structured report with independent operations
  (`profile`, `resume_tailoring`, `job_scanning`, `answer_bank_reuse`, `application_fill`,
  `preferences`, `tracker`), statuses `Ready` / `Missing` / `Optional` / `Needs review` /
  `Invalid`, check summaries, and `next_steps`. Missing answer bank does not block job scanning;
  missing tracker does not block unrelated profile operations; missing preferences are `Optional`.
  The report never includes profile values, answer text, or credentials.
- `render_report_text(report)` — plain-text terminal summary.

### `privacy`

- `is_sensitive_question(question)` — legal/immigration/sensitive classifier.
- `find_forbidden_keys(payload)` — forbidden SSN/ID/bank/card key paths (paths only, never values).
- `redact_secrets(payload)` — recursive redaction of secret-looking keys/strings for safe logging.

## Terminal examples

```powershell
python scripts/runtime/onboarding.py init
python scripts/runtime/onboarding.py resume "C:\path\to\resume.pdf"
python scripts/runtime/onboarding.py confirm-resume --approve
python scripts/runtime/onboarding.py preferences set target_titles '["ADAS Validation Engineer"]'
python scripts/runtime/answers.py add "Willing to relocate?" "Yes"
python scripts/runtime/answers.py approve "Willing to relocate?"
python scripts/runtime/onboarding.py tracker-init
python scripts/runtime/onboarding.py status --text
```

For isolated/temporary runs set `JOB_AGENT_PROFILE_DIR` to a temporary directory; the repository
profile is never touched and nothing is copied back into the clone.
