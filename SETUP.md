# Fresh-PC setup

The workflow runs inside OpenCode, the only supported AI coding and orchestration environment; it is
not a standalone job-search/apply program. The validated local baseline is Windows 10/11 with
Python 3.12, Node.js 20+, Git, and OpenCode with the Playwright MCP server plus a mail MCP server.
See [agent/TOOLS.md](agent/TOOLS.md).

## Install runtime dependencies

Create and use the project virtual environment so the pinned packages are always the ones on
`sys.path`. Windows (PowerShell):

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m playwright install chromium
node --version
```

macOS / Linux:

```bash
python3.12 -m venv .venv
./.venv/bin/python -m pip install --upgrade pip
./.venv/bin/python -m pip install -r requirements.txt
./.venv/bin/python -m playwright install chromium
node --version
```

`requirements.txt` contains the pinned Python dependencies. Node.js 20+ supplies `npx`, used by the
pinned `@playwright/mcp@0.0.84` browser server. A system Chrome installation is not used to render
PDFs; Playwright's installed Chromium is used.

## Python interpreter

Every command that runs Python must use the venv interpreter:

- Windows: `.\.venv\Scripts\python.exe`, or activate once with `.\.venv\Scripts\Activate.ps1`.
- macOS / Linux: `.venv/bin/python`, or activate once with `source .venv/bin/activate`.

A bare `python` or `python3` can resolve to a global interpreter without the pinned packages, and
the helper scripts fail with `ModuleNotFoundError` there. Run the validation gate with the venv
interpreter too: `validate_all.py` runs every check under the interpreter that starts it
(`sys.executable`), so a global interpreter would test the wrong environment. Do not install the
pins globally.

## Connect OpenCode

- Open the repository root in OpenCode and confirm it discovers `AGENTS.md` and the 8 skills
  registered in `opencode.jsonc`.
- Run `opencode mcp list` and confirm `playwright` is connected. `opencode.jsonc` starts the pinned
  `@playwright/mcp@0.0.84` server through `npx`; Node.js 20+ supplies `npx`.
- Confirm OpenCode exposes a **visible, single-page browser** and the shell/file tools listed in
  `agent/TOOLS.md`. Background job discovery is `fresh_scan.py` only; do not use the browser for
  broad searches. If a company has no scanner adapter, it remains unsearched for that run.
- Configure a mail MCP server in OpenCode's own configuration for narrow portal
  OTP/confirmation/rejection queries. Mail credentials and server settings are not included here.
  Validate the connection in OpenCode; without working mail access, OTP/response checks cannot be
  automated. Never broaden mail queries.
- Run the offline gates before first use:

  ```powershell
  .\.venv\Scripts\python.exe scripts\maintenance\validate_all.py
  ```

  This validates code, generated config, context budgets, and a fixture-only dry run. It does
  **not** test browser/mail authentication or prove a live application can be submitted.

## Add your own personal data

The profile root is `my_profile/` at the repository root, and it is gitignored by one parent rule
(`my_profile/`). One profile per clone: all personal data, generated documents, runtime state, and
secrets live under that folder. Do not copy another person's profile or credentials, and never commit
anything from it. Set `JOB_AGENT_PROFILE_DIR` only when you deliberately want the scripts to use a
different root (for example a temporary test profile); the repository copy is still the default and
nothing is copied back into the clone.

```
my_profile/
  profile.json        legal name, contact, work authorization, education, preferences
  career/
    resume/           master resume, master cover letter, tailoring-base.json
    answers/          answers-bank.json
    preferences/      companies.md, companies.json, legal-blockers.json, prior-applications.md
  applications/
    history/current/  in-progress job folders
    history/archive/  confirmed application folders
    tracker/          applications.xlsx
  generated/
    resumes/          generated resume PDF copies
    cover-letters/    generated cover-letter PDF copies
  runtime/            state.json, hot.json, queue.md, events.jsonl, run.lock
  secrets/            optional portal credentials (credentials.txt)
