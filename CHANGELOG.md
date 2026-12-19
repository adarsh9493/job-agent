# Changelog

All notable changes to this project. Maintenance sessions follow the phase plan in the
maintenance brief; every phase records its test state here.

## [Unreleased] - architecture overhaul (branch `development/job-agent-overhaul`)

### Phase 9.8 - high-severity privacy blocker remediation

- **AUD-97-01 complete CLI boundary:** applied the shared `scripts/runtime/cli_privacy.py`
  redacting stream/parser/entry-point wrapper to every reachable CLI utility: all runtime scripts
  (`answers.py`, `archive.py`, `boot.py`, `checkpoint.py`, `companies.py`, `creds.py`, `events.py`,
  `guard.py`, `mail.py`, `migrate_state.py`, `presubmit.py`, `queue.py`, `state.py`, `sweep.py`,
  `tracker.py`, in addition to the workflow/match/onboarding/server adapters), tailoring helpers
  (`gen.py`, `render_pdf.py`, `build_all.py`, `match_score.py`, `verify_pdf.py`), `fresh_scan.py`,
  and maintenance entry points. Stdout, stderr, JSON/text output, argparse errors, missing-file
  errors, unhandled tracebacks, and startup paths are redacted with active profile-root context;
  original exit codes and diagnostics are preserved.
- **AUD-97-02 path scanner boundaries:** literal `?name=` and `#` components inside POSIX, Windows,
  UNC, and `file://` paths no longer truncate and leak suffixes; genuine query strings, fragments,
  and unrelated HTTPS URL paths remain intact. Repeated escaped backslashes in serialized JSON
  diagnostics are handled without corrupting JSON quoting.
- **AUD-97-03 remote file URLs:** `_redact_file_urls` now parses spaced/Unicode server authorities,
  spaced share names, nested paths, backslash/forward-slash variants, encoded components, and
  host-only remote authorities completely; ordinary HTTPS URLs are not misclassified.
- **AUD-97-04 direct service responses:** resume, tracker, and workflow service diagnostic/error
  strings are root-aware redacted, including resume extraction, tracker missing/read errors, and
  document build failures. Operational path fields required internally remain intact and usable;
  matching folder fields remain functional while external API/CLI layers continue to redact them.
- Added `tests/test_phase9_8_privacy_remediation.py` covering all runtime/tailoring/scan/maintenance
  entry points, parser/traceback/JSON/text behavior, AUD-97-02/03 scanner and URI cases, direct
  service responses, complete synthetic workflow integration, and H1/H2/H3/M1/M4/M5 regressions.

### Phase 9.7 - comprehensive privacy remediation and output-boundary hardening

