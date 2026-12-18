# Job Agent

An autonomous job-search and application agent. OpenCode is the only supported AI coding and
orchestration environment: it supplies the shell, file access, a visible browser through the
Playwright MCP server, and mail access, while the Python scripts in `scripts/` do the deterministic
work.

This repository is a reusable template. It ships no personal profile, resume, credentials, or
application history: a clone starts empty and each user onboards their own copy.

## Privacy

Personal data belongs under `my_profile/`, which is gitignored by one parent rule:

```
my_profile/
  profile.json        legal name, contact, work authorization, preferences
  career/
    resume/           master resume, master cover letter, tailoring base
    answers/          answers-bank.json
    preferences/      companies.md, companies.json, legal-blockers.json, prior applications
  applications/
    history/current/  in-progress job folders
    history/archive/  confirmed application folders
    tracker/          applications.xlsx
  generated/
    resumes/          generated resume PDF copies
    cover-letters/    generated cover-letter PDF copies
  runtime/            state, hot slice, queue, event log, run lock, scan status, workflow state
  secrets/            optional portal credentials
```

One profile per clone. The default root is `my_profile/`; set `JOB_AGENT_PROFILE_DIR` to another
folder to use a different root. Path resolution creates no directories; a script creates one only
when it writes. The legacy `data/` tree is not read as a fallback and is not migrated automatically:
leave it untouched or move your own files manually. Both paths are gitignored and must never be
committed.

Why one parent rule: every profile file, generated document, runtime file, and secret is private, so
ignoring the whole directory protects new nested files without per-folder rules. Reusable templates
(`templates/`) and policy text (`AGENTS.md`, `agent/`) live outside the profile because they are
public and user-agnostic; profile facts belong in `my_profile/`, not in instructions. Never commit
`.env*` files, credentials, private keys, vault files, or generated documents.

The answer bank keeps schema version 1 at `my_profile/career/answers/answers-bank.json`. Query it
with `python scripts/runtime/answers.py find "<question>"` (add `--approved-only` for automatic
reuse) and save new answers with `answers.py add "<question>" "<answer>"`. New or edited answers
start as `needs_review`; only `approved` answers may be reused automatically. Legal, immigration,
sponsorship, salary, background-check, and other sensitive questions are `restricted` and always
require explicit user confirmation per use. A missing bank returns setup guidance rather than
invented answers. See [scripts/services/README.md](scripts/services/README.md) for the reusable
onboarding service interfaces used by the terminal helper and intended for the future UI/API.

A shared, read-only application question catalog lives at
`scripts/services/question_catalog.json` and is loaded/validated by
`scripts/services/question_catalog_service.py` (9 categories, 57 canonical questions, version
`1.0.0`). It contains question definitions, categories, aliases, answer types, sensitivity/reuse
policies, and profile/preferences source references — never personal answers or defaults. Answer
Bank entries may carry optional backward-compatible catalog metadata (`question_id`, category,
answer type, sensitivity, reuse policy, source, scope, catalog version, confirmation dates,
structured value) while legacy schema v1 files remain readable and unmodified until edited. See
[scripts/services/QUESTION_CATALOG.md](scripts/services/QUESTION_CATALOG.md) for the catalog
format, validation rules, and how to add questions or aliases. Phase 2 adds the guided questionnaire
backend services (`scripts/services/questionnaire_service.py`) and thin `/api/questionnaire...`
endpoints documented in
[scripts/services/QUESTIONNAIRE_SERVICE.md](scripts/services/QUESTIONNAIRE_SERVICE.md), including
answer validation/persistence (including explicit confirmation for restricted answers),
source-of-truth display/controlled updates (compensation never auto-populated and listing never
mutates salary preferences), persistent skip/progress and conditional-unavailable state,
review/approval helpers, authoritative catalog policy for Answer Bank aliases/canonical IDs, and
stale-catalog detection. The frontend questionnaire UI and application-question matching remain
deliberately deferred to later phases.

## Onboarding (terminal)

All onboarding commands accept an isolated profile root through `JOB_AGENT_PROFILE_DIR`; the
default is `my_profile/` in this clone. They create files only when missing and never overwrite
existing profile files, trackers, answers, or master resumes.