```

A fresh clone has no `my_profile/`; scripts resolve paths without creating directories and create
only what a write needs. Initialize a blank profile safely through the terminal:

```powershell
# Optional isolated profile root for testing (PowerShell syntax; use export on macOS/Linux)
$env:JOB_AGENT_PROFILE_DIR = "$env:TEMP\job-profile"
python scripts/runtime/onboarding.py init
python scripts/runtime/onboarding.py status --text
```

`init` is idempotent: it creates the simplified directory tree, an empty `profile.json` skeleton,
an empty Answer Bank, and a header-only company list only when missing. It never overwrites
existing files, never creates fake personal data or applications, and never creates the tracker.
Remove the `JOB_AGENT_PROFILE_DIR` setting to return to the default repo `my_profile/`.

### Master resume and profile review

1. Put your master resume somewhere local and run
   `python scripts/runtime/onboarding.py resume "<path-to-resume>"`.
   PDF, DOCX, TXT, and MD are accepted. The original is preserved as the master resume in
   `my_profile/career/resume/` (an existing master resume is never overwritten).
2. Extraction writes `my_profile/career/resume/resume-review.json` with contact, education,
   experience (title, employer, employment dates, role details, and optional nested projects with
   project name/project dates/project details), employers, job titles, employment dates, skills,
   standalone projects, certifications, and professional experience found in the resume. Project
   timelines stay nested under their employment role and never become separate employment dates.
   Nothing is saved to `profile.json` yet.
3. Inspect/edit the review artifact, then confirm explicitly:
   `python scripts/runtime/onboarding.py confirm-resume --approve`.
   Work authorization, sponsorship, immigration status, salary expectations, and legal
   declarations are never inferred from the resume; add them yourself through onboarding/terminal
   or `profile.json`. The first `start` onboarding still walks through missing eligibility,
   logistics, and application-basics questions in small batches.

### Job preferences

Preferences live in `my_profile/profile.json` under `preferences` (for example `target_titles`,
`locations`, `work_modes`, `relocation`, `salary_floor`, `exclusions`) with no invented defaults.
The approved company list remains `my_profile/career/preferences/companies.md` /
`companies.json` for existing job-scanning compatibility. Manage them with:

```powershell
python scripts/runtime/onboarding.py preferences init
python scripts/runtime/onboarding.py preferences set locations '["Detroit, MI"]'
python scripts/runtime/onboarding.py preferences validate
```

Empty preferences are reported as `Optional` and do not block profile initialization or other
unrelated operations.

### Answer Bank and approval status

`my_profile/career/answers/answers-bank.json` keeps the existing schema
`{"version": 1, "updated_at": ..., "answers": {question: answer}}` with an optional backward-compatible
`metadata` map for approval state and dates. Matching behavior is unchanged (exact, normalized
containment, token overlap). Initialize and manage it with:

```powershell
python scripts/runtime/answers.py init
python scripts/runtime/answers.py add "Willing to relocate?" "Yes"
python scripts/runtime/answers.py review
python scripts/runtime/answers.py approve "Willing to relocate?"
python scripts/runtime/answers.py find "Will you relocate?" --approved-only
python scripts/runtime/answers.py revoke "Willing to relocate?"
python scripts/runtime/answers.py update "Willing to relocate?" "No"
python scripts/runtime/answers.py delete "Willing to relocate?"
python scripts/runtime/answers.py needs-review
```

Approval states:

- `approved` — explicitly reviewed and approved by the user; the agent may reuse it.
- `needs_review` — new, edited, or legacy unapproved answer; confirm before reuse.
- `restricted` — legal/immigration/sensitive question (work authorization, sponsorship,
  background checks, legal attestations, salary, EEO, etc.); always requires explicit per-use
  confirmation and can never be approved for automatic reuse. Never guess these answers.

Existing legacy answer-bank files are preserved and read as `needs_review` (or `restricted`) until
you explicitly approve individual answers; nothing is imported or migrated from legacy `data/`.
When the bank is missing, commands return setup guidance instead of invented answers.

The shared application question catalog is stored at `scripts/services/question_catalog.json` and
validated by `scripts/services/question_catalog_service.py` (9 categories, 57 questions, catalog
version `1.0.0`). It is read-only shared data separate from personal answers and contains no
defaults. Optional Answer Bank metadata can reference catalog question IDs, categories, answer
types, sensitivity/reuse policies, source (`onboarding`/`application`/`manual`), scope, catalog
version, confirmation/review dates, and structured values while schema version 1 remains
backward-compatible. Application-specific answers are modeled with `scope: "application"` and must
not be written into the global Answer Bank automatically; application-question matching and the
guided onboarding questionnaire UI are deferred to later phases. Phase 2 adds backend services at
`scripts/services/questionnaire_service.py` and thin `/api/questionnaire...` endpoints for grouped
retrieval, conditional availability, answer validation/persistence, profile/preferences
source-of-truth display and controlled updates, persistent skip/progress tracking
(`career/answers/questionnaire-progress.json`), review/approval, and stale-catalog detection. See
[scripts/services/QUESTIONNAIRE_SERVICE.md](scripts/services/QUESTIONNAIRE_SERVICE.md) and
[scripts/services/QUESTION_CATALOG.md](scripts/services/QUESTION_CATALOG.md) for details.

### Excel tracker

Create it only when requested with `python scripts/runtime/onboarding.py tracker-init` or
`python scripts/runtime/tracker.py init`. It creates the fixed 12-column Applications sheet,
Legend sheet, formatting, and validations, never overwrites an existing workbook, and adds no
fake rows. Missing or invalid trackers are reported without blocking unrelated profile
operations.

### Readiness report

Run `python scripts/runtime/onboarding.py status` for structured JSON or `status --text` for a
human summary. It evaluates each operation independently with `Ready`, `Missing`, `Optional`,
`Needs review`, or `Invalid`: profile basics, resume tailoring (needs master resume), job scanning
(needs approved companies; missing Answer Bank/tracker do not block it), answer-bank reuse
(unapproved/restricted answers are not auto-reused), application fill, preferences, and tracker.
It never prints profile values, answer text, or credentials.

The terminal commands are thin adapters over reusable backend services documented in
[scripts/services/README.md](scripts/services/README.md); a future UI/API can invoke the same
functions for upload, profile review, preferences, Answer Bank management, readiness display, and
full-JD matching.

## Full-JD matching

After onboarding is confirmed, evaluate a complete job description instead of relying on the job
title:

```powershell
python scripts/runtime/match_job.py analyze --jd path\to\job-description.md --title "ADAS Validation Engineer"
python scripts/runtime/match_job.py evaluate --jd path\to\job-description.md --company "Fixture Motors"
python scripts/runtime/match_job.py evaluate --job-folder my_profile\applications\history\current\Job_Folder
python scripts/runtime/match_job.py rank --job-folder folderA --job-folder folderB --tiers A,B --text
```

Results classify the role as **Tier A — Strong match**, **Tier B — Potential match**, or **Tier C —
Weak match**, with a reproducible score breakdown and explanations of direct, transferable,
partial, and missing evidence, mandatory vs preferred gaps, potential constraints, and items needing
user confirmation. Work authorization, sponsorship, and clearance are never inferred: missing
confirmed profile information is reported as `Needs confirmation`, not an automatic rejection.
Soft preferences reduce ranking score; only explicit `hard_exclusions` or an explicit profile
contradiction create a hard constraint. Missing job descriptions are reported as `Incomplete
analysis`, never as Tier C. `fresh_scan.py --include-adjacent` can surface related-title postings
for full-JD review while the existing strict tester-title default and approved-company/duplicate
gates remain intact. Use `JOB_AGENT_PROFILE_DIR` to run matching against an isolated temporary
profile. Full service interfaces are in [scripts/services/README.md](scripts/services/README.md).

## Local graphical UI

**Windows launcher (double-click):**

1. Open the Job Agent folder in Windows File Explorer.
2. Double-click **`Start Job Agent.bat`** (works even when the folder path contains spaces).
3. A command window opens. The server starts and your default browser opens the local UI
   automatically.
4. Use the application in the browser. Keep the command window open while it runs.
5. Press `Ctrl+C` in the command window to stop the server.

The launcher prefers `.venv\Scripts\python.exe`, then `py -3`, then `python` from PATH. If Python
is not installed it explains what is needed instead of failing silently. If the server exits with
an error, the window shows the exit status and waits for a key press. The launcher does not create
profile files, does not open a second browser tab, and never changes the loopback-only server
binding.

Start the local graphical application manually (no frontend build step or extra dependency):

```powershell
# default profile root, or set JOB_AGENT_PROFILE_DIR first for an isolated profile
python scripts\runtime\ui_server.py
# the printed URL (usually http://127.0.0.1:8765) opens in your default browser automatically
```

Options: `--port <N>` (default 8765; `0` picks a free port), `--no-browser` (print the URL without
opening a browser), and `--profile-dir <path>` (server-side only; the browser cannot choose
filesystem paths). The server binds loopback only and keeps all profile data in the resolved profile
root. Discovery contacts the approved companies' career boards through the existing scanner
adapters with bounded timeouts, capped retries, request/time budgets, response-size limits, and
isolated per-company failures; roles without a scanner adapter are reported as
unsupported/unsearched, successful empty boards are distinguished from failed/partial/malformed
responses, pagination caps are reported as partial, diagnostics and caller-supplied scan warnings
are redacted for POSIX/Windows local paths (including lowercase/mixed-case directories with spaces,
trailing separators, local `file://` URL paths, and multiple paths per line while preserving
intervening text) and sensitive query/credential/Authorization header values while keeping useful
suffixes such as `permission denied`, and each source's last successful check is kept separately from partial
checks in `runtime/scan_status.json` (locked concurrent updates across threads/processes; corrupt
files preserved as `.corrupt-<hash>.json` backups). The light-theme UI
uses a responsive sidebar layout with local SVG icons and `Inter`/`Segoe UI` system typography
(no external font or asset requests).