- Redesigned the shared privacy boundary in `scripts/services/privacy.py`: root-aware path recognition;
  structural scanning that no longer truncates dotted components (`Dr. Smith`, `v1.2`) or special
  characters (`&`, `=`, `#`, `?`) inside legitimate path components; POSIX paths (including case
  variants, application/profile paths, and non-fixed roots), Windows drive and root-relative paths,
  UNC paths (backslash and forward-slash, spaced server/share names, and share roots), extended
  Windows paths (`\\?\` and `\\?\UNC\...`), and local/remote `file://` URL variants.
- Preserved ordinary HTTPS URL path components while redacting local filesystem paths embedded in
  query parameters/fragments. Redacted local filesystem paths in non-HTTP URI schemes (`vscode://`,
  `s3://`, `ftp://`). Avoided false-positive redaction of clearly prose directory references such as
  `/data directory` while keeping genuine path protection.
- Added a shared CLI output/exception boundary (`scripts/runtime/cli_privacy.py`) covering normal JSON
  and text output, argparse errors, startup/shutdown errors, unhandled exceptions, and redacted
  tracebacks for `workflow.py`, `match_job.py`, `onboarding.py`, and `ui_server.py`. All CLI emitters,
  API `_sanitize`/dispatch, and server JSON serialization pass the actual profile root into redaction.
- Sanitized legacy `tracker_error` values when loading/saving workflow state and before returning
  already-recorded submission data or API/HTTP/CLI outputs. Migrated old path-derived workflow keys to
  safe deterministic keys without changing legitimate existing keys; removed path/user fragments from
  generated keys and folder names and added collision-resistant deterministic suffixes when different
  sanitized titles collide.
- Updated readiness reports to sanitize fields with the resolved profile root and added independent
  synthetic Phase 9.7 tests covering F1-F14 across scanner, services, persistence, API, server, CLI,
  integration, idempotency, and identifier collision handling.

### Phase 9.6 - privacy output-boundary remediation

- Replaced English diagnostic-word path endings with structural scanning. A path span ends at a
  closing quote or bracket, sentence/structural punctuation followed by whitespace, a
  query/fragment delimiter, whitespace after a dotted final component or trailing separator,
  whitespace before another recognized absolute path, or the line ending. Ambiguous unquoted
  directory paths containing spaces consume adjacent prose rather than risk a path-fragment
  leak; quoting or separating the path preserves the prose. Phase 9.4/9.5 expectations for those
  ambiguous directory paths were updated to the conservative rule.
- Redacted UNC paths and remote `file://` authorities/paths. Ordinary HTTPS URL paths remain
  intact, and sensitive query parameters continue to be masked.
- Sanitized tracker errors before workflow-state persistence and independently at API and HTTP
  serialization boundaries. Error context remains available in redacted form.
- Routed workflow review, match ranking, and onboarding readiness text output through shared
  redaction, in addition to JSON output.
- Added regressions for audit findings AUD-95-01 through AUD-95-05: boundary-word path names,
  remote file URLs, UNC shares, tracker exception persistence/API output, and CLI text modes.

### Phase 9.5 - privacy scanner and authorization remediation (2026-12-16)

- **F-1 path boundaries:** `_scan_path_component` now accepts lowercase, mixed-case, uppercase, and
  repeated-space directory components after recognized path roots, stopping at a documented set of
  common diagnostic boundary words (for example `permission`, `denied`, `failed`, `copied`,
  `trailing`, `next`) so final directory paths without trailing separators redact fully while
  diagnostic prose is retained. Multiple paths remain independently redacted.
- **F-2 Authorization headers:** multi-parameter authorization schemes (Digest and custom
  `name="value"` parameter lists) are scanned parameter-by-parameter with escaped-quote and
  unterminated-value handling and redacted conservatively as a whole value, preserving the header
  name and trailing unrelated diagnostics. Single-token schemes (Bearer, Basic, Token, custom) keep
  their existing boundary behavior.
- **F-3 local file URLs:** local `file:///...` POSIX and Windows file URLs are recognized separately
  from ordinary HTTPS URLs, redacting the local path to `file:///[local path]` while preserving
  query/fragment suffixes; remote web URL paths are not path-redacted.
- **F-4/F-5 punctuation and continuation boundaries:** trailing sentence punctuation is preserved
  outside path spans; paths with whitespace before a directory separator are handled conservatively
  as a continuation when no diagnostic boundary intervenes, preventing `/board.txt` fragments from
  leaking.
- **CLI path redaction:** `workflow.py`, `match_job.py`, and `onboarding.py` now emit through shared
  `privacy.redact_sensitive` (instead of secret-key-only redaction) so local filesystem paths in CLI
  JSON output are redacted consistently with API/persistence diagnostics.
- **Regression coverage/validation:** added Phase 9.5 path/authorization/file-URL/punctuation/API/
  persistence tests and CLI path-redaction tests. Full suite in a disposable isolated copy (with
  `.git` included; real `my_profile/` and legacy `data/` excluded): **316 tests / 0 failures / 1
  skipped** (optional personal-name privacy scan); focused Phase 9.1/9.2 tests **61 tests / 0
  failures**; all 5 Chromium browser tests passed; `validate_all.py` green in the isolated copy. No
  live network validation was run.

### Phase 9.4 - privacy redaction boundary remediation (2026-12-16)

- **M3 path boundaries:** replaced greedy path regexes with a dedicated path-start scanner and
  component parser. POSIX/Windows directory paths with spaces, filenames, and trailing separators
  are redacted completely without leaking trailing fragments; multiple paths on the same line are
  replaced independently while preserving intervening diagnostic text (`failed and`, `copied to`,
  punctuation); paths immediately followed by query parameters preserve the query for normal
  secret redaction; ordinary prose and URL paths are not over-consumed.
- **M3 credential boundaries:** replaced credential assignment regexes with a quote/escape-aware
  scanner. Valid single/double quoted values, escaped quotes, unterminated quotes (conservatively
  redacted to line end), unquoted values, multiple credentials per line, punctuation adjacency,
  plain `key=`, and `Authorization`/non-Bearer schemes redact entire values while preserving
  surrounding diagnostic text and punctuation. `redact_secrets` shares the safer assignment and
  sensitive-query handling; non-secret `work_authorization` remains preserved.
- **Regression coverage/validation:** added Phase 9.4 path-boundary, credential-boundary, API and
  persisted-diagnostic tests in `tests/test_phase9_2_remediation.py` (24 tests in that module;
  56 focused tests across Phase 9.1/9.2). Full suite in a disposable isolated copy (with `.git`
  included; real `my_profile/` and legacy `data/` excluded): **310 tests / 0 failures / 1 skipped**
  (optional personal-name privacy scan); all 5 Chromium browser tests passed; `validate_all.py`
  green in the isolated copy. No live network validation was run.

### Phase 9.3 - targeted audit remediation (2026-12-16)

- **M5 nested-state validation and recovery:** strengthened `_valid_top_level_workflow_state`,
  `_valid_match_data`, `_valid_opportunity_entry`, and `_valid_workflow_state` to validate
  `filtered`/`omitted` dictionary items, `last_discovery` nested filters/warnings/quality/
  scan-report/count fields, required match keys (`job`, `tier`, `match_score`,
  `preference_mismatches`), nested job/ranking/score-breakdown/constraint-evaluation types, and
  related nested fields. `load_workflow_state` now salvages valid sibling entries, order, and
  history for both malformed entries and malformed top-level fields while preserving the original
  file as the hashed corrupt backup; malformed top-level fields reset safely instead of hiding
  siblings or producing API 500s. Added defensive filter checks in review/detail consumers and
  render-review filtering.
- **M3 redaction edge cases:** POSIX paths containing spaces are redacted as a whole while keeping
  trailing diagnostics; sensitive query parameter assignment redaction preserves trailing unrelated
  query parameters after `token=`, `secret=`, `password=`, `api_key=`, and `key=`; quoted credential
  values with spaces redact completely; plain `key=` assignments and non-Bearer authorization schemes
  (for example `Authorization: Token ...`) are redacted; `redact_secrets` shares the safer
  assignment handling. Non-secret `work_authorization` remains preserved.
- **H2 consistency and test quality:** `submission_review` now uses centralized
  `is_submission_protected(entry)` before any transition, preventing hand-edited submitted records
  with an inconsistent stage from transitioning to `Ready for submission` while keeping follow-up
  notes and idempotent tracker sync available. Corrected the tautological PDF assertion in
  `test_selecting_other_opportunity_does_not_touch_submitted_record` to compare real before/after
  bytes.
- **Regression coverage/validation:** extended `tests/test_phase9_2_remediation.py` with Phase 9.3
  M5 malformed top-level/entry-match fixtures through API list/detail/ranking paths, M3 redaction
  edge and nested persisted warning tests, and H2 inconsistent-state protection tests (21 focused
  tests). Full suite in a disposable isolated repository copy (with `.git` included, real
  `my_profile/` and legacy `data/` excluded): **307 tests / 0 failures / 1 skipped** (optional
  personal-name privacy scan); all 5 Chromium browser tests passed; `validate_all.py` green in the
  isolated copy. No live network validation was run.

### Phase 9.2 - follow-up audit remediation (2026-12-16)

- **H2 centralized submitted/follow-up lock:** `workflow_service.is_submission_protected` is now the
  single protection check used by every workflow mutation path. Selecting, tailoring
  brief/config/generate/approve/reject, question review/answer/edit/approve/confirm/reviewed, legal
  confirmation, and submission approval all refuse changes to submitted/follow-up records with a
  structured `submission_locked` result while preserving persisted state and PDF bytes byte-for-byte.
  Follow-up notes and tracker sync remain allowed. `ui_api_service` maps locked results to HTTP 409
  `submission_locked`; the UI hides/locks submitted-record controls (including JD replacement,
  tailoring form, question actions, legal confirm) while keeping read-only details/docs visible.
- **H3 confirmation lifecycle hardening:** the first empty-to-non-empty JD attachment or rescan now
  counts as a JD change and invalidates pre-JD resume/question/legal/submission gates.
  `question_confirmation_valid` requires an explicit per-job confirmation matching the current JD
  fingerprint with `requires_user_confirmation: false`; restricted confirmations must stay
  `confirmed_for_job` with `auto_reusable: false`. `_upsert_question` no longer stamps the current
  JD fingerprint on proposals or stale confirmations and clears stale confirmation flags/fingerprints;
  sensitive re-review clears prior confirmation. `question_record_unresolved` blocks stale
  `confirmed_for_job` records regardless of `requires_user_confirmation`, and approved reuse/legal
  confirmations require the current JD fingerprint everywhere (backend and workspace UI). HTTP
  response redaction no longer masks the non-secret `work_authorization` legal-confirmation key.
- **M5 strict workflow-state validation and salvage:** nested workflow-state types are validated
  strictly (rejecting `null`/malformed nested dicts/lists/scalars, question/history/change records,
  match/ranking/constraint structures, JD metadata, and resume/submission shapes). When one entry is
  malformed, the original file is still preserved as `workflow.corrupt-<hash>.json`, but valid sibling
  entries, order, and history remain active instead of hiding the whole workflow; absent optional
  entry fields are normalized safely. Malformed keys return controlled 404/`unknown opportunity`
  errors instead of 500/TypeError/AttributeError.
- **H1 identity matching:** location conflicts now prevent URL and weak matches; a reliable source
  job ID present on only one side no longer degrades to weak company+title matching (only a matching
  specific URL can confirm identity).
- **M1 pagination caps as partial:** Rivian's 600-record cap, m-cloud's 1000-record cap, and
  HawkSearch page-cap/later-reduced page counts now report partial results with warnings that
  propagate into scan status; expected page count no longer shrinks on later pages.
- **M3 redaction:** `redact_text` now redacts POSIX paths (including `/var/tmp/...`), key-based
  Windows paths with spaces, and `?key=`/additional sensitive query parameters while preserving
  trailing diagnostic text (for example `permission denied`). Caller-supplied `scan_report` warnings
  are redacted before response/persistence, including nested diagnostic strings.
- **M4 cross-process lock coverage:** added subprocess tests proving `storage.file_lock` serializes
  lock holders across processes and that two processes scanning different companies preserve both
  entries in `scan_status.json`.
- **Regression coverage:** added `tests/test_phase9_2_remediation.py` (17 tests covering H1–H3,
  M1, M3–M5) and an additional Chromium browser test for locked submitted workspaces and stale legal
  confirmation UI. Full suite in an isolated temporary repository copy (excluding real `my_profile/`,
  legacy `data/`, and `.git`): **303 tests / 0 failures / 13 skipped** (skips are git-checkout-only
  privacy tests); `tests.test_privacy` in the real checkout: **13 tests / 0 failures / 1 optional
  skip**; all 5 Chromium browser tests passed. `validate_all.py` green in the isolated copy
  (`tests`, `adapters`, `context`, `dry_run`). No live network validation was run.

### Phase 9.1 - independent audit remediation (2026-12-15)

- **H1 identity safety:** Reworked `job_normalization` with `is_specific_job_url`,
  `identity_match_kind`, and `jobs_identity_match`; generic careers/listing URLs and query-only
  search/pagination URLs no longer merge jobs, meaningful URL fragments are preserved and compared,
  reliable source job IDs take precedence, conflicting IDs never merge, and clearly different
  titles/locations are rejected. Tracker and job-folder duplicate matching use the same policy;
  within-scan and existing-opportunity matching no longer merge just because one key intersects.
  Removed ambiguous `ref`/`refid`/`sourceid`/`src` parameter stripping.
- **H2 submitted/follow-up protection:** `_upsert_entry`, `discover_jobs`, and
  `attach_job_description` now treat `Submitted by user` / `Follow-up / completed` records as
  protected snapshots: rescans/attachments never overwrite historical job/JD/match metadata or
  regress state. Changed post-submission JDs/job metadata are recorded separately in
  `post_submission_changes` with dedupe fingerprints and exposed in opportunity detail/dashboard
  review items (submitted evidence shown for review only). Tracker sync/idempotency remains intact.
- **H3 confirmation invalidation:** JD provenance now carries a `fingerprint`; per-question
  confirmation records and legal confirmations store the current `jd_fingerprint`. JD changes
  invalidate resume approval, `questions_reviewed`, per-question confirmations (restricted
  questions return to restricted/needs confirmation), legal confirmations, and unsubmitted
  submission approvals. `mark_questions_reviewed`, `_submission_blockers`, and UI counts only accept
  confirmations matching the current JD fingerprint; restricted Answer Bank entries never
  auto-approve.
- **M1 scan reporting:** Rivian/m-cloud/HawkSearch pagination detects premature empty pages against
  expected totals/page counts as partial; GM markup/no-card and detail-date failures set partial
  status; adapter warnings propagate into scan/company warnings; mixed success+empty, all-malformed,
  unsupported-only, partial, failed, and no-company outcomes have consistent status/outcome fields
  (unsupported-only returns status `unsupported`, and the UI shows an explicit unsupported message).
- **M2 resume recovery:** Snapshots every distinct validated generated PDF path (including folder and
  generated-directory copies) using collision-safe `tempfile.mkdtemp` archive directories and
  short archive subpaths; failed generation restores every overwritten copy byte-for-byte, removes
  newly created stray PDFs, preserves prior approval state, and validates paths before copy/restore.
- **M3 redaction:** Added `privacy.redact_text`/`redact_sensitive` (profile/absolute Windows & POSIX
  paths, URL credentials, bearer/secret assignments, sensitive query parameters); scan diagnostics,
  warnings, exception strings, JD attach/evaluation errors, and persisted `scan_status`/workflow
  diagnostics are redacted before persistence/API exposure. UI API error responses use shared
  redaction.
- **M4 scan status safety:** Added `storage.file_lock` (in-process + OS sidecar lock); scan status
  updates use locked read-modify-write merging so concurrent scans do not lose company history.
  Corrupt `scan_status.json` is preserved as `scan_status.corrupt-<hash>.json`. `last_success_at`
  is now updated only for fully successful/empty scans; partial checks track separate
  `last_partial_at` timestamps and never overwrite prior full-success timestamps.
- **M5 workflow state validation:** `load_workflow_state` validates complete `order`,
  `opportunities`, nested entry containers, and list/dict shapes; valid JSON with malformed
  structures is backed up as `workflow.corrupt-<hash>.json` before returning an empty recovery
  state. Corrupt backup preservation uses locking and unique temp files to avoid concurrent
  filename/temp collisions.
- **Low findings:** success clears stale per-request `last_error` diagnostics while preserving
  warning/partial history (Workday fallback and other multi-request adapters); retries are capped
  (`HTTP_MAX_RETRIES`), response reads are size-limited, and per-board request/time budgets plus an
  overall scan deadline bound failure conditions; future posting dates and ambiguous slash dates
  return unknown freshness (UI never renders `Fresh · -1d`); service-level JD filenames and
  snapshot/restore document paths are validated against allowed roots/safe PDF basenames.
- **Regression coverage:** Added `tests/test_phase9_1_remediation.py` (32 tests covering H1–H3,
  M1–M5, L1–L5 including concurrent scans, concurrent corrupt backups, partial-pagination
  detection, damaged-builder byte-for-byte restoration, redaction, malformed workflow JSON, safe
  identity matrix, submitted/follow-up protections, and JD-fingerprint confirmations) and a real
  Chromium test for the unsupported-scan UI message. Updated README, SETUP, services README, and
  CHANGELOG. Full suite **285 tests / 0 failures / 1 skipped**; `validate_all.py` green (tests,
  adapters, context, dry_run). No live network validation was run in this remediation phase.

### Phase 9 - discovery reliability and workflow recovery (2026-12-15)

- Hardened `fresh_scan.py` HTTP/board adapters: bounded timeout (15s) and retry (one retry with
  backoff for timeouts, connection/5xx failures; no retry for 4xx/invalid JSON), structured
  per-request diagnostics (`request_count`, `retry_count`, `issues`, `last_error` with error type
  and attempt count), and explicit distinction between valid empty board responses (`[]`) and
  unreachable/malformed responses (`None` with diagnostics). Workday, Greenhouses, Lever, Ashby,
  SmartRecruiters, Rivian, m-cloud, GM, Aurora, HawkSearch, and SuccessFactors adapters now guard
  malformed records/fields, report partial paginated results, and preserve safe job IDs/source
  metadata.
- Added pure `scripts/services/job_normalization.py`: text/URL cleaning and canonicalization
  (https/host casing, trailing slash, tracking params), date normalization, record validation
  without inventing missing dates/URLs, company aliases, duplicate identity keys (company+job ID,
  canonical URL, company+title fallback), and freshness classification (fresh/stale/unknown).
- Extended `scanning_service.py` with persisted per-company/per-source diagnostics and last
  successful checks in `runtime/scan_status.json`, distinct scan states/outcomes
  (`success`/`empty`/`partial`/`malformed`/`failed`/`unsupported`), malformed/incomplete record
  counts and issue breakdown, attempt/retry/request details, timeouts/fallback adapter isolation,
  and normalized posting records. Added `load_scan_status`; `company_scanner_info` now exposes
  last check/success/error and source diagnostics without network calls.
- Strengthened `workflow_service.discover_jobs`: normalizes records and counts malformed/
  incomplete/unknown-date/invalid-URL/duplicate quality stats; deduplicates within a scan, against
  normalized tracker rows and job folders, and updates the same opportunity across rescans/URL
  variants; preserves manually attached JDs and original source metadata; records JD provenance
  (`jd_meta`); adds current freshness labels to opportunities and review summaries; reports
  `quality` in `last_discovery`. `attach_job_description` now preserves source metadata, records
  provenance/filename/character count, catches evaluation/re-ranking failures without changing
  saved state, and revokes stale resume/question/submission approval gates when a JD changes
  (already-submitted records are flagged, not rewritten). `prepare_resume` snapshots existing
  generated PDFs under the job folder's `versions/<timestamp>/` before regeneration and restores
  them if generation fails; `approve_resume` clears invalidation state after explicit re-approval.
  `load_workflow_state` preserves corrupt `runtime/workflow.json` as
  `workflow.corrupt-<hash>.json` before recovery.
- Targeted UI updates (`scripts/ui/app.js`, `styles.css`): approved-company rows show last check
  state, last successful check, last error, and expandable per-source diagnostics; discovery
  results/last-scan details distinguish successful-empty, partial, malformed, unsupported, and
  failed sources and show posting-quality counts; opportunity cards/workspace show source and
  fresh/stale/unknown freshness badges; workspace JD card shows provenance and invalidation
  notices. Existing design system, approval modals, loopback-only local model, and Excel tracker
  schema/atomic writes are unchanged.
- Updated README, SETUP, services README, and CHANGELOG for reliability/diagnostics/recovery
  behavior. Added `tests/test_phase9_reliability.py` (11 offline tests covering Scenario A
  successful/empty/unsupported discovery + HTTP retries/timeouts/malformed diagnostics, Scenario B
  partial source failure with preserved last-success and malformed counts, Scenario C
  incomplete→attached JD/rescan idempotency/failure preservation/JD-change invalidation, Scenario D
  resume generation/approval/master preservation/version snapshot/restore, Scenario E Answer Bank
  approval and restricted behavior, Scenario F explicit submission approval/idempotent tracker/no
  auto-submission, Scenario G corrupt-state backup/restart recovery and tracker recovery).
  Full suite 252 tests / 0 failures / 1 skipped; `validate_all.py` green. Bounded live read-only
  smoke with `fresh_scan.fetch_board` (Greenhouse Lucid) returned HTTP 404 for token `lucid` with
  structured diagnostics and succeeded via fallback token `lucidmotors` (595 postings, 1 request,
  0 retries); no personal data or profile files were touched.

### Phase 8.1 - production-quality UI redesign and Windows launcher (2026-12-15)

- Established a light enterprise-style design system in `scripts/ui/styles.css`: Inter typography
  with Segoe UI/system-ui fallbacks (no external font or asset requests), neutral surface palette
  with deep indigo primary, restrained semantic colors, consistent spacing/radii/control heights,
  refined cards, tables/cards, badges, alerts, empty states, loading states, focus-visible rings,
  and responsive layouts verified from 1920px down to 390px with no horizontal overflow.
- Redesigned the application shell in `scripts/ui/index.html` + `app.js`: full-height grouped
  sidebar (Workspace/Documents/Settings) with local inline SVG icons, active states, local-only
  workspace footer, branded topbar, page headers with descriptions/actions, mobile horizontal nav,
  scroll-to-top on navigation, and a polished initial loading screen.
- Redesigned every screen using shared components: onboarding progress/welcome/upload/review/
  readiness, Dashboard metric cards + two-column overview/activity/readiness layout, Find Jobs
  discovery layout + compact scannable opportunity cards with score meters and tier indicators,
  opportunity workspace header/score box/stage ribbon/evidence/tailoring/questions/submission,
  My Applications table-style cards with tracker update controls and history, My Resume master vs
  tailored document cards with preview/download actions, Answer Bank toolbar/cards/editing forms,
  Job Preferences grouped form sections, and Profile Settings grouped form with a structured
  experience editor (no raw JSON editing) and discard-changes controls.
- Added reusable shared frontend components: icon helper, page headers, empty states, alert
  icons, score progress, and an accessible native `<dialog>` confirmation modal replacing browser
  `window.confirm` dialogs for approvals, deletions, and manual submission recording. Approval
  gates and server-side validation rules are unchanged.
- Added root-level `Start Job Agent.bat` launcher for Windows: resolves `%~dp0` safely with paths
  containing spaces, prefers `.venv\Scripts\python.exe`, then `py -3`, then `python`, explains
  missing Python clearly, forwards optional arguments, relies on `ui_server.py` for automatic
  browser opening (no second tab), keeps the terminal open while running, shows unexpected exit
  status, supports Ctrl+C, and never initializes profile files or changes loopback binding.
- Hardened Excel tracker writes to use an atomic temp-file replace (`tracker.py`) so concurrent
  UI reads cannot observe a partial workbook; tracker schema and business logic are unchanged.
- Updated README, SETUP, and services README with launcher usage and UI architecture notes. Added
  `tests/test_launcher.py` (batch semantics, missing-Python message, launcher start from a path
  with spaces without creating profile files, browser-open once / `--no-browser` behavior) and
  updated browser tests for the custom confirmation modal cancel/accept flow and added a browser
  test covering Answer Bank edit/approve/revoke/delete-cancel/delete-accept, preferences save, and
  structured profile experience editing. Full suite 241 tests / 0 failures / 1 skipped;
  `validate_all.py` green; every screen visually inspected in Chromium on temporary fixtures.

### Phase 8 - job discovery, opportunity review, and application workflow UI (2026-12-15)

- Replaced the Find Jobs, My Applications, My Resume status and Dashboard placeholders with real
  service-backed screens: discovery controls (approved companies with scanner adapter availability,
  add/remove company, preferences/exclusions review, strict vs adjacent title option, 1-30 day
  freshness, last scan metadata, partial/error states, loading states), matching-service opportunity
  results (Tier A/B/C/Incomplete, JD completeness, evidence/gaps/constraints/confirmation items,
  filters/search/sort, omitted and filtered-during-discovery lists), and a detailed opportunity
  workspace with original JD, match evidence, explicit legal/eligibility confirmations, workflow
  status/history, questions, tailoring, submission, and documents.
- Added JD attach/paste/upload (PDF/DOCX/TXT/MD validated, pasted text max 200,000 chars) that
  re-evaluates and re-ranks through the existing workflow; failed validation never destroys stored
  JD/opportunity data.
- Added resume tailoring UI in the opportunity workspace: generate the tailoring brief from
  verified evidence, review recommended emphasis and "do not add" gaps, edit a reviewable
  tailoring configuration form (summary, skill groups, project order, cover-letter paragraphs/
  company/address) instead of JSON, validate technical terms against confirmed candidate evidence,
  generate PDFs via the existing `build_all.py` builder, preview/download generated documents, and
  explicitly approve or reject (rejection returns to editing and requires regeneration). Master
  resume bytes are preserved; generated files stay under existing profile job/generated folders.
- Added application-question workspace integrated with the Answer Bank: review suggestions,
  approved-only reuse, needs-review/restricted handling, explicit per-use confirmation for
  restricted legal/immigration/sponsorship questions (bank status stays restricted), explicit
  approval for eligible answers, user answer saving defaulting to needs_review, editing resetting
  approval, and reviewed-marker gating with blockers.
- Added explicit submission workflow UI: readiness/blockers review, explicit human approval for
  manual submission, clear instructions that Job Agent never submits automatically or bypasses
  CAPTCHA/guards, explicit confirmation dialog before recording a user submission, idempotent
  Excel tracker update with retry sync, and follow-up notes.
- Added functional My Applications (merged workflow + tracker records with search/filter/sort,
  tracker status/note update, workflow history, follow-up/followup dates, empty state, tracker
  init), Dashboard (real readiness, discovery scan, opportunity/tier counts, application states,
  review items, follow-ups due, recent activity, honest empty states), and My Resume (master vs
  tailored documents, associated job/company, approval status, preview/download links, no raw
  paths).
- Added service extensions without duplicating business logic: `scanning_service.py` (approved
  company scanning through existing `fresh_scan` adapters with partial/unscanned reporting and
  offline-injectable fetcher; thread-based concurrency avoids local `queue.py` shadowing),
  `preferences_service.add_approved_company`/`remove_approved_company`,
  `tracker_service.list_applications`/`valid_statuses`, `tracker.py` read-only `applications`,
  `workflow_service.ensure_tailoring_brief`/`save_tailoring_config`/`reject_resume`/
  `tailoring_workspace`/`generated_documents`/`resolve_document`, optional `scan_report` on
  `discover_jobs`, `storage.write_text`, and `ui_api_service` Phase 8 routes. `ui_server.py`
  now opens the default browser on start (with `--no-browser` opt-out) and serves generated PDFs
  through a validated, profile-confined binary endpoint.
- Security: new endpoints reject browser path/root fields recursively, validate JD/uploads and
  project/answer inputs server-side, keep loopback binding and same-origin/Sec-Fetch mutation
  checks, no CORS, body limits, CSP/nosniff/frame/no-store headers for pages/API, safe PDF
  Content-Disposition, basename + profile-directory allowlist for generated documents, path and
  secret redaction in responses/error text, no request or profile-content logging, profile root
  server-controlled, `JOB_AGENT_PROFILE_DIR` isolation preserved, and `my_profile/` remains
  Git-ignored.
- Tests: added `tests/test_ui_workflow.py` (23 offline API/service tests covering discovery
  success/empty/partial/error/adjacent/freshness/duplicate, tiers A/B/C/incomplete, listing
  filters/detail/redaction, JD paste/upload/failure preservation, tailoring brief/config
  validation/unsupported terms/generation/failure/approval/rejection/master preservation/preview/
  download/traversal, Answer Bank question behavior including restricted per-use confirmation and
  no auto-approval, workflow blockers/explicit approval/record/idempotent tracker/recovery/follow-
  up, tracker updates/dashboard counts/empty states/merge, new-endpoint security and env isolation)
  and extended `tests/test_ui_browser.py` with a real Chromium discovery→JD attach→tailoring→
  approve→restricted question→submission approval/record→tracker update→My Resume→Dashboard flow;
  updated four isolation tests to snapshot default `my_profile` existence instead of assuming it
  is absent on a developer machine with a local profile. Full suite 236 tests / 0 failures / 1
  skipped (optional personal-name scan). Verified actual `ui_server.py` startup and full temporary-
  profile browser flow; legacy `data/` and backup ZIP remain untouched.

### Phase 7 - UI foundation and first-time user onboarding (2026-12-15)

- Added zero-dependency local graphical UI: static vanilla HTML/CSS/JS in `scripts/ui/`, a small
  loopback-only HTTP server `scripts/runtime/ui_server.py` (stdlib `ThreadingHTTPServer`), and a
  JSON API adapter `scripts/services/ui_api_service.py` calling existing services. No frontend
  framework, cloud service, external AI API, new dependency, or browser-provided filesystem paths.
- Startup routing uses the existing readiness service as source of truth and never writes on
  startup: no profile -> onboarding welcome; incomplete/unconfirmed resume -> resume/review/profile
  step; ready profile+resume -> main shell; invalid profile -> recovery screen with errors/guidance
  and no overwrite. Explicit POST `/api/onboarding/init` is idempotent and non-overwriting.
- Guided onboarding: welcome/local profile init; PDF/DOCX/TXT/MD upload with type/size/plain-name
  validation, progress, local-only processing, original master resume preservation and
  no-overwrite protection; editable extraction review (contact, education, experience/employers/
  titles/dates, skills, projects, certifications) with explicit confirmation and no inferred legal/
  salary fields; functional Answer Bank manager (add/edit/delete/approve/revoke, needs-review,
  restricted reasons, no automatic approval, no JSON editing); optional preferences form (no
  invented defaults, backend validation, all existing fields including employment types); readiness
  check with independent operation states, next steps, explicit tracker init, and Enter Job Agent
  completion when minimum profile/resume readiness is met.
- Added main application shell navigation (Dashboard, Find Jobs, My Applications, My Resume, Answer
  Bank, Job Preferences, Profile Settings); Dashboard/Find Jobs/My Applications are clear Phase 8
  placeholders with no fake data; Answer Bank, preferences, profile settings, resume status, and
  readiness are functional.
- Added `resume_service.update_review_artifact` for validated editable review drafts; added
  `employment_types`/`hard_exclusions` to preference list validation; updated README, SETUP, and
  services README with UI startup, architecture, security/privacy behavior, and limitations.
- Security: loopback binding, same-origin/Sec-Fetch checks, no CORS headers, CSP/nosniff/frame-deny/
  no-store headers, body limits, allowlisted static assets with traversal rejection, no path fields
  accepted from browser, server-side profile root only, path/secret redaction in API responses, no
  request logging, and no access to credentials/vault. `my_profile/` remains Git-ignored.
- Added `tests/test_ui.py` (16 API/routing/security tests) and `tests/test_ui_browser.py` (real
  Chromium onboarding-to-main smoke test); full suite 212 tests / 0 failures / 1 skipped, and
  `validate_all.py` green. Verified actual local server startup and browser onboarding flow.
  Legacy `data/` and backup ZIP remain untouched.

### Phase 6 - end-to-end workflow and OpenCode integration (2026-12-15)

- Added reusable orchestration `scripts/services/workflow_service.py` and thin terminal adapter
  `scripts/runtime/workflow.py` coordinating existing discovery, full-JD matching, candidate
  evidence, resume tailoring, Answer Bank, and tracker services without duplicating business logic.
- Discovery workflow filters approved companies, configured exclusions, freshness, title policy
  (primary/adjacent/`--include-adjacent`), and duplicates (tracker/job folders); retrieves full JD
  via posting text/path/fetcher or `attach-jd`; evaluates and ranks with source/URL preserved.
  Missing JD remains incomplete analysis. Workflow state persists atomically in
  `my_profile/runtime/workflow.json` (honors `JOB_AGENT_PROFILE_DIR`) with stages Discovered,
  Analyzed, Ready for review, Resume prepared, Application questions reviewed, Ready for
  submission, Submitted by user, Follow-up / completed; partial failures preserve completed work.
- Added opportunity review (structured + `--text`) showing title/company, location/work mode, URL,
  tier/score, completeness, strong/transferable/missing/preferred gaps, confirmation items and
  ranking explanation, with explicit filters/omitted and `inspect` for full analysis; B/C/incomplete
  results are never hidden by default.
- Resume tailoring integration writes `tailoring-brief.json` from verified evidence, validates
  `tailoring.json` to reject unsupported technical terms/missing-evidence keywords, preserves the
  master resume, delegates PDF generation to existing `build_all.py`/generated locations, and
  requires explicit `review-resume --approve` before submission readiness.
- Answer Bank workflow integration: relevant approved-only proposals with source, low-relevance
  keyword matches and unapproved answers require confirmation, new answers start `needs_review`,
  explicit approve/edit/revoke supported, and restricted/legal questions require explicit per-use
  confirmation (never auto-answered). Question review uses an explicit relevance threshold.
- Human approval and tracker safeguards: `submission-review` lists details/blockers;
  `approve-submission --approve` records explicit human approval; `record-submission --confirm`
  records the user's submission and idempotently creates/checks the existing 12-column tracker row.
  No browser submission/automatic submission was added; `guard.py`, `presubmit.py`, CAPTCHA handoff,
  archive flow, and tracker schema remain intact. Missing tracker preserves state and syncs on retry.
- Updated `application-fill`, `job-search`, `onboarding`, and `tailoring` skills, `AGENTS.md`
  (5,117 B), `scripts/services/README.md`, `README.md`, and `SETUP.md`; all skills remain under the
  5,120 B budget. Added `tests/test_workflow_integration.py`; full suite 195 tests / 0 failures /
  1 skipped (optional personal-name scan), `validate_all.py` green. Legacy `data/` and the backup
  ZIP remain untouched.

### Phase 5 - full job description analysis and intelligent job matching (2026-12-14)

- Added reusable full-JD matching services under `scripts/services/`:
  `jd_analysis_service.py`, `candidate_evidence_service.py`, and `matching_service.py`, plus the
  thin terminal adapter `scripts/runtime/match_job.py` (`analyze`, `evaluate`, `rank`).
- JD extraction covers role metadata (title, company, location, work mode, employment type,
  seniority), mandatory versus preferred skills/tools/experience/domain/education/certifications/
  responsibilities/industry experience, potential constraints (location, travel, work
  authorization, sponsorship, clearance, employment type), unspecified content, and analysis
  completeness. Missing/short descriptions are marked incomplete and never filled with invented
  requirements; repeated JD/metadata analyses are cached as isolated copies.
- Candidate evidence uses only confirmed `profile.json` sections, optionally supplied confirmed
  resume text, and explicitly approved Answer Bank entries; unconfirmed resume-review artifacts,
  unapproved answers, legacy `data/`, and personal contact values are never promoted into verified
  evidence. Evidence is classified as direct, transferable, partial, missing, or needs confirmation;
  missing evidence is never described as proof of lack.
- Explainable Tier A (Strong), Tier B (Potential), and Tier C (Weak) classification with
  mandatory/preferred separation, no title-based penalty, preferred gaps not forcing Tier C, and
  full-JD unavailable reported as incomplete rather than weak. Scoring uses documented required
  component weights (skills 35%, responsibilities 25%, domain 15%, experience 15%, education 5%,
  certifications 5% for applicable categories), evidence weights (direct 1.0, transferable 0.6,
  partial 0.3, missing 0), 15% preferred contribution when present, and up to 30 points of soft
  preference penalties, with a returned breakdown and reproducible score. Repeated keywords and
  JD length are not rewarded.
- Hard constraints versus soft preferences: unknown work authorization/sponsorship/clearance is
  `Needs confirmation` and never inferred or auto-rejected; explicit profile contradictions or
  user-configured `hard_exclusions` can produce a hard constraint/Tier C; soft preferences and
  preferred legal items reduce ranking or request confirmation without hard elimination.
- Structured results include job metadata/URL, tier, score, analysis completeness/status/confidence,
  strong/partial/transferable/missing qualifications, mandatory/preferred gaps, constraints,
  confirmation items, score breakdown, and explanation. Ranking returns A > B > C > incomplete,
  deterministic tie-breakers, per-job ranking reasons, and explicit configurable filters that
  preserve omitted jobs in `rank_jobs_report` instead of silently discarding them.
- Discovery: `fresh_scan.py --include-adjacent` surfaces related-title postings (`ADJACENT`) for
  full-JD review while preserving the existing strict default, approved-company filters, source
  adapters, dedupe/tracker/guard gates, and existing `match_score.py` tracker `Match %` behavior.
- Updated `scripts/services/README.md`, `README.md`, `SETUP.md`, and the job-search skill
  (`AGENTS.md` remains 5,111 B; job-search skill 5,111 B; onboarding skill 5,091 B — all under the
  5,120 B budget). Added `tests/test_matching.py`; full suite 181 tests / 0 failures / 1 skipped,
  `validate_all.py` green. Legacy `data/` and the backup ZIP remain untouched.

### Phase 4 - guided user profile onboarding and UI-ready backend services (2026-12-14)

- Added reusable backend services under `scripts/services/` with documented interfaces
  (`scripts/services/README.md`) for profile initialization/validation/load/save/completeness,
  resume extraction/review/confirmation, Answer Bank operations, job preferences, Excel tracker
  initialization/validation/operations, privacy helpers, and structured readiness reports. A
  future UI/API layer can call these directly with an optional profile root.
- Added the thin terminal adapter `scripts/runtime/onboarding.py` with `init`, `status`,
  `validate`, `resume`, `confirm-resume`, `preferences`, `tracker-init`, `tracker-status`, and
  `answer-bank-init`; all business logic stays in the services.
- Profile initialization is idempotent and non-overwriting, creates the simplified structure and
  blank `profile.json` skeleton without fake personal data, and never creates the tracker.
  Existing profile files, master resumes, company lists, and answer banks are preserved byte-for-byte.
- Resume setup accepts PDF/DOCX (plus TXT/MD) using pypdf and stdlib DOCX XML extraction (no new
  dependency). It preserves the original master resume without overwriting, extracts only content
  present in the resume into `career/resume/resume-review.json`, and never saves verified profile
  fields until `confirm-resume --approve`. Work authorization, sponsorship, immigration status,
  salary expectations, and legal declarations are never inferred.
- Answer Bank schema version 1 and exact/normalized-containment/token-overlap matching remain
  compatible. Added an optional top-level `metadata` map with `approved`, `needs_review`, and
  `restricted` statuses plus creation/modification/approval dates. New or edited answers start
  `needs_review`; legacy answers are never assumed approved; sensitive/legal questions are
  `restricted`, cannot be approved for automatic reuse, and require explicit per-use confirmation.
  Added service and CLI support for add/update/delete/review/approve/revoke/needs-review and
  approved-only application lookup.
- Added preference services for `profile.json` `preferences` plus `companies.md`/`companies.json`
  validation without invented defaults, and tracker services delegating to the existing
  `tracker.py` schema/formatting with explicit-only initialization and graceful missing/invalid
  handling.
- Added structured readiness reporting with independent operation statuses (`Ready`, `Missing`,
  `Optional`, `Needs review`, `Invalid`); missing Answer Bank/tracker does not block unrelated
  operations, missing preferences are `Optional`, and reports/logs never expose profile values,
  answer text, or credentials. Added secret-redaction and forbidden-identifier helpers.
- Updated onboarding/application-fill skills, `AGENTS.md` (5,111 B, under the 5,120 B budget),
  `README.md`, and `SETUP.md`; onboarding skill is 5,091 B. `.gitignore` keeps the single
  `my_profile/` parent rule and no profile data is tracked.
- Added portable tests in `tests/test_onboarding.py`; full suite 147 tests / 0 failures / 1 skipped
  (optional personal-name scan), `validate_all.py` green (tests, adapters, context, dry_run).
  Legacy `data/` and the backup ZIP were not opened, migrated, or modified.

### Phase 3 - personal profile isolation and answer-bank path migration (2026-12-14)

- Added the centralized resolver `scripts/runtime/profile_paths.py`: default root is the
  repository `my_profile/`, `JOB_AGENT_PROFILE_DIR` overrides it for temporary/test runs, paths are
  normalized for Windows and macOS/Linux, and resolution/import never creates directories. Writers
  create only the directory they write to.
- Adopted the simplified profile layout: `profile.json`; `career/{resume,answers,preferences}`;
  `applications/{history,tracker}` (with `history/current` and `history/archive` job folders);
  `generated/{resumes,cover-letters}`; `runtime`; `secrets`.
- Rewired all runtime, tailoring, and maintenance scripts onto the resolver (`_common`, `boot`,
  `guard`, `creds`, `sweep`, `checkpoint`, `archive`, `migrate_state`, `presubmit`, `gen`,
  `build_all`, `verify_pdf`, `match_score`, `split_tailoring`) and removed duplicated path logic.
- Moved the answer bank to `my_profile/career/answers/answers-bank.json` with its existing schema,
  token-scoring `find`, immediate `add`, and `count` behavior preserved; a missing bank returns setup
  guidance instead of fabricated answers, and missing profile data gives onboarding guidance.
- Preserved the Excel tracker schema/operations, application history/archive behavior, resume
  tailoring outputs, and all submission/guard gates. Generated PDFs are copied under
  `generated/resumes/<job>/` and `generated/cover-letters/<job>/`.
- Legacy `data/` is no longer read as a fallback and is not migrated automatically; the backup ZIP
  was never opened, moved, or modified.
- `.gitignore` keeps one parent rule (`my_profile/`) for the whole profile tree; privacy tests check
  every nested level in an isolated temporary repository and verify no profile files are tracked.
- Added portable resolver/integration tests (`tests/test_profile_paths.py`): 122 tests / 0 failures
  / 1 skipped (optional personal-name scan); `validate_all.py` green (tests, adapters, context,
  dry_run).

### Phase 2 - runtime stability and green test baseline (2026-12-14)

- `AGENTS.md` now fits the 5,120 B session budget (5,043 B) by removing duplication and dropping
  examples that already live in the tailoring skill: no rule was removed. The rule 11 sentence that
  restated rule 4's pause/log/continue steps is gone, and the "personal data under `data/`"
  parenthetical duplicated the header note.
- Run leases read the clock through `checkpoint._now()`, so lock tests inject a fixed timestamp
  instead of depending on today's date. Production TTL behaviour (12 hours, stale replacement,
  release, heartbeat) is unchanged and covered by new tests: active lease, lease inside the TTL,
  expired lease replaced on acquire, released lease, plus briefing behaviour for held and stale
  leases.