```powershell
# 1. Safe, idempotent profile structure + empty profile.json + empty answer bank
python scripts/runtime/onboarding.py init

# 2. Extract a resume into a review artifact; review it, then confirm explicitly
python scripts/runtime/onboarding.py resume "C:\path\to\master-resume.pdf"
python scripts/runtime/onboarding.py confirm-resume --approve

# 3. Optional job preferences and company list (companies.md)
python scripts/runtime/onboarding.py preferences set target_titles '["ADAS Validation Engineer"]'
python scripts/runtime/onboarding.py preferences validate

# 4. Answer Bank management and approval
python scripts/runtime/answers.py add "Willing to relocate?" "Yes"
python scripts/runtime/answers.py review
python scripts/runtime/answers.py approve "Willing to relocate?"

# 5. Explicit tracker initialization (never created by unrelated commands)
python scripts/runtime/onboarding.py tracker-init

# 6. Structured readiness report for the future UI/dashboard
python scripts/runtime/onboarding.py status --text
```

`onboarding.py resume` extracts only text present in the resume (PDF/DOCX/TXT/MD) into
`career/resume/resume-review.json` and preserves the original as the master resume without
overwriting an existing one. Extracted fields are not saved to `profile.json` until
`confirm-resume --approve`. Work authorization, sponsorship, immigration status, salary
expectations, and legal declarations are never inferred from a resume. `onboarding.py status`
reports each operation independently (`Ready`, `Missing`, `Optional`, `Needs review`, `Invalid`)
and never exposes profile values, answer text, or credentials.

## Full-JD matching

Beyond the title-only discovery prefilter and the legacy tailored-PDF `Match %` score
(`scripts/tailoring/match_score.py`, kept for tracker compatibility), the matching engine
analyzes the complete job description and compares it with the confirmed profile, approved Answer
Bank entries, and explicit job preferences. Reusable services are documented in
[scripts/services/README.md](scripts/services/README.md); the terminal adapter is
`scripts/runtime/match_job.py`.

```powershell
python scripts/runtime/match_job.py analyze --jd path/to/job-description.md --title "ADAS Validation Engineer"
python scripts/runtime/match_job.py evaluate --jd path/to/job-description.md --company "Fixture Motors"
python scripts/runtime/match_job.py evaluate --job-folder my_profile/applications/history/current/Job_Folder
python scripts/runtime/match_job.py rank --job-folder folderA --job-folder folderB --text
```

- **JD extraction:** role title/company/location/work mode/employment type/seniority; mandatory
  and preferred skills, tools, experience, domain knowledge, education, certifications,
  responsibilities, and industry experience; potential constraints (location, travel, work
  authorization, sponsorship, clearance, employment type). Repeated keywords are deduplicated;
  missing or partial descriptions are marked incomplete/partial rather than invented.
- **Candidate evidence:** only confirmed `profile.json` sections and explicitly approved Answer
  Bank entries are used (plus explicitly supplied confirmed master-resume text). Unconfirmed
  resume-review artifacts and unapproved answers are ignored. Evidence is classified as direct,
  transferable, partial, missing, or needs confirmation. Missing evidence is never treated as
  proof that the user lacks a skill or experience.
- **Tier A — Strong match:** strong mandatory coverage, at least adequate responsibility alignment,
  no hard constraint, and at most limited noncritical gaps. Preferred gaps do not force a lower
  tier.
- **Tier B — Potential match:** meaningful mandatory/transferable alignment with some core gaps or
  items needing clarification; still worth review. Adjacent experience and preferred gaps do not
  eliminate a role.
- **Tier C — Weak match:** major mandatory evidence gaps or an explicit hard constraint/exclusion,
  always with an explanation. A different job title alone never causes Tier C.
- **Scoring:** required component weights are skills 35%, responsibilities 25%, domain 15%,
  experience 15%, education 5%, certifications 5% (only categories present in the JD count);
  direct/transferable/partial/missing evidence weights are 1.0/0.6/0.3/0; preferred coverage is
  15% when present; soft preference mismatches subtract up to 30 points. Every result includes the
  component breakdown, weights, counts, and explanation; the score is reproducible and is not used
  to disguise missing information.