First-time experience:

1. **Welcome:** explains the local, privacy-first workflow. Nothing is created until you click
   **Create local profile & continue** (explicit, idempotent, non-overwriting initialization).
2. **Resume upload:** upload a PDF, DOCX, TXT, or MD file (max 10 MB). The original is preserved as
   the master resume and an existing master resume is never overwritten. Data is processed locally.
3. **Resume review:** extracted contact, education, experience cards (employer/role with
   employment dates and nested projects with separate project dates/details), skills, standalone
   projects, and certifications are shown as editable fields; remove anything incorrect and
   confirm explicitly. Work authorization, sponsorship, salary, and legal eligibility are never
   inferred. Nothing is saved to the confirmed profile until confirmation.
4. **Answer Bank:** add, edit, delete, search, approve, and revoke answers. New answers start as
   needs review; restricted legal/sensitive questions require per-use confirmation and cannot be
   approved for automatic reuse. No JSON editing required.
5. **Job Preferences:** optional fields for target titles, locations, work modes, employment types,
   relocation, salary floor, exclusions, notice period, start date, and cover letter tone; inputs
   are validated before saving.
6. **Readiness:** independent status cards for profile, resume tailoring, job scanning, Answer Bank
   reuse, application fill, preferences, and Excel tracker, with next steps; optional items do not
   block unrelated operations. **Enter Job Agent** appears once the minimum profile/resume
   requirements are ready.