- `sweep.py --next` no longer crashes when the tracker workbook is missing: planning proceeds with
  an empty application history, the JSON gains a `tracker` note with the fix, the human listing
  warns on stderr, and an empty company list is reported as such instead of "every company is
  interview-blocked". `sweep.main()` accepts an argv list like the other helpers.
- `tracker.py summary` no longer raises on a missing workbook: it prints an actionable message on
  stderr and exits 3 without creating or touching anything. With a workbook present it behaves as
  before (read-only, verified byte-identical after the call).
- `archive.py` now has an argument parser: `--help` prints usage and exits 0 before any archiving.
  Running with no arguments still archives confirmed folders.
- Docs: `SETUP.md` and `PREREQUISITES.md` give Windows and macOS/Linux venv commands and state that
  every helper (including `validate_all.py`) must run under the venv interpreter; `README.md` and
  `requirements.txt` repeat the short form.

#### Test state (2026-12-14)

| Run | Command | Result |
|---|---|---|
| Full suite | `python -m unittest discover -s tests` | **106 run, 0 failed, 1 skipped** (baseline before this phase: 95 run, 2 failed, 1 skipped) - the skip is the opt-in `JOB_AGENT_PERSONAL_NAME` scan |
| Config | `sync_adapters.py --check` | `{"ok":true,"generated":1,"changed":0}` |
| Dry run | `dry_run.py --verbose` | `ok: true`, submit stubbed |
| Context | `context_report.py --verbose` | session start 1,547 tokens, worst phase 9,968, `over_budget: []` |
| Gate | `validate_all.py` | `{"ok":true,"gates":{"tests":true,"adapters":true,"context":true,"dry_run":true}}` |

