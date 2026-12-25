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

- `extract_resume(path)` - pure extraction for PDF/DOCX/TXT/MD; returns `extracted` structured
  fields (identity/contact, education, experience entries with title/employer/dates/details and
  optional nested `projects` with `name`/`dates`/`details`, employers, job titles, employment dates,
  skills, standalone projects, certifications, professional experience) plus `not_inferred`,
  `requires_review`, `review_flags`, and `unassigned_experience`. Employment and project dates are
  separate; project dates never become employment dates. It never writes.
- `experience_model.py` - shared read-only normalization/validation helpers for the optional
  nested employment/project model. Legacy string experience entries, flat dicts, and top-level
  standalone project strings remain valid. Unknown optional metadata on existing records is
  preserved by review/profile edits and ignored by read-only evidence helpers.
- `create_review_artifact(path, root=None)` - preserves the original as master resume and writes
  `career/resume/resume-review.json` with `status: needs_review`; does not save extracted data to
  `profile.json`. An unconfirmed pending upload may be replaced atomically (with rollback on
  failure); an existing master resume without an unconfirmed review or any confirmed master
  resume is never overwritten.
- `update_review_artifact` / `confirm_review`: review edits validate nested projects safely, keep
  role-level and project-level details/dates separate, recompute derived flat summaries from
  authoritative experience (stale client arrays cannot overwrite structure), preserve legacy flat
  records and unknown optional metadata, and confirm structured experience into `profile.json`
  only after explicit `approve=True`.
- `confirm_review(root=None, approve=False, review_path=None)` - requires explicit
  `approve=True`; merges reviewed resume-derived fields into `profile.json`, preserves
  `work_authorization`/`preferences`, and marks the artifact `confirmed`.
- `resume_status(root=None)` - `Ready` / `Missing` / `Needs review` status for readiness.

Resume extraction never infers work authorization, sponsorship, immigration status, salary
expectations, or legal declarations.

See [QUESTION_CATALOG.md](QUESTION_CATALOG.md) for the catalog schema, policy rules, and how to add
questions/aliases. The catalog is shared, read-only, version-controlled data at
`scripts/services/question_catalog.json`; it never contains personal answers or defaults.

### `question_catalog_service`

- `CATALOG_SCHEMA_VERSION`, `SUPPORTED_ANSWER_TYPES` (`single_choice`, `multi_choice`, `boolean`,
  `text`, `numeric`, `date`, `range`, `location`), `SUPPORTED_SENSITIVITIES`,
  `SUPPORTED_REUSE_POLICIES`, `VALID_ANSWER_SOURCES`, `VALID_ANSWER_SCOPES`,
  `FORBIDDEN_DEFAULT_FIELDS`, `ALLOWED_PROFILE_SOURCES`.
- `load_catalog(path=None)` — reads and validates the JSON catalog (default
  `scripts/services/question_catalog.json`), raising `QuestionCatalogError` with clear aggregated
  errors for unreadable/malformed catalogs.
- `validate_catalog(catalog, source=...)` — validates schema/catalog versions, unique question and
  category IDs, category references, answer types, choice definitions, aliases, conditional
  references/cycles, sensitivity/reuse/explicit-confirmation combinations, demographic/legal
  strict rules, forbidden default fields, and profile/preferences source boundaries; returns a
  defensive deep copy.
- `grouped_questions(catalog=None)` / `list_questions(catalog=None)` /
  `get_question(question_id, catalog=None)` / `catalog_summary(catalog=None)` — return
  categories/questions in predictable catalog order with defensive copies; loading never writes to
  the catalog or personal profile.
- The shipped catalog has **9 categories / 57 questions** in catalog version `1.0.0`. Only
  answers with valid content-bound explicit approval are reused; sensitive/legal/immigration/
  compensation/voluntary-demographic entries preserve restricted metadata and explicit
  confirmation requirements, and can be explicitly approved for exact reuse under the approved
  policy. Metadata validation and the Answer Bank service (`_effective_status`/`approve_answer`)
  enforce this policy.

See [QUESTIONNAIRE_SERVICE.md](QUESTIONNAIRE_SERVICE.md) for Phase 2 contracts, progress schema,
source-of-truth behavior, and `/api/questionnaire...` endpoint documentation.

### `questionnaire_service`

- `list_categories` / `grouped_questions` / `category_questions` / `onboarding_questions` /
  `get_question` / `get_question_state` / `question_is_available` — deterministic catalog retrieval
  with conditional availability and current state (`not_answered`, `answered_needs_review`,
  `answered_approved`, `answered_from_profile`, `skipped`, `requires_confirmation`,
  `conditional_unavailable`). Unavailable conditional answers are preserved for review, marked stale,
  and never reusable; approval is revoked when a prerequisite becomes false and re-approval is
  required after reactivation.
- `validate_answer_value(question_or_question_id, value)` — validates/normalizes boolean, text,
  location, numeric, date, range, single-choice, and multi-choice values against catalog policies.