- **Hard vs soft:** soft preferences (`target_titles`, `locations`, `work_modes`,
  `employment_types`, `salary_floor`, `exclusions`) reduce ranking score and never auto-eliminate;
  explicitly configured `hard_exclusions` or an explicit profile contradiction on a legal
  requirement can make a hard constraint (Tier C). Unknown work authorization/sponsorship/clearance
  is always reported as `Needs confirmation`, never inferred or auto-rejected, and legal answers
  are never guessed.
- **Structured results and ranking:** each result includes job metadata and original URL, tier,
  score, analysis completeness, status, confidence, strong/partial/transferable/missing
  qualifications, mandatory and preferred gaps, constraints, items requiring confirmation,
  score breakdown, and explanation. `rank_jobs` orders A > B > C > incomplete then score then
  preference alignment; `rank_jobs_report` preserves explicitly filtered `omitted` jobs and
  explains why each ranked result is ordered where it is. Missing JDs are `Incomplete analysis`,
  never Tier C.
- **Discovery:** `scripts/scan/fresh_scan.py --include-adjacent` surfaces related-title postings
  (`ADJACENT`) for full-JD review while preserving the existing strict tester-title default,
  approved-company filtering, source adapters, dedupe/tracker/guard gates, and user exclusions.
  Approved Answer Bank/service and confirmed-profile rules from onboarding remain unchanged.
  Source fetches use bounded timeouts, capped retries, request/time budgets, response-size limits,
  and per-source diagnostics; valid empty boards, malformed/incomplete records, unsupported
  companies, partial source failures, and unreachable boards are reported distinctly, and each
  company/source keeps its last successful check in `runtime/scan_status.json` (partial checks are
  tracked separately). Duplicate checks prefer reliable source job IDs, require sufficiently
  specific (non-generic) URLs, preserve meaningful URL fragments, and never merge conflicting job
  IDs or clearly different titles; tracker and job-folder matching share the same safe identity
  policy. Stale or unknown-date postings are labelled as such rather than presented as fresh,
  ambiguous slash dates are not guessed, and diagnostics are redacted for local paths/query
  secrets before persistence/API exposure. Status updates are serialized with locks and corrupt
  status/workflow files are preserved with hash-named backups.

## Local graphical UI

A zero-dependency local web app covers the full workflow from onboarding through discovery,
opportunity review, tailoring, questions, explicit submission approval, and application tracking.
It uses vanilla HTML/CSS/JS served by Python's standard-library HTTP server and a small
loopback-only API adapter (`scripts/runtime/ui_server.py` + `scripts/services/ui_api_service.py`)
that calls the existing services. No frontend framework, cloud database, external AI API, or new
dependency is required, and the browser never chooses filesystem paths or receives
credentials/secrets.

**Windows one-click launcher:** double-click `Start Job Agent.bat` in the repository root. A
terminal window opens, the local server starts, and the default browser opens the UI
automatically. Keep the terminal running while you use the app and press `Ctrl+C` there to stop
it. The batch file resolves its own folder (including paths containing spaces), prefers the
project `.venv`, then `py -3`, then `python`, does not open a second browser tab, and reports
missing Python or unexpected server exit status clearly. It never creates profile files on
startup.

```powershell
# Manual start (uses the default profile root or JOB_AGENT_PROFILE_DIR)
python scripts/runtime/ui_server.py
# your default browser opens automatically at http://127.0.0.1:8765
# use --no-browser to only print the URL, or --port N to choose another port
```

The interface uses a light enterprise-style design system: Inter with Segoe UI/system-ui
fallbacks (no external font requests), a neutral surface palette with an indigo primary, a grouped
sidebar with local SVG icons, reusable cards/buttons/inputs/badges/empty states/confirm dialogs,
and responsive layouts for desktop, tablet, and mobile widths. All screens are backed by the same
services and human approval gates as the terminal workflow.

- **First-time routing:** `GET /api/startup` uses the existing readiness service as the source of
  truth and never writes/initializes silently. No profile → welcome/onboarding; profile initialized
  but no/incomplete resume → resume/review/profile step; unconfirmed review → review step; ready
  profile → main shell; invalid profile → recovery guidance with no overwrite.