### Phase 1 - privacy cleanup and OpenCode-only (2026-12-14)

- Removed personal data from the tracked tree: the copyright holder, the personal name in the
  review checklist, education/degree/EEO/sponsorship facts, tenure and employer history, and a
  personal email in a docstring. Canonical instructions now reference `profile.json` instead of
  baked-in profile facts.
- Removed the Claude Code and GitHub Copilot integrations (`CLAUDE.md`, `.claude/`,
  `.github/copilot-instructions.md`, `.github/skills/`, `.mcp.json`, `.vscode/mcp.json`).
  `sync_adapters.py` now generates only `opencode.jsonc` from `agent/mcp.json`.
- `.gitignore`: added `my_profile/`, `.env*`, credential/private-key patterns, and local runtime
  artifacts; removed the VS Code MCP exception.
- Docs describe OpenCode as the only supported environment and `my_profile/` as the profile root
  (migration pending); `agent/TOOLS.md` maps capabilities to OpenCode tools only.
- Added `tests/test_privacy.py`: gitignore coverage in a temporary repository, tracked-file PII
  scans, OpenCode-only layout checks, and a guard that `sync_adapters.py` generates only
  `opencode.jsonc`.

#### Test state (2026-12-14)

| Run | Command | Result |
|---|---|---|
| Full suite | `python -m unittest discover -s tests` | **95 run, 2 failed, 1 skipped** - both failures pre-existing: `AGENTS.md` is 5,148 B vs the 5,120 B budget (it was 5,182 B before this phase), and the lock test uses a hard-coded `2026-10-31` lease that is stale under the 12-hour rule; the skipped test is the opt-in `JOB_AGENT_PERSONAL_NAME` scan |
| Config | `sync_adapters.py --check` | `{"ok":true,"generated":1,"changed":0}` |
| Dry run | `dry_run.py --verbose` | `ok: true`, submit stubbed |
| Context | `context_report.py --verbose` | session start 1,573 tokens, worst phase 9,975, `over_budget: ["AGENTS.md"]` |