- `save_answer` / `update_answer` / `clear_answer` — save catalog answers with `source="onboarding"`
  and canonical `question_id`, prevent duplicate canonical entries, preserve metadata/approval where
  appropriate, and reject application scope/source misuse. Restricted questions require an explicit
  confirmation signal (`confirm`/`confirmed`/`explicit_confirmation`) on save/update; missing,
  invalid, or conflicting confirmation is rejected without writing.
- `skip_question` / `unskip_question` (alias `reopen_question`) — persist skipped state without
  fabricated answers.
- `progress` / `get_progress` / `questionnaire_snapshot` / `get_questionnaire` — progress calculated
  from actual state with per-state/category counts, partial completion, stale-catalog warnings, and
  safe malformed-file handling.
- `review_answers` / `answers_by_category`, `review_answer`, `approve_answer`, `revoke_approval`,
  `answers_requiring_confirmation`, `stale_answers` / `find_stale_answers` — review, approval, and
  catalog-alignment operations.
- Source-of-truth: profile/preferences-backed questions are displayed with explicit
  `origin="profile"`/`"preferences"` and `authoritative_source`; identity/simple preference edits
  update authoritative services without creating duplicate Answer Bank entries; structured profile
  sections remain profile-editor-managed and only back free-text answers (typed mappings stay
  unanswered with a clear unsupported-mapping diagnostic); legal/immigration/work-authorization/
  compensation/demographic questions have no profile source and are never auto-populated (salary
  preferences remain preferences-service data and never populate compensation answers).
- `answer_bank_service` uses authoritative catalog policy (`resolve_answer_policy`) for add/update/
  approve/alias/canonical-ID paths and `answer_for_application`; metadata can only add/restrict,
  preserving sensitivity labels and never weakening restricted policy. Conditional approvals store
  a parent-value dependency validated on every reuse/list/review/stale check; parent mutations
  reconcile revocations inside the serialized lock. Writes use atomic replacement under bounded
  cross-thread/cross-process sidecar locks with lock order `profile.json` → Answer Bank;
  `/api/answers` rejects unsupported fields and application-scoped requests instead of silently
  storing them globally.
- Confirmation is a per-call backend boolean assertion; the local API cannot prove human intent.
  Phase 3 UI must provide explicit question/value-bound confirmation; legacy manual Answer Bank
  restricted writes remain a documented non-reusable compatibility exception.
- Direct out-of-band filesystem edits bypass service invalidation notifications: mismatched current
  states fail closed at reuse, but a transient external false→true edit restoring the exact old
  value is not detectable without a durable journal/watcher (documented limitation).
- Approval integrity uses deterministic SHA-256 fingerprints in `answer_approval_service.py`. They
  provide content-integrity checking, stale-metadata detection, and binding verification, not
  cryptographic tamper-proofing: there is no secret key, HMAC, or signature, so an attacker able to
  modify both stored data and the stored approval/fingerprint records can forge a matching record.
  Approval validity is re-evaluated against current data at every read/use point.
- Persistent skip state lives at `career/answers/questionnaire-progress.json`; catalog definitions
  stay read-only in `question_catalog.json`.

### `answer_bank_service`

Preserves schema version 1 (`version`, `updated_at`, `answers` as `question -> answer`) and the
existing matching algorithm (exact, normalized containment, token overlap). Approval metadata lives
in an optional top-level `metadata` map keyed by question, so legacy files stay readable and are
never auto-approved.

Optional Phase 1 metadata fields extend metadata without schema migration: `question_id`,
`original_question`, `category`, `answer_type`, `sensitivity`, `reuse_policy`, `source`
(`onboarding`/`application`/`manual`), `scope` (`global`/`application`), `catalog_version`,
`confirmed_at`, `reviewed_at`, `structured_value`, and `explicit_confirmation_required`.
`validate_answer_metadata(metadata, ...)` validates these fields. `add_question`/`update_answer`
accept optional keyword-only `metadata=`; `confirm_new_answer` forwards it. Metadata is preserved
across update/approve/revoke; editing resets approval and clears prior confirmed/reviewed dates.
Application-scoped metadata is modeled but rejected by the global bank writer (application-specific
answers stay in opportunity/workflow state in later phases).

Statuses:

- `approved` — explicitly approved by the user; may be reused automatically.
- `needs_review` — new, edited, or legacy unapproved answer; ask the user before use.
- `restricted` — legal/immigration/sensitive question not yet explicitly approved; requires
  explicit confirmation per use. Sensitive answers can be explicitly approved for exact,
  authorized reuse (content-bound approval); unapproved, edited, or revoked entries return to
  `restricted`. Sensitive metadata (`compensation`,
  `work_authorization`, `legal`, `voluntary_demographic`, or `per_application_confirmation` policy)
  also forces restricted handling even when the question wording does not match the regex.
  Authoritative catalog policy (`question_catalog_service.resolve_answer_policy`) applies across
  canonical IDs, question wording, and aliases on every entry point; metadata and updates cannot
  downgrade a restricted entry or weaken its stored sensitivity label. Catalog validation rejects
  cross-question ambiguous references and runtime resolution fails closed on ambiguity. Conditional
  approvals are bound to parent condition/value dependencies; parent mutations invalidate stale
  approvals transactionally and reactivation requires renewed approval. Writes are atomic under
  bounded cross-thread/cross-process sidecar locks (lock order `profile.json` → Answer Bank JSON).