- **Onboarding flow:** persistent navigator across all seven steps (Welcome, Resume, Review,
  Profile, Answer Bank, Preferences, Readiness) with URL-hash step routing (`#/onboarding/<step>`)
  for direct navigation, refresh persistence, and browser Back/Forward; step statuses and
  in-memory unsaved draft preservation across step changes. Welcome + explicit local profile
  initialization → resume upload (PDF, DOCX, TXT, MD; validated type/size; local-only; an
  unconfirmed pending resume may be replaced safely with rollback, while a confirmed master
  resume is preserved and never overwritten) →
  editable extraction review (contact, education, employment cards with nested projects and
  separate employment/project dates, skills, standalone projects, certifications; unconfirmed
  until explicit confirm; no invented or inferred legal/salary fields) → Answer Bank manager
  (add/edit/delete/approve/revoke; new answers start
  `needs_review`; restricted legal questions require per-use confirmation and cannot be approved
  for automatic reuse) → optional job preferences (target titles, locations, work modes,
  employment types, relocation, salary floor, exclusions, notice period, start date, cover letter
  tone; no invented defaults; backend validation) → readiness check (independent statuses for
  profile, resume tailoring, job scanning, Answer Bank reuse, application fill, preferences,
  tracker; optional tracker init; next steps).
- **Dashboard:** real readiness, last discovery scan, opportunity counts by tier, applications by
  workflow state and tracker status, follow-ups due from recorded tracker dates, items requiring
  user review, and recent workflow activity. Empty states are shown when no data exists; no
  metrics or activity are fabricated.
- **Find Jobs:** review/add/remove approved companies (with scanner-adapter availability, last
  check status/last successful check/last error and per-source details, plus explicit "unsearched"
  status when no adapter exists), view configured preferences/exclusions, choose strict tester
  titles (default) or adjacent titles, set posting age (1–30 days), and run discovery against
  approved companies using the existing `fresh_scan` board adapters. Results show Tier A/B/C and
  Incomplete opportunities from the matching service with JD completeness and source, freshness
  badges (fresh/stale/unknown), evidence, gaps, constraints, confirmation items, workflow stage,
  filters (tier, company, search, sort, show/hide incomplete), omitted/filtered entries with
  reasons, successful-empty vs failed source outcomes, malformed/incomplete record counts,
  partial/failure warnings, and last scan metadata.
- **Opportunity workspace:** job/company details, original JD text, JD completeness and provenance
  (source, filename, update time, character count, JD fingerprint), match score, tier, score
  breakdown, direct/transferable/partial/missing evidence, mandatory/preferred gaps, constraints
  and explicit per-application legal confirmations, tailoring status, application workflow
  status/history, questions, and documents. Paste or upload a complete JD to re-evaluate or retry;
  a failed retrieval leaves the opportunity and existing JD unchanged, re-scans preserve a manually
  attached JD, and changing the JD (including the first empty-to-complete JD attachment) invalidates
  stale resume/question/legal/submission approvals (confirmations are tied to the JD fingerprint).
  Submitted/follow-up opportunities are locked: rescans and attachments never overwrite their
  historical job/JD/match snapshot or tuned documents (service mutations return HTTP 409
  `submission_locked`, the workspace hides mutation controls, and only follow-up notes/tracker sync
  remain allowed), and any changed JD is recorded separately as a post-submission review flag.
- **Resume tailoring:** generate a tailoring brief from verified profile evidence (including
  structured employment roles and their nested projects), review recommended emphasis and "do not
  add" unsupported gaps, edit the reviewable tailoring configuration form (summary, skill groups,
  legacy project order, verified role-project selection/order, cover-letter paragraphs/company/
  address), validate terms against evidence, generate PDFs via the existing builder, preview or
  download them, and explicitly approve or reject the generated version. Whenever confirmed profile
  employment records exist (flat strings, flat dicts, nested roles, or mixed), they are
  authoritative for the generated Professional Experience section (one employer/role with optional
  projects underneath); legacy `tailoring-base.json` `EXPERIENCE` HTML is used only when confirmed
  employment is empty and is never combined with confirmed employment records. Master resume bytes
  are never changed; generated files live in the existing profile
  job/generated folders. Before
  regeneration every distinct existing PDF copy is archived under the job folder's `versions/`
  folder with collision-safe names; if generation fails, all overwritten copies are restored
  byte-for-byte, newly created stray PDFs are removed, and the master resume is never touched.