## [Unreleased] - maintenance refactor (branch `refactor/harness-agnostic`)

### Phase 0 - Safety net (2026-10-31)

- Rollback point committed on branch `refactor/harness-agnostic` (`chore: checkpoint
  harness-agnostic refactor before maintenance pass`); `data/` excluded by `.gitignore`.
- Data backup: `data/backups/pre-refactor-2026-10-31.zip` (13.6 MB, 207 entries).
  Regenerable Chrome profile caches under `data/vault/` are excluded; `credentials.txt`,
  all JSON, tracker, applications and portal notes are included. Nothing deleted.
- Real Python 3.12.10 installed in the default per-user location, `.venv` created, Playwright
  Chromium installed.
- `requirements.txt` added with exact pins: `playwright==1.64.1`, `openpyxl==3.1.5`,
  `pypdf==6.21.4`.
- `@playwright/mcp` pinned from `@latest` to `0.0.84` in `.vscode/mcp.json`.

#### Test baseline (recorded before any refactor work)

| Run | Command | Result |
|---|---|---|
| 1 - as found | `python -m unittest discover -s tests -v` | **20 passed, 1 error** - `test_vscode_mcp_configures_playwright` raised `KeyError: 'playwright'` because `.vscode/mcp.json` was `{"servers": {}}` |
| 2 - after MCP config restored | same | **20 passed, 1 failure** - old test hardcodes `@playwright/mcp@latest`, conflicts with the required exact pin |