Functions:

- `initialize(path=None, root=None)` — create an empty bank only if missing; never overwrite.
- `validate_answer_metadata(metadata, *, question=None, catalog_entry=None)` — validates optional
  metadata fields and sensitivity/reuse combinations.
- `add_question(question, answer, ..., *, metadata=None)` — add/replace; starts `needs_review` or
  `restricted`; optional catalog metadata is preserved.
- `update_answer`, `delete_answer`, `list_answers`, `count`.
- `find_similar(question, limit=3, approved_only=False, ...)` — ranked informational candidates
  with exact-match/authorization metadata (`exact_match`, `match_classification`,
  `reuse_authorized`, `auto_reusable`, `authorization_reason`). Only exact trusted matches with
  valid content-bound approval set `reuse_authorized=True`; `approved_only=True` filters to those
  authorized exact matches only.
- `retrieve_approved_answers(question, ...)` — exact trusted matches with valid content-bound
  approval only; lexical similarity alone never authorizes reuse.
- `answer_for_application(question, ...)` — returns an exact approved answer or
  `requires_confirmation: true` with unauthorized pending candidates and a next step.
- `confirm_new_answer(question, answer, approve=False, ..., *, metadata=None)` — save a user
  answer; only explicit `approve=True` approves it with content-bound approval (sensitive
  entries keep restricted metadata and can be explicitly approved under the same exact-content
  policy).
- `attach_answer_metadata(question, metadata, ...)` — merge validated optional metadata into an
  existing answer without changing its value; preserves approval when valid and revokes it if
  merged metadata requires restricted handling.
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
- `redact_secrets(payload)` — recursive redaction of secret-looking keys/strings for safe logging
  (preserves the non-secret domain key `work_authorization`).