- **Application questions & Answer Bank:** per-opportunity question workspace with Answer Bank
  review suggestions, approved-only reuse, needs-review/restricted statuses, explicit per-use
  confirmation for restricted legal/immigration/sponsorship questions, explicit approval for
  eligible answers, saved answers defaulting to `needs_review`, and a reviewed marker blocked by
  unresolved questions.
- **Submission & human approval:** explicit approval of manual submission, clear instructions to
  submit in the user's own browser (never automatic, no CAPTCHA bypass), then explicit recording of
  the user's submission with a confirmation dialog, idempotent Excel tracker update, and follow-up
  notes. Existing `guard.py`, `presubmit.py`, CAPTCHA handoff, and legal rules remain authoritative.
- **My Applications & My Resume:** merged workflow/tracker records with search, filters and
  sorting, tracker status/note updates, workflow history, and follow-up information; My Resume
  distinguishes the preserved master resume from tailored documents linked to each job and
  supports preview/download without exposing local paths.
- **Security/privacy:** static files are allowlisted with path-traversal rejection; the API
  rejects browser-supplied filesystem paths/roots, validates all inputs server-side, checks
  same-origin requests for mutations, sends CSP/nosniff/frame-deny/no-store headers, and uses one
  shared redaction boundary for API responses, server JSON serialization, CLI stdout/stderr/text/JSON,
  exception tracebacks, and argparse messages. Redaction is root-aware when the profile root is
  known and strips POSIX paths (including case variants, spaced/dotted directory names, special
  characters, and application roots), Windows drive/root-relative/extended paths, UNC paths,
  local/remote `file://` URLs, embedded local paths in non-HTTP URI schemes and HTTP(S) query
  values/fragments, URL credentials, bearer/non-Bearer and multi-parameter authorization headers,
  quoted/escaped/unterminated credential values, and sensitive query parameters while preserving
  ordinary HTTPS URL path components, unrelated query parameters, sentence punctuation, and
  actionable diagnostic suffixes. Unquoted paths containing spaces remain inherently ambiguous and
  may consume adjacent prose; quoting or punctuation provides a reliable boundary. Generated
  workflow keys and folder names are derived from sanitized text with deterministic collision-safe
  digests, and legacy/raw tracker errors are sanitized on load/save and before output. The server
  independently applies recursive path/credential redaction. The UI serves generated PDFs only from
  approved profile directories after an allowlist check, never exposes vault/credentials, and
  preserves the Git-ignored profile root and `JOB_AGENT_PROFILE_DIR` isolation. Profile/resume
  content stays local except for discovery requests to company career boards. Every reachable runtime/tailoring/maintenance CLI entry point uses the shared CLI privacy boundary for stdout, stderr, argparse errors, exceptions, and tracebacks; direct service diagnostic/error strings are root-aware redacted while internal operational paths remain functional.

### Structured experience model and tailoring compatibility

Confirmed `profile.json` schema version 1 keeps legacy experience entries valid and extends an
employment record with an optional nested `projects` list:

```json
{
  "title": "Lead Software Validation Engineer",
  "employer": "Ford Motor Company (Contractor)",
  "dates": "February 2021 - Present",
  "details": ["Verified role-level responsibility"],
  "projects": [
    {"name": "FNV3 / FNV3.X", "dates": "January 2023 - Present",
     "details": ["Verified project-specific responsibility"]}
  ]
}
```

- **Resume review/profile editors** show one employment card per employer/role with employment
  dates at the role level and nested project cards underneath (project name, project dates, and
  project details). Projects can be added, edited, and removed independently; legacy string/flat
  records remain editable; unknown optional metadata on existing records is preserved.
- **Evidence/matching** flatten role-level and project-level details once each into verified
  evidence and preserve the structured relationship in `evidence.experience`. Project dates are
  never treated as employment dates and do not produce inferred years of experience.