Expected: both defects are addressed in Phase 1 by the rewritten contract tests (adapters must
contain playwright, canonical files must not name a harness). Baseline canonical instruction
payload: **56,947 bytes** (~14.2k tokens) across `AGENTS.md` + 8 `SKILL.md` files.

### Phase 1 - Harness-agnostic layout (2026-10-31)

- Canonical layer: `AGENTS.md` + `agent/skills/**` (8 skills), `agent/TOOLS.md`,
  `agent/MODEL_POLICY.md`. Harness-specific copies are generated, never edited by hand.
- Python moved to `scripts/{runtime,scan,tailoring,maintenance}`; `skills/`, `docs/`, `pipeline/`
  and `setup/` removed. `data/tmp/playwright-mcp/` replaces the root `.playwright-mcp/`.
- `scripts/maintenance/sync_adapters.py` writes 21 adapter files for OpenCode, VS Code/Copilot
  and Claude Code; `--check` is a CI gate. `.vscode/mcp.json`, `.mcp.json` and `opencode.jsonc`
  keep the pinned `@playwright/mcp@0.0.84`.
- Tests rewritten for the new layout: **24/24 pass**; `validate_all.py` green. Session-start
  payload: **56,947 -> 17,526 bytes**.

### Phase 2 - Data slices and lean instructions (2026-10-31)