The main shell provides Dashboard, Find Jobs, My Applications, My Resume, Answer Bank, Job
Preferences, and Profile Settings navigation, all backed by real services and stored records:

1. **Dashboard:** readiness plus real counts (discovered opportunities, tiers, application states,
   tracker rows), follow-ups due, review items, last scan details, and recent workflow activity.
2. **Find Jobs:** manage approved companies with per-source scan status, last successful check and
   last error diagnostics, review preferences/exclusions, run discovery (strict tester titles by
   default; optional adjacent-title review; 1–30 day freshness), filter/sort opportunities across
   Tier A/B/C and Incomplete with source and fresh/stale/unknown freshness badges, and inspect
   omitted/filtered entries plus malformed/incomplete record counts. Unsupported-only scans show an
   explicit unsupported message rather than “no postings”. Select an opportunity to open its
   workspace: paste or upload a job description if missing (re-evaluates and shows JD
   provenance/fingerprint), review match evidence and constraints, confirm legal/eligibility items
   per application. Re-scans preserve a manually attached JD, and a changed JD (including the first
   attachment to a missing-JD role) revokes affected resume/question/legal/submission gates because
   confirmations are tied to the JD fingerprint and restriction validity is enforced in both backend
   and UI. Submitted/follow-up opportunities are locked: workflow mutation endpoints return HTTP 409
   `submission_locked`, the workspace hides mutation controls and PDFs/snapshots stay byte-for-byte
   unchanged, while follow-up notes and tracker sync remain available; post-submission JD changes
   are recorded separately for review.
3. **Resume tailoring (inside the opportunity workspace):** generate the verified-evidence brief,
   fill the reviewable configuration form (no JSON editing), generate PDFs, preview/download, and
   explicitly approve or reject the generated version. The master resume is never overwritten;
   regenerating archives every distinct prior generated PDF copy under the job folder's `versions/`
   folder, and a failed regeneration restores overwritten copies byte-for-byte and removes stray
   newly created PDFs.
4. **Questions & Answer Bank:** check questions against the existing Answer Bank, record user
   answers (new answers start as needs review; legal/immigration/sponsorship answers are
   restricted and require per-application confirmation and can never become auto-reusable),
   explicitly approve eligible answers, and mark questions reviewed. Stale confirmations or
   confirmations for an older JD fingerprint are rejected until explicitly reconfirmed.
5. **Submission & human approval:** check blockers, explicitly approve manual submission, submit
   yourself in your visible browser (CAPTCHA/portal steps included), then record the submission
   with an explicit confirmation dialog. The Excel tracker is updated idempotently.