- **Job-specific project selection:** `tailoring.json` accepts optional
  `experience_project_order` (comma-separated project names in the UI) as a global allowlist of
  nested project names. Matching is exact after whitespace/case normalization, preserves the
  listed order under each project's own employment role, never reassigns a project to another
  employer, retains all role details, and rejects unknown names with a clear error. Duplicate
  names/keys are ignored, duplicate nested project entries are deduplicated, and omitting the field
  (or leaving it empty) keeps all verified projects in automatic JD-relevance order. Legacy
  `project_order` stays separate and continues to select/reorder legacy `tailoring-base.json`
  `PROJECTS` entries only.
- **Generator precedence:** whenever confirmed profile employment records exist (flat string
  entries, flat dicts, nested-project roles, or a mix), the confirmed profile experience is
  authoritative for Professional Experience; the legacy `tailoring-base.json` `EXPERIENCE` HTML
  string is ignored for that resume (preventing duplicate or stale employment history). Legacy
  `PROJECTS`/`project_order`, `EDUCATION` when present, and existing legacy configurations keep
  working. Legacy `tailoring-base.json` `EXPERIENCE` HTML is used only when confirmed profile
  employment is empty. Repeated legacy project-order keys and nested projects with the same
  normalized identity as Professional Experience projects are emitted once, while distinct or
  similar project names remain.
- **PDF verification:** `verify_pdf.py` checks document length/name/template tokens and verifies
  every expected employment record independently (including flat roles and roles with no selected
  projects): title, employer, employment dates, role details, selected project names/dates/details,
  and employer→role→project association. It catches missing, wrong-date, duplicate, wrong-employer
  or wrong-role associations and project dates used as employment dates. `build_all.py` also passes
  the rendered resume HTML so structural DOM checks verify role/project hierarchy and reject
  duplicate project output across Professional Experience and Key Projects. `experience_project_order`
  errors are reported before generation and in workflow validation.
- **Testing:** run `python -m unittest -v tests.test_experience_architecture` for the focused
  end-to-end experience pipeline, then the full suite, `tests.test_ui_browser`, and
  `scripts/maintenance/validate_all.py` using temporary profiles only.

- **Limitations:** discovery requires network access to approved company boards; requests use
  bounded retries and failures are isolated per company, and companies without a scanner adapter
  are reported as unsearched. The existing workflow has no automatic JD fetcher, so JDs are
  attached/pasted (or retried through the manual attach/replace form) by the user for evaluated
  roles. PDF generation uses the existing `build_all.py` pipeline (Playwright + structured
  confirmed profile experience, or legacy `tailoring-base.json` HTML for legacy configurations)
  and surfaces failures honestly. The local server binds loopback only, has
  no authentication layer, and is intended for one user on one computer. Terminal workflow commands
  remain available.

UI backend details are documented in [scripts/services/README.md](scripts/services/README.md).

## End-to-end workflow

`scripts/services/workflow_service.py` coordinates the existing services; `scripts/runtime/workflow.py`
is the thin terminal adapter. State is saved atomically in `my_profile/runtime/workflow.json`, with
job artifacts in the existing job folder and generated files in the existing generated folders.
Stages are `Discovered` → `Analyzed` → `Ready for review` → `Resume prepared` →
`Application questions reviewed` → `Ready for submission` → `Submitted by user` →
`Follow-up / completed`. Failures keep completed work and return recovery guidance; resuming never
duplicates tracker entries. Submitted/follow-up records are locked from workflow mutations and
protected from rescan/attachment overwrite, with changed post-submission JDs recorded separately
for review. A corrupt `workflow.json` is preserved beside the runtime file as
`workflow.corrupt-<hash>.json` before recovery; malformed top-level fields and entries are validated
and isolated while valid sibling records/order/history stay active, with malformed nested match,
filtered, and discovery metadata rejected before list/ranking consumers run. Confirmation records
are bound to the current JD fingerprint so changing the JD revokes prior
resume/question/legal/submission approval gates.

```powershell
python scripts/runtime/workflow.py discover --postings postings.json --include-adjacent
python scripts/runtime/workflow.py attach-jd <key> --jd path\to\job-description.md
python scripts/runtime/workflow.py review --text
python scripts/runtime/workflow.py inspect <key>
python scripts/runtime/workflow.py select <key>
python scripts/runtime/workflow.py prepare-resume <key>
python scripts/runtime/workflow.py review-resume <key> --approve
python scripts/runtime/workflow.py review-question <key> "Do you require sponsorship?"
python scripts/runtime/workflow.py answer-question <key> "<q>" "<a>"
python scripts/runtime/workflow.py confirm-question <key> "<q>" --approve
python scripts/runtime/workflow.py questions-reviewed <key> --confirm
python scripts/runtime/workflow.py submission-review <key>
python scripts/runtime/workflow.py approve-submission <key> --approve
python scripts/runtime/workflow.py record-submission <key> --confirm
python scripts/runtime/workflow.py follow-up <key> --note "Recruiter screen booked"
```