- New slice scripts so no large file is read whole: `state.py` (`get`/`set`/`keys`/`hot`, hot
  projection capped at 1,024 B), `answers.py` (`find`/`add`/`count`), `tracker.py`
  (`has-applied`/`add`/`update`/`summary`), `companies.py` (`build`/`show`/`list`/`stale`,
  md -> JSON index with a 180-day staleness flag), `mail.py` (`query`, narrow sender+date only),
  `queue.py` (`view`, `queue.md` capped at 2,048 B).
- `sweep.py --next` prints one JSON row and reads `companies.json`; `gen.py`/`build_all.py` now
  read `data/profile/tailoring-base.json` (10.7 KB shared content) plus one
  `<job folder>/tailoring.json` instead of the 209 KB `tailoring-content.json`. Splitter:
  `scripts/maintenance/split_tailoring.py` (35 jobs written, original file untouched).
- `AGENTS.md` reduced to **5,099 B** (12 hard rules preserved; control flow, filters and portal
  detail moved to skills). `application-fill`, `tailoring` and `job-search` split into lean
  `SKILL.md` + on-demand `reference/` files. Every file is inside its budget.
- Tests: **45/45 pass** (`tests/test_data_slices.py` added); `validate_all.py` green.
  Session-start payload **17,526 -> 6,211 bytes** (~1,553 tokens); worst phase 9,818 bytes.