- `redact_text(value, root=None)` ? the single string-output boundary (also used by CLI adapters,
  the API/server, and persisted diagnostic fields). Recognizes the supplied profile root, then
  redacts POSIX paths (case variants, spaced/dotted components, special characters, application/
  profile roots), Windows drive/root-relative/extended (`\\?\`) paths, UNC paths (backslash and
  forward-slash, spaced server/share names, share roots), local/remote `file://` authorities and
  paths, and local filesystem paths embedded in non-HTTP URI schemes or HTTP(S) query/fragment
  values. Ordinary remote HTTPS URL path components and unrelated query parameters are preserved.
  Also redacts embedded URL credentials, bearer/non-Bearer authorization tokens and multi-parameter
  authorization headers (Digest/custom parameters), quoted/escaped/unterminated credential values,
  plain secret assignments, and sensitive query parameters while preserving sentence punctuation
  and actionable diagnostic text. Unquoted paths containing spaces are inherently ambiguous:
  scanning continues through the candidate until a structural delimiter, line break, or another
  recognized absolute path, which can consume adjacent prose; quote paths or separate them with
  reliable punctuation when preserving the suffix matters.
- `redact_sensitive(payload, root=None)` — recursive redaction for diagnostic payloads/responses
  and terminal adapter JSON output (paths, credentials, and secret keys); `redact_secrets` shares
  the quote-aware credential assignment and sensitive-query handling.

### `runtime/cli_privacy.py` (shared CLI boundary)

- `RedactingArgumentParser`, `redact_io`, and `run_safely` wrap every reachable CLI entry point's
  stdout, stderr, JSON/text output, argparse diagnostics, unhandled exceptions/tracebacks, and
  startup errors with profile-root-aware redaction while preserving exit codes and meaningful
  diagnostics. Direct service calls redact diagnostic/error strings with root context; operational
  path fields needed for file operations remain functional and are redacted at external API/CLI/
  server boundaries.

## Full-JD matching services (Phase 5)

The matching engine is independent of the title-only scanner prefilter and the legacy 65/35 PDF
match score (`scripts/tailoring/match_score.py` is preserved for the tracker's `Match %` column).
Future UI/API can call these directly; `scripts/runtime/match_job.py` is the thin terminal adapter.

### `jd_analysis_service`

- `analyze_job_description(text, title=..., company=..., location=..., url=..., job_id=..., employment_type=...)`
  returns a cached, reproducible analysis with:
  - `role`: title, company, location, work_mode (`onsite`/`hybrid`/`remote`/`unknown`),
    employment_type, seniority, URL, job ID.
  - `required` / `preferred`: `items`, unique `skills`, `tools`, `experience`, `domain_knowledge`,
    `education`, `certifications`, `responsibilities`, `industry_experience`; explicit
    "required"/"preferred" wording overrides a section heading.
  - `potential_constraints`: location, travel, work_authorization, sponsorship, clearance,
    employment_type lists plus `constraint_items` carrying required/preferred section context.
  - `unspecified`, `analysis_notes`, `analysis_completeness` (`complete`/`partial`/`missing`) and
    `analysis_complete`. Missing text produces `missing`, never invented requirements.
- `analysis_for_job(job)`, `terms_in(text, vocabulary)`, `clear_analysis_cache()`.
- Repeated identical JD/metadata inputs are served from an in-memory cache of isolated copies.

### `candidate_evidence_service`

- `build_candidate_evidence(profile, resume_text="", approved_answers=None, root=None)` builds
  verified evidence from the confirmed profile sections, optionally supplied confirmed master
  resume text, and only **approved** Answer Bank entries. Unconfirmed resume-review artifacts,
  legacy `data/`, and unapproved answers are never read or promoted.
- `load_candidate_evidence(root=None, ...)` reads the resolved profile (honoring
  `JOB_AGENT_PROFILE_DIR`) and approved answers; incomplete profiles remain usable as missing
  evidence without crashing.
- Evidence includes terms/domain terms/tokens, skills, titles, employers, education,
  certifications, standalone projects, normalized structured `experience` (roles with nested
  projects), explicit `experience_years` (only when stated in the profile), sources, and warnings.
  Role and project details are each flattened once (no duplicate evidence); project terms remain
  searchable, project dates never become employment dates, and missing explicit years are not
  inferred from project or employment timelines. Missing skills are missing evidence, not proof
  of lack.

### `matching_service`

- `evaluate_job(job, profile=None, preferences=None, candidate_evidence=None, analysis=None, root=None)`
  returns structured results: job/title/company/location/URL, `tier` (`A`/`B`/`C` or `None` for
  incomplete), `tier_label`, `match_score`, `analysis_completeness`, `status`
  (`Complete`/`Needs confirmation`/`Incomplete analysis`/`Needs profile`), `confidence`,
  `strong_matching_qualifications`, `partially_matching_qualifications`,
  `transferable_experience`, `missing_qualifications`, `mandatory_requirement_gaps`,
  `preferred_qualification_gaps`, `potential_constraints`, `items_requiring_confirmation`,
  `preference_mismatches`, `constraint_evaluations`, `score_breakdown`, `jd_analysis`,
  `candidate_sources`, `candidate_warnings`, `needs_confirmation`, `hard_constraint`, and a clear
  `explanation`.
- Tier A (Strong) requires strong mandatory coverage with at most one core gap and adequate
  responsibility evidence; Tier B (Potential) has meaningful mandatory/transferable alignment;
  Tier C (Weak) has major mandatory evidence gaps or a hard constraint/exclusion. Preferred gaps
  never force a weak tier, and title differences are never scored.
- Scoring: required components are weighted `skills .35`, `responsibilities .25`, `domain .15`,
  `experience .15`, `education .05`, `certifications .05` (only categories present in the JD are
  applicable); evidence weights are direct `1.0`, transferable `0.6`, partial `0.3`, missing `0`.
  Preferred coverage contributes 15% when present; soft preference mismatches subtract 10 each
  (max 30); the full component/weight breakdown is returned. Repeated keywords are deduplicated,
  benefits/about text is ignored, and JD length is not rewarded.
- Legal/immigration constraints never infer candidate status: missing profile authorization or
  clearance is `Needs confirmation`; an explicit profile contradiction or explicit configured
  `hard_exclusions` can produce `hard_constraint: true` and Tier C. Soft preferences
  (`target_titles`, `locations`, `work_modes`, `employment_types`, `salary_floor`, `exclusions`)
  reduce ranking score rather than hard-eliminating.
- `rank_jobs(jobs, ...)` returns all evaluated jobs sorted A > B > C > incomplete, then score, then
  fewer preference mismatches, with deterministic tie-breakers and per-job `ranking.reason`.
  `rank_jobs_report(jobs, ...)` returns `{ranked, omitted, filters, ranking_explanation}` so
  configurable `tiers`/`min_score`/`include_incomplete` filters are explicit and never silently
  discard jobs.
- `load_job_folder(folder)` reads `job-description.md` plus optional `tailoring.json`/`job.json`
  metadata; `explain_ranking(results)` formats ranking reasons.

### Matching terminal examples

```powershell
python scripts/runtime/match_job.py analyze --jd path/to/job-description.md --title "ADAS Validation Engineer"
python scripts/runtime/match_job.py evaluate --jd path/to/job-description.md --title "ADAS Validation Engineer" --company "Fixture Motors"
python scripts/runtime/match_job.py evaluate --job-folder my_profile/applications/history/current/Job_Folder
python scripts/runtime/match_job.py rank --job-folder folder1 --job-folder folder2 --tiers A,B
python scripts/runtime/match_job.py rank --jobs-json jobs.json --text
```

`fresh_scan.py --include-adjacent` surfaces related-title postings (`ADJACENT`) for full-JD review
while preserving the existing strict tester-title policy as the default. Missing job descriptions
are reported as incomplete analysis, never as Tier C.

### End-to-end workflow terminal examples

```powershell
python scripts/runtime/workflow.py discover --postings postings.json --include-adjacent
python scripts/runtime/workflow.py attach-jd <key> --jd path/to/job-description.md
python scripts/runtime/workflow.py review --text
python scripts/runtime/workflow.py inspect <key>
python scripts/runtime/workflow.py select <key>
python scripts/runtime/workflow.py prepare-resume <key>
python scripts/runtime/workflow.py review-resume <key> --approve
python scripts/runtime/workflow.py review-question <key> "Do you require sponsorship?"
python scripts/runtime/workflow.py answer-question <key> "<question>" "<answer>"
python scripts/runtime/workflow.py confirm-question <key> "<question>" --approve
python scripts/runtime/workflow.py questions-reviewed <key> --confirm
python scripts/runtime/workflow.py submission-review <key>
python scripts/runtime/workflow.py approve-submission <key> --approve
python scripts/runtime/workflow.py record-submission <key> --confirm
python scripts/runtime/workflow.py follow-up <key> --note "Recruiter screen booked"
python scripts/runtime/workflow.py status
```

`--approve`/`--confirm` flags are explicit human actions; no command clicks a browser or submits an
application on its own.

### Local UI startup

On Windows, double-click `Start Job Agent.bat` in the repository root (it resolves its own folder
including paths with spaces, prefers `.venv`, then `py -3`, then `python`, and keeps the terminal
open until the server stops). Or start it manually:

```powershell
python scripts/runtime/ui_server.py
# opens http://127.0.0.1:8765 in your default browser automatically
# --no-browser, --port N, or --profile-dir PATH are server-side options
```

The UI talks only to the local `/api/*` endpoints above; it never receives the profile root path,
raw local paths, or credentials/secrets. Discovery uses the approved company list and existing
`fresh_scan` adapters (network); no sample jobs are generated.

## End-to-end workflow service (Phase 6)

`workflow_service.py` coordinates the existing services without duplicating matching, Answer Bank,
tailoring, or tracker logic. State is persisted atomically in `my_profile/runtime/workflow.json`
(honoring `JOB_AGENT_PROFILE_DIR`/explicit `root`); job folders remain under
`applications/history/current/<Company>_<Title>_<JobID>_<date>/`, and generated documents use the
existing `generated/resumes/` and `generated/cover-letters/` locations.

Main functions:

- `discover_jobs(root=None, postings=None, *, include_adjacent=False, max_days=7, today=None,
  require_fresh=True, jd_fetcher=None, scanner=None, companies=None, ...)` — normalizes postings
  and filters by approved company list, configured exclusions, freshness, title policy
  (primary/adjacent/--include-adjacent), within-scan duplicate identity, and safe normalized
  duplicate detection (tracker + job-folder metadata + existing opportunity identity). Identity
  prefers reliable source job IDs, requires sufficiently specific URLs (generic careers pages and
  query-only listing URLs do not merge jobs), preserves meaningful URL fragments, resolves tracking
  variants, rejects conflicting IDs/titles/locations, and does not fall back to weak company+title
  matching when only one side has a reliable job ID (only a matching specific URL can confirm that
  case); tracker and folder matching use the same policy. Retrieves JD via
  `jd_text`/`jd_path`/`jd_fetcher` unless an existing entry has a reusable/manual JD; calls Phase 5
  matching; ranks opportunities and returns `{opportunities, omitted, filtered, warnings, quality,
  counts}` where each opportunity carries current `freshness` labels. Rescans are idempotent across
  URL variants and update the same entry; manual JDs are preserved; malformed/incomplete records are
  counted without inventing dates/URLs; warnings/errors and caller-supplied `scan_report` warnings
  are redacted before return/persistence. Missing JD remains `Incomplete analysis`, not Tier C;
  source and original URL are preserved. Submitted/follow-up opportunities are protected: rescans
  never overwrite their stored job/JD/match snapshot or regress state, and changed post-submission
  JDs are appended to `post_submission_changes` for review.
- `attach_job_description(root, key, jd_text/jd_path, source="manual", filename="")` — validates
  plain filenames/service-level extension, attaches or refreshes a complete JD, preserves source
  metadata, stores `jd_meta` (including `fingerprint`), and re-evaluates/reranks without losing
  other workflow state; failures leave state unchanged and errors are redacted. Changing the JD,
  including the first attachment to a missing-JD opportunity or rescan supplying the first JD,
  invalidates resume, per-question, legal-confirmation, and submission approval gates (confirmation
  records are tied to the JD fingerprint). On submitted/follow-up opportunities the historical
  snapshot is preserved and the change is recorded separately with `snapshot_preserved: true`.
- `load_workflow_state` validates the complete state structure strictly: `order`, `opportunities`,
  `filtered`/`omitted` dictionary items, `last_discovery` nested filters/warnings/quality/scan-report
  fields, required match keys (`job`, `tier`, `match_score`, `preference_mismatches`), nested
  job/ranking/score-breakdown/constraint-evaluation types, resume, submission, questions, history,
  legal confirmations, and JD metadata. `null` nested containers and malformed top-level structures
  are invalid. The original `runtime/workflow.json` is preserved as a hash-named
  `workflow.corrupt-<hash>.json` backup using lock-protected unique temp files; valid sibling
  entries, order, and history remain active when a malformed top-level field or entry is recovered,
  malformed top-level fields reset safely, and malformed keys return controlled
  unknown-opportunity errors. `is_submission_protected(entry)` is the single canonical
  submitted/follow-up check (including `submission_review` transition protection).
- `review_opportunities(root, tiers=None, min_score=None, include_incomplete=True,
  show_omitted=True)` / `render_review_text` / `inspect_opportunity` — structured + terminal review
  with title/company, location/work mode, URL, tier/score, completeness, strong/transferable/
  missing/preferred gaps, confirmation items, rank and explanation. Tier B/C/incomplete results are
  never hidden by default; explicit filters return omitted/filtered entries.
- `select_opportunity` — selects a job and creates its job folder with `job-description.md` and
  `match-analysis.json`.
- `prepare_resume(root, key, builder=None, render=True)` - writes `tailoring-brief.json` from only
  verified candidate evidence (including structured experience roles/nested projects) + structured
  match analysis, validates `tailoring.json` rejects technical terms absent from verified evidence
  and supports `experience_project_order` for selecting/reordering verified role projects,
  snapshots every distinct valid generated PDF path
  under the job folder's `versions/<unique-timestamp>/` before regeneration (root folder files keep
  their basename; generated copies go under short `resumes/`/`covers/` subfolders), and delegates
  PDF generation to the existing `scripts/tailoring/build_all.py` (or an injected builder).
  Failures restore every affected overwritten copy byte-for-byte, remove newly created stray PDFs,
  preserve previous state/approval, redact errors, and return recovery guidance.
  `approve_resume(..., approve=True)` records explicit user review. `tailoring-brief.json`
  verified evidence includes structured `experience` roles with nested projects;
  `experience_project_order` is a global exact/case-insensitive allowlist for verified role
  projects (preserving listed order under each role; unknown names fail validation; empty/omitted
  uses automatic relevance order; duplicate nested projects deduped). Generator precedence:
  confirmed profile employment records (flat strings/dicts, nested roles, or mixed) are always
  authoritative for Professional Experience; legacy `tailoring-base.json` `EXPERIENCE` HTML is
  used only when no confirmed employment records exist. Legacy `PROJECTS`/`project_order`/`EDUCATION`
  configs remain supported separately, and duplicate project output is suppressed across sections.
  `verify_pdf.py` verifies every expected employment record independently (including flat roles and
  roles with no selected projects), checks role/project dates, details, duplicates, and
  associations in PDF text plus rendered HTML/DOM when supplied by `build_all.py`.
- `review_question`, `save_question_answer`, `confirm_question_for_job`,
  `approve_question_answer`, `edit_question_answer`, `mark_questions_reviewed` — Answer Bank
  integration through `unified_answer_service`: only exact trusted matches with valid content-bound
  approval are authorized; lexical candidates are informational and require user confirmation, new
  answers start `needs_review`, and restricted/legal questions require explicit per-use
  confirmation and are never auto-answered. Per-job confirmations require an explicit answer (or a
  real existing application-scoped answer) plus the current JD fingerprint and
  `requires_user_confirmation: false`; restricted confirmations stay `confirmed_for_job` with
  `auto_reusable: false`; proposals/stale confirmations clear confirmation flags and fingerprints;
  unresolved checks reject stale `confirmed_for_job` records and legacy confirmations without
  valid content-bound approval.
- `confirm_legal_constraint(...)` — explicit confirmation of a legal/eligibility constraint tied to
  the current JD fingerprint; never inferred or auto-approved; stale fingerprints block submission.
- `submission_review` / `approve_submission(approve=True)` / `record_submission(confirm=True)` —
  submission summary and blockers, explicit human approval required before any submission recording,
  no browser/automatic submission, idempotent tracker update via existing tracker schema; tracker
  unavailable preserves workflow state and can be synced later. `follow_up` records
  `Follow-up / completed`. Every workflow mutation path (`select`, tailoring
  brief/config/generate/approve/reject, question review/answer/edit/approve/confirm/reviewed, legal
  confirm, submission approve) refuses submitted/follow-up records with `{ok: false, locked: true,
  code: "submission_locked"}` without changing state or PDFs; only follow-up notes and tracker sync
  are allowed.
- `workflow_status` — compact state overview.

Workflow stages: `Discovered`, `Analyzed`, `Ready for review`, `Resume prepared`,
`Application questions reviewed`, `Ready for submission`, `Submitted by user`,
`Follow-up / completed`. Existing `guard.py`, `presubmit.py`, `archive.py`, CAPTCHA handoff, and
Answer Bank approval rules remain authoritative.

## Company scanning service (Phase 8–9.2)

`scanning_service.py` wraps the existing `scripts/scan/fresh_scan.py` board adapters for the UI.
Board HTTP helpers use bounded timeouts (`HTTP_TIMEOUT`), capped retries (`HTTP_RETRIES`, capped by
`HTTP_MAX_RETRIES` with one backoff for timeouts/5xx/connection failures), per-board request/time
budgets, response-size limits, and optional diagnostics dictionaries; valid empty boards return
`[]`, while unreachable/malformed/partial responses carry diagnostics/warnings. Pagination caps
(Rivian 600 records, m-cloud 1000 records, HawkSearch 40 pages) and later-reduced expected page
counts report partial results with warnings. Scanning service also enforces an overall scan
deadline. Diagnostics/errors and caller-supplied scan warnings are redacted through
`privacy.redact_text`/`redact_sensitive` before persistence or return.

- `company_scanner_info(root=None, companies=None)` — adapter availability plus persisted
  last-check/last-success/last-partial status and per-source details for the approved company list
  without network calls.
- `scan_approved_companies(root=None, companies=None, fetcher=None, max_workers=4)` — fetches
  postings for each approved company, reports `scanned`/`unscanned`/`unreachable` plus
  `scan_state` (`success`/`empty`/`partial`/`malformed`/`failed`/`unsupported`), warnings,
  malformed/incomplete counts, record issues, attempts, retry/request diagnostics and timestamps;
  preserves each posting's normalized company/source metadata, isolates failures per company/spec,
  and persists per-source history to `runtime/scan_status.json` when `root` is provided. Updates
  are serialized with `storage.file_lock` and merged under the lock so concurrent scans do not lose
  history; corrupt status files are preserved as `scan_status.corrupt-<hash>.json`. Last fully
  successful timestamps are separate from `last_partial_at`; partial/failed checks preserve prior
  last-success timestamps. `fetcher` is injectable for offline tests (optional `diagnostics=`
  keyword supported). Companies without an adapter are reported as unsearched (`unscanned`), and
  unsupported-only scans return status `unsupported`.

`job_normalization.py` supplies shared pure helpers used by scanning/workflow/API:
`normalize_posting`, `canonical_url` (fragment-preserving, unambiguous tracking-param removal),
`is_specific_job_url`, `clean_text`, `company_key`, `normalize_date` (unambiguous slash/ISO/text
dates; ambiguous dates return empty), `job_identity_keys`, `identity_match_kind`/
`jobs_identity_match` (contextual safe identity policy), normalized job-ID/title/location helpers,
and `freshness` (fresh/stale/unknown; future dates are unknown). `storage.file_lock` is a
reusable non-reentrant in-process + OS sidecar lock helper used for serialized state updates.

Related small service extensions: `preferences_service.add_approved_company` /
`remove_approved_company` maintain the approved list without duplicates; `tracker_service.list_
applications` and `valid_statuses()` provide read-only tracker rows and supported status values;
`workflow_service` adds `save_tailoring_config` (validate a reviewable config against verified
evidence and store `tailoring.json`), `ensure_tailoring_brief`, `reject_resume`,
`tailoring_workspace`, `generated_documents` (including invalidation and preserved
`previous_versions` metadata), and `resolve_document`. `discover_jobs` accepts an optional
`scan_report` stored under `last_discovery` along with `quality` record diagnostics and exposes
protected post-submission records via `post_submission_changes`/`post_submission_review_required`.

## Local UI API adapter (Phase 7–8)

`ui_api_service.py` is a small JSON API adapter used by `scripts/runtime/ui_server.py`; it calls
the existing services, validates all browser inputs, keeps the active profile root server-side,
rejects browser-supplied path fields, and strips paths/credentials from responses.

- `startup_state(root=None)` — first-screen routing from existing profile/readiness services without
  writing: `onboarding` (welcome/resume/review/profile/answers/preferences/readiness steps),
  `main` when profile + resume tailoring readiness are Ready, or `recovery` for invalid profiles.
- `initialize_onboarding` — explicit POST `/api/onboarding/init`; idempotent and preserves existing
  files. Lifecycle endpoints: `/api/startup`, `/api/profile`, `/api/readiness`,
  `/api/resume/status`, `/api/resume/review`, `/api/resume/upload`, `/api/resume/confirm`,
  `/api/answers` plus `/approve` and `/revoke`, `/api/preferences`, `/api/tracker/init`.
- Resume upload accepts JSON `{filename, content}` where content is base64; validates extension
  (PDF/DOCX/TXT/MD), non-empty content, plain filename without paths/traversal, and configurable
  size limit (10 MB default); writes only to a temporary directory and delegates preservation/
  extraction to `resume_service`. Re-uploading replaces only an unconfirmed pending review,
  returning `replaced_pending: true`; a confirmed master resume remains protected with HTTP 409
  and explains that a separate explicit replacement process is required. Editable review uses
  `resume_service.update_review_artifact`
  (allowed fields only, forbidden identifiers rejected, never confirms); confirmation requires
  explicit `{"approve": true}`.
- Answer Bank add ignores browser-provided approval state and always saves through
  `add_question` (needs_review/restricted); approve/revoke go through answer_bank_service and
  restricted approval is refused. Preferences validate via `validate_preferences` and save via
  `save_preferences`; profile saves validate via `profile_service.validate_profile`.
- Phase 8–9 discovery: `GET /api/discovery` (approved companies + scanner availability,
  persisted last-check/last-success/per-source status, preferences/exclusions, last scan),
  `POST /api/discovery/run` (`include_adjacent`, `max_days` 1–30; injectable scan fetcher for
  tests; returns scan outcomes, malformed/incomplete counts, diagnostics and posting-quality
  counters), `POST`/`DELETE /api/companies`. `GET /api/opportunities` returns matching-service
  review summaries (including source, freshness, JD metadata) plus omitted/filtered entries
  (compact filtered entries never expose JD text); optional `tiers`, `include_incomplete`,
  `min_score` query filters preserve omitted results. `GET /api/opportunities/<key>` returns job,
  original JD, JD completeness/provenance, freshness, match evidence, constraints, legal
  confirmations, tailoring state, questions, submission, history, documents, and verified-evidence
  metadata. `POST .../jd` on a submitted/follow-up opportunity preserves the submitted snapshot and
  reports `snapshot_preserved`/`post_submission_change` instead of overwriting history; all JD
  attach errors and diagnostics are redacted. Locked submitted/follow-up mutation attempts return
  HTTP 409 with code `submission_locked` and leave persisted state and generated PDFs unchanged.
- Phase 8–9 JD/tailoring: `POST /api/opportunities/<key>/jd` accepts `jd_text` (max 200,000 chars)
  or an uploaded `{filename, content}` PDF/DOCX/TXT/MD (plain-name, base64, size validation) and
  delegates to `workflow_service.attach_job_description` with manual/upload provenance; failures
  leave stored state intact and successful changes report `jd_changed`/
  `approvals_invalidated`/provenance fingerprint.
  `POST .../tailoring/brief`, `.../config`, `.../generate`, `.../approve` (explicit
  `approve: true`), `.../reject`; `GET .../tailoring`, `.../documents`. Generated PDFs are served
  by `GET /api/opportunities/<key>/documents/<name>` (inline or `?download=1`) after basename and
  profile-directory allowlist checks; master resume bytes are never modified.
- Phase 8 questions/workflow: `POST .../questions/review`, `answer` (always saves through
  `save_question_answer(approve=False)`; browser-supplied approval ignored), `edit`, `approve`
  (explicit `approve: true`), `confirm` (explicit per-use `approve: true`; restricted questions
  stay restricted in the Answer Bank), `reviewed` (explicit `confirm: true`, returns blockers),
  `.../legal/confirm` (explicit `approve: true`), `GET .../submission`,
  `.../submission/approve` (explicit `approve: true`), `.../submission/record` (explicit
  `confirm: true`), `.../follow-up`. No endpoint submits an application or bypasses CAPTCHA/guards.
  The workspace UI mirrors backend validity checks (JD fingerprints for legal/question
  confirmations) and hides mutation controls for submitted/follow-up records while leaving
  follow-up notes and tracker sync available.
- Phase 8 tracking: `GET /api/applications` merges workflow records and tracker rows (matched by
  job ID/URL or company+title), returns tracker statuses/summary and workflow stages;
  `POST /api/tracker/update` validates statuses/notes via `tracker_service.update_application`;
  `GET /api/dashboard` derives counts/review items/follow-ups/activity only from stored services
  and returns honest empty states; `GET /api/resumes` lists master vs tailored documents with
  preview/download URLs (no local paths).
- `dispatch(method, path, payload, root=None, max_upload_bytes=..., scan_fetcher=None,
  resume_builder=None)` returns `(status, JSON)` for the HTTP layer. Security: loopback binding,
  same-origin/Sec-Fetch checks for mutations, no CORS headers, strict CSP/nosniff/frame-deny/
  no-store headers, request body size limits, allowlisted static assets with path-traversal
  rejection, no request-body logging, no arbitrary filesystem endpoint, server-side path/secret
  redaction (including error text), and no browser-supplied profile paths.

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