- **Discovery to ranking:** approved-company/exclusion/freshness/title/duplicate filters (safe
  contextual identity: reliable job IDs, specific URLs, conflict/title/location checks, no weak
  fallback when only one side has a reliable ID; malformed/incomplete record accounting;
  stale/unknown-date freshness labels at review time) → complete JD retrieval
  (`jd_text`/`jd_path`/fetcher or `attach-jd`) → full-JD analysis → candidate evidence → Tier
  A/B/C/Incomplete evaluation → ranking with explanations. Listing metadata alone is incomplete,
  not a completed JD evaluation; original URL/source metadata are preserved, manual JDs survive
  rescans, and changing a JD revokes stale resume/question/legal approvals using JD fingerprints.
- **Review:** `review --text`/JSON shows title, company, location/work mode, URL, tier/score,
  completeness, strong/transferable/mandatory/preferred gaps, confirmation items and ranking
  explanation; B/C/incomplete are never hidden by default; filters/omitted are explicit. `inspect`
  shows the full analysis.
- **Resume tailoring:** `prepare-resume` writes a tailoring brief containing only verified evidence
  (including structured experience roles/nested projects) and gaps, rejects `tailoring.json` terms
  absent from verified evidence and unknown `experience_project_order` project names, keeps the
  master resume unchanged, and delegates generation to existing `build_all.py` (writing job-folder,
  generated, and verified copies). `experience_project_order` is a global exact/case-insensitive
  allowlist of verified nested project names (order preserved per role; unknown names rejected;
  empty/omitted uses automatic JD relevance; duplicate nested entries deduped). Legacy
  `PROJECTS`/`EXPERIENCE`/`EDUCATION`/`project_order` configurations remain supported and separate
  from confirmed-profile role project selection.
  resume/cover-letter locations). `review-resume --approve` records explicit user review; the match
  score cannot be inflated by inserting unsupported keywords.
- **Application questions:** `review-question` searches for similar questions, proposes only
  relevant approved answers with source, and requires user confirmation for unapproved/low-relevance
  keyword overlaps or restricted/legal questions. New answers start `needs_review`; explicit
  approve/edit/revoke is supported; restricted legal questions require per-use confirmation and are
  never auto-answered or auto-reused; stale confirmations tied to an older JD fingerprint stay
  blocked until reconfirmed.
- **Human approval and tracking:** `submission-review` lists blockers and application details;
  `approve-submission --approve` records explicit human approval; `record-submission --confirm`
  records the user's submission and idempotently writes the existing 12-column tracker row. The
  workflow never clicks Submit or bypasses `guard.py`/`presubmit.py`/CAPTCHA handoff.
  Missing/invalid tracker preserves workflow state with guidance and can be synced on retry.

## Operating constraints

- Background job discovery uses `scripts/scan/fresh_scan.py` only. The visible browser is opened only
  for a specific scanner candidate as the start of an application attempt, not for broad searching.
  Companies without a scanner adapter remain unsearched for that run.
- A visible CAPTCHA must be solved by the user; the agent never bypasses it. If unresolved, the
  application is recorded as manual-needed.
- `validate_all.py` is offline validation. It does not test the user's browser/mail authentication or
  prove that a live application can be submitted.

## Requirements

See [SETUP.md](SETUP.md) for installation and [PREREQUISITES.md](PREREQUISITES.md) for version
details. Install and authenticate the required tools before the first run. Run every Python helper
with the project virtual environment — `.\.venv\Scripts\python.exe` on Windows,
`.venv/bin/python` on macOS/Linux — because a bare `python` may be a global interpreter without the
pinned packages.

## How to start

1. Install OpenCode and open the repository root as the project.
2. Run `opencode mcp list` and confirm the `playwright` server is connected, and that your mail MCP
   server is available. The 8 skills in `agent/skills/` are loaded from `opencode.jsonc`.