### Phase 3 - Session runtime (2026-10-31)

- `scripts/runtime/boot.py`: one-screen JSON briefing (mode, current job/step, queue head, cursor,
  next approved company, interview blocks, legal blockers, onboarding flags, lock state) capped at
  2,048 B - currently **291 B**. Missing files are reported as `mode: missing`, never fatal, so a
  fresh clone can boot.
- `data/state/run.lock`: single-run lock written by `checkpoint.py set-mode running`, released by
  `set-mode stopped` / `checkpoint.py release`. A dead or >12 h lock is replaced automatically; a
  live foreign lock refuses the start.
- `checkpoint.py save --file <partial.json>` merges a partial checkpoint atomically and validates
  it; repeating the same mode or payload is a no-op (no duplicate timestamps, no duplicate events).
- `data/state/events.jsonl`: append-only event log (`events.py append|tail|count`) with key-based
  dedupe over the recent window. `session-control` now boots from the briefing, checks the lock,
  and uses `checkpoint.py save` after each application.
- Tests: **55/55 pass** (`tests/test_session_runtime.py` added); `validate_all.py` green.
  Session-start payload 6,211 -> **6,502 bytes** (boot briefing included); worst phase 10,109 bytes.

### Phase 4 - Hard-rule gates and credential vault (2026-10-31)

- `scripts/runtime/guard.py` blocks a role unless the session is running with its lock held, the
  company is approved, the title is not managerial, the tracker confirms no duplicate, no matching
  legal blocker exists, and the job folder is present. Duplicate-check failures fail closed.
- `scripts/runtime/presubmit.py` reruns the guard, requires a 0-100 match score and a clean two-pass
  `review.json`, verifies the resume and any uploaded cover-letter PDF, and logs a presubmit event.
  Submit is permitted only when it prints `{"ok":true,"submit":true,...}`.
- `scripts/runtime/creds.py` provides masked `list`/`get`, fill-time `get --reveal`, stdin-only
  `set`, and `new` (generates and stores without printing). Vault writes are atomic; secrets are
  never echoed by `set` or `new`.
- `application-fill` now requires both gates and documented review evidence; `portal-login` uses
  the credential helper. Adapters regenerated. Tests: **74/74 pass** (`test_guard_presubmit.py`);
  `validate_all.py` green. Session-start context remains **6,502 B**; canonical skill text is
  28,548 -> **29,607 B**, with no file over budget.

### Phase 5 - Maintain mode and schema migration (2026-10-31)

- Added `schema_version: 1` to initialized checkpoints and made validation reject missing or
  unsupported schemas. `scripts/runtime/migrate_state.py` plans by default; `--apply` preserves all
  fields, creates a byte-exact sibling backup, and atomically adds the schema marker. It is
  idempotent and tested only on temporary fixtures; personal `data/` was not migrated.
- `session-control` applies migration before validating an existing checkpoint. The fixture-only
  `dry_run.py` exercises the migration and keeps Submit stubbed.
- Added `scripts/maintenance/MAINTAIN.md` with branch/edit/validate/dry-run protocol. README explains
  switching harnesses/models and lists the final tree: `agent/` canonical instructions,
  `scripts/{runtime,scan,tailoring,maintenance}`, `templates/`, `tests/`, and gitignored `data/`.
- Tests: **78/78 pass**; adapter check and `validate_all.py` green. Context before -> after:
  session start **6,502 -> 6,502 B**, skill text **29,607 -> 29,701 B**, worst phase **10,109 B**;
  all budgets remain clear.

### Post-run hardening (2026-10-31)

- The first RUN exposed that helper-process PIDs made the run lock appear stale as soon as each CLI
  exited. Replaced it with a cross-process serialized, 12-hour lease refreshed by checkpoints; added
  a two-process acquisition test. Stop marks the lease released instead of deleting the lock file.
- Recorded the user's hard rule: background discovery uses `fresh_scan.py` only; open the visible
  browser only for a specific candidate as an application attempt. Unsupported boards are recorded
  as unsearched, not browsed or searched through another channel.
- Removed `creds.py --reveal`; reads are always masked. The portal-login instructions now require
  manual entry if safe password transfer is unavailable.
- Tests: **82/82 pass**; adapters and validation gates green. No live application was submitted in
  the first run; the only tracker additions were reviewed skips, and personal `data/` is unchanged
  by this maintenance phase. Context before -> after: session start **6,502 -> 6,486 B**, skill
  text **29,701 -> 29,864 B**, worst phase **10,109 -> 10,093 B**; no budget is exceeded.

### Cross-volume PDF publishing fix (2026-10-31)

- `build_all.py` now publishes verified PDFs through `file_ops.publish_file`: copy into a temporary
  file on the destination volume, atomically replace the final file, then remove the source. This
  avoids Windows cross-drive `os.replace` failures and preserves an existing destination if publish
  fails. The first real Zoox attempt used direct rendering as a workaround; no application data was
  changed by this maintenance fix.
- Added a source/destination-volume test, including failure preservation. Tests: **83/83 pass**;
  `validate_all.py` green. Context is unchanged by the PDF helper: session start **6,873 B**, worst
  phase **10,480 B**, all budgets clear.

### Fresh-PC setup documentation and tracker bootstrap (2026-10-31)

- Reconciled README, SETUP, and PREREQUISITES: documented the Windows/Python 3.12/Node 20 baseline,
  pinned dependencies, harness capability checks, user-configured mail, scanner-only discovery,
  browser/CAPTCHA policy, and the fact that `data/` is not part of a clone.
- Added non-overwriting `tracker.py init` to create the required Applications/Legend workbook,
  headers, status colors, and dropdown; session start now initializes it before reading the summary.
- Tests: **84/84 pass**; all `validate_all.py` gates green. Context before -> after: session start
  **6,873 -> 6,878 B**, skill text **29,864 -> 30,059 B**, worst phase **10,480 -> 10,557 B**;
  `AGENTS.md` is **5,108 B** (budget 5,120 B), with no file over budget.