6. **My Applications / My Resume:** merged workflow and tracker records with filters, status/note
   updates, history, and follow-ups; master vs tailored resume documents with preview/download
   links and approval status.

Discovery requires network access to the approved company boards and reports unavailable boards,
unsupported companies, successful empty boards, malformed/incomplete records, and last successful
checks distinctly; the existing workflow has no automatic JD fetcher, so attach, paste, or replace
the JD for evaluated roles (failed attaches preserve existing data). Invalid profiles route to a
recovery screen with guidance and are never overwritten; a corrupt workflow state file is preserved
as a `.corrupt-<hash>.json` backup before recovery; malformed top-level workflow fields (filtered,
omitted, last-discovery metadata) and malformed match entries are detected before consumers run,
while valid sibling entries/order/history remain active with controlled errors for malformed keys.
The local API adapter and security behavior are documented in
[scripts/services/README.md](scripts/services/README.md) and [README.md](README.md).

## End-to-end workflow commands

Coordinate discovery, matching, resume preparation, application questions, human approval, and
tracking through the resumable workflow adapter:

```powershell
python scripts\maintenance\validate_all.py
python scripts\runtime\workflow.py discover --postings postings.json --include-adjacent
python scripts\runtime\workflow.py attach-jd <key> --jd path\to\job-description.md
python scripts\runtime\workflow.py review --text
python scripts\runtime\workflow.py inspect <key>
python scripts\runtime\workflow.py select <key>
python scripts\runtime\workflow.py prepare-resume <key>
python scripts\runtime\workflow.py review-resume <key> --approve
python scripts\runtime\workflow.py review-question <key> "<question>"
python scripts\runtime\workflow.py answer-question <key> "<question>" "<answer>"
python scripts\runtime\workflow.py confirm-question <key> "<question>" --approve
python scripts\runtime\workflow.py questions-reviewed <key> --confirm
python scripts\runtime\workflow.py submission-review <key>
python scripts\runtime\workflow.py approve-submission <key> --approve
python scripts\runtime\workflow.py record-submission <key> --confirm
```

Workflow state is stored in `my_profile/runtime/workflow.json` (or the `JOB_AGENT_PROFILE_DIR`
equivalent); job artifacts stay in the job folder and generated PDFs use the existing generated
directories. Partial failures preserve completed work and return recovery steps; submitted and
follow-up records are locked from workflow mutations and protected from rescan/JD-attachment
overwrite, with post-submission changes recorded separately for review; follow-up notes and tracker
sync remain allowed. Unreadable or structurally malformed workflow state is backed up as
`workflow.corrupt-<hash>.json` rather than silently lost, valid sibling entries are preserved when
one entry is malformed, and scan status files use locked updates plus corrupt-file backups. The
workflow never submits automatically:
`approve-submission --approve` is an explicit human gate, and the existing `guard.py`,
`presubmit.py`, CAPTCHA handoff, and archive/tracker rules still apply. Use the same
`JOB_AGENT_PROFILE_DIR` setting for isolated or test workflows.

Portal credentials, if used, stay in `my_profile/secrets/`; the credential helper always masks
reads, and if the harness cannot enter a password without exposing it, enter it manually. Create
session state with `python scripts/runtime/checkpoint.py init` (also done by first `start`).

Reusable templates (`templates/resume.html`, `templates/cover-letter.html`), prompts (`agent/`),
skills, and scripts are public repository assets and stay outside `my_profile/`; never put user
facts in them. The legacy `data/` directory is not an active profile: scripts never read it as a
fallback, and nothing is migrated automatically. Leave it untouched and move any files you still
need into `my_profile/` yourself.

The first `start` initializes missing session state and performs onboarding when needed. Job files,
tracker, profile, credentials, and run state remain local and gitignored. Say `stop` to checkpoint;
later `start` resumes. Follow the hard rules in [AGENTS.md](AGENTS.md), especially the two-pass
review and manual handling of visible CAPTCHA challenges.

## Browser and run policy

Use background scanning only to find specific candidates. Open the visible browser for that
candidate's application attempt, inspect the official full JD, then continue to fill only if the role
is eligible. Cookie banners must be dismissed before interacting. Never bypass CAPTCHA; if it cannot
be solved, record `Manual Application Submission Needed` and continue to the next role. See
[`scripts/maintenance/MAINTAIN.md`](scripts/maintenance/MAINTAIN.md) for changing the agent safely.