3. Say **`start`**.
4. On the first run the agent walks you through **onboarding** (profile, work authorization,
   target roles, locations, answers bank) and builds your target company list.
5. Approve the company list. Applications follow the eligibility rules and mandatory two-pass review
   in [AGENTS.md](AGENTS.md).

## How to stop

- Say **`stop`** — the agent finishes or safely aborts the current form, saves state, and halts.
  The next `start` resumes from the verified checkpoint.
- Say **`I found a job`** — the agent stops permanently, summarizes stats, and asks whether to
  keep the setup for later.

## What you provide (one time)

- Your master resume and master cover letter → `my_profile/career/resume/`
- A user-configured mail server in OpenCode's own MCP config for narrowly scoped portal OTPs and
  application responses. Never commit mail credentials.
- Portal credentials, if needed, stay under `my_profile/secrets/`; reads are always masked. If a
  password cannot be entered safely through OpenCode, enter it manually.
- Work authorization, locations, salary, and target-company preferences during first-run onboarding;
  stored in `my_profile/profile.json` and `my_profile/career/`.
- The tracker workbook is created only on explicit request (`onboarding.py tracker-init` or
  `tracker.py init`) and stays local under `my_profile/applications/tracker/`.

## Layout

```
AGENTS.md         Core rules (the only policy file)
CHANGELOG.md      Test state after every maintenance phase
agent/            Canonical instructions - the only place to edit
  skills/           the 8 workflow skills (+ reference/ files loaded on demand)
  TOOLS.md          capability -> OpenCode tool map
  MODEL_POLICY.md   light vs heavy model tiers
  mcp.json          canonical MCP servers
scripts/          Executable helpers (no policy text)
  runtime/          boot, state, answers, onboarding, match_job, workflow, ui_server, tracker,
                    queue, sweep, events, creds, mail, guard, presubmit, checkpoint, migration,
                    archive
  services/         reusable onboarding/profile/answer-bank/preferences/tracker/readiness,
                    full-JD matching, company scanning, workflow, and local UI API adapter
                    (README.md documents the interfaces)
  ui/               static onboarding/main-shell assets (index.html, styles.css, app.js)
  scan/             fresh_scan
  tailoring/        gen, build_all, render_pdf, verify_pdf, match_score
  maintenance/      MAINTAIN.md, sync_adapters, context_report, validate_all, dry_run
templates/        resume.html, cover-letter.html (ATS-friendly)
tests/            contract + privacy tests and fixtures (never real data)
data/             Legacy local data (gitignored; not migrated or read)
my_profile/       Personal profile root (gitignored; one per clone)
```

## OpenCode configuration

`opencode.jsonc` registers the `agent/skills/` folder and the pinned Playwright MCP server. It is
generated from `agent/mcp.json`; never hand-edit it. After changing canonical files under `agent/`,
regenerate it:

```powershell
python scripts/maintenance/sync_adapters.py
```

The tests fail if `opencode.jsonc` drifts from `agent/mcp.json`.

## Switch model

Choose the cheapest model that can do the current task and follow `agent/MODEL_POLICY.md` for light
vs. heavy work. Checkpoints make mid-run model changes safe; models may not override hard rules or
guess unknown eligibility answers. After a switch, run
`python scripts/maintenance/validate_all.py`. See
[`scripts/maintenance/MAINTAIN.md`](scripts/maintenance/MAINTAIN.md) before changing the agent.

## Notes

- Follow the browser-only-for-a-specific-application and scanner-only discovery rules in `AGENTS.md`.
- Portal mail authentication is external to this repository; without it, OTP and response checks
  cannot be automated.
- Use the `start` flow as the supported workflow; Python scripts are helper tools, not a
  standalone application runner.
- Search is strictly limited to eligible automotive ADAS/AD validation roles.
- Before changing workflow instructions or helpers, run
  `python scripts/maintenance/validate_all.py` (tests + config + budgets + dry run).
- The session-control skill uses `python scripts/runtime/checkpoint.py init` for first-run state,
  `validate` to check a saved checkpoint, and `set-mode running|stopped` to atomically record
  lifecycle transitions.
