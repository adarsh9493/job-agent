# Changelog

All notable changes to this project. Maintenance sessions follow the phase plan in the maintenance brief; every phase records its test state here.

## [Unreleased] - OpenCode orchestrator overhaul (branch `overhaul/opencode-orchestrator`)

### Architecture

- **Rewrote** the workflow around an OpenCode-only primary orchestrator and sub-agents: `job-search`, `tailoring`, `apply-decision`, `data`, `feedback`, `interview-prep`.
- **Primary orchestrator** owns Start/Stop, routing, localhost UI, and the single visible browser page.
- **Data agent is sole writer** of tracking data (state, tracker, queue, answers, events, archive). No sub-agent writes tracking data directly.
- **Search contract:** `company,title,location,posted,url,board_type,job_id,jd_url,provenance`.
- **Targeted JD fetch:** `scripts/scan/fetch_jd.py` only for a specific scanner candidate; no broad browser search.
- **Per-job choice:** `Apply manually` or `Agent applies`. `profile.application_mode` is the default; per-job choice overrides and persists in `state.apply_choices`. Manual = tailor, queue, report, no form. Agent applies = guard/presubmit/two-pass review then autonomous submit. Exclusions/legal gates still fail closed.
- **Tracker status:** added `Ready for manual submission` for deliberate manual choice; existing `Manual Application Submission Needed` remains for CAPTCHA/portal failure.

### OpenCode/MCP/UI

- **Kept/reinforced** native OpenCode files: `opencode.jsonc`, `.opencode/agent/*.md`, `AGENTS.md`.
- **MCP servers:** repo declares `context7`, `filesystem`, `github`, `playwright`, `sequential-thinking`; runtime also uses a private user-level `gmail` server. Playwright only for apply path; Gmail only for narrow job verification/OTP/confirmation/rejection mail. No credentials in config/UI.
- **Added** localhost-only `127.0.0.1` web UI with Start/Stop, prepared jobs, and per-job buttons.
- **Single-click UI:** consolidated the launchers into one Windows double-click file, `start-ui.cmd`, which starts the server hidden and opens the local URL. The UI is now a color-coded dashboard with Overview / Jobs / Checks / Rules tabs, KPI cards, a setup-readiness meter, session status and lock state, counters, next company, working queue, tracker snapshot, document readiness, per-job choices, and fixture-only validation/dry-run buttons. macOS starts the same server manually with `python3 scripts/ui/server.py`.
- **Fixed Start on a fresh setup:** the UI now follows the documented start sequence — create/validate the checkpoint, seed both sweep cursor fields from the approved company list, initialize the tracker, then open the run. Failed starts release the stale lease and the dashboard shows the exact runtime error in a toast. Stop always releases the lock, including when the checkpoint was already stopped.
- **Clearer live dashboard:** added a persistent RUN ACTIVE banner with pulsing dot, elapsed time, lock/checkpoint/current-job details, and a separate Tracker tab that groups status counts and splits responses/follow-ups into compact sections. The Model card reports the configured OpenCode default without exposing credentials and points to `/models` and `/connect` for switching to OpenCode Go.
- **Interviews in progress:** the tracker summary now returns active interview rows (excluding ended, rejected, declined, withdrawn, cancelled, and not-a-fit statuses), and the dashboard shows them as a KPI, a dedicated Overview card, and a full Tracker-tab list with company, role, status, and applied date. Recruiter-call and scheduling hints in status/notes are listed separately as pending leads, including roles with no application logged, with the saved evidence shown and no confirmed interview invented.
- **Session search focus:** the dashboard dropdown saves `search_focus` in the checkpoint, the briefing carries it to the job-search sub-agent, and `fresh_scan.py --focus` narrows in-scope discovery to IVI validation, test & validation, ADAS, autonomous driving, or HIL / SIL / MIL while keeping the existing validation gate. The Jobs tab is capped at 12 attention-worthy roles instead of showing every prepared folder.
- **Interview evidence display:** active interview rows now carry their saved evidence notes into the dashboard, and an active lead can have an empty applied date without the tracker or UI inventing one.
- **User-facing Search tab:** a single **New search** button opens a supervised run if needed and scans a small batch of approved boards in cursor order with `fresh_scan.py --json`; the tab shows progress, last scan age, fresh candidates with official posting links, the next companies, and unreachable boards. Results and the advanced cursor are persisted through the data-owned checkpoint helper. `fresh_scan.py` gained a `--json` mode for structured results; the human-readable output is unchanged.
- **Local block diagram:** added `web/block-diagram.html`, a self-contained offline view of the same architecture as `agent-block-diagram.md`; it is linked from the dashboard Rules tab and served at `/block-diagram.html`.
- **README diagram:** embedded the canonical Mermaid flowchart directly in `README.md` so GitHub renders it in the overview; a contract test keeps it identical to `agent-block-diagram.md`.
- **Gmail MCP:** dropped the failed Google remote OAuth path (no user Google OAuth client was available) and kept `gmail` out of repo config. The user-level `mcp-mail-server` uses IMAP/SMTP with an app password stored only in private config/secrets; SETUP documents setup, narrow checks, and troubleshooting.
- **Documentation roles:** `agent-block-diagram.md` is the single visual architecture source; README links to it, SETUP/PREREQUISITES keep only setup-specific details, and `AGENTS.md` remains the binding contract.
- **Removed unreferenced files:** `agent/TOOLS.md`, `agent/MODEL_POLICY.md`, `scripts/maintenance/MAINTAIN.md`, and the one-off `scripts/maintenance/split_tailoring.py`. Two-pass reference/import audit found no runtime, config, test, or skill references; `AGENTS.md`, skills, and OpenCode agent files remain the active contract.

### Tailoring and artifacts

- **Canonical JD filename:** `Job.md`.
- **Generated documents:** resume PDF + cover letter PDF + `Job.md`.
- **Cover letters:** full-length; no fabricated experience; no gaps paragraph.

### Preserved safeguards

- Scanner-only discovery; company portals only; no LinkedIn/Indeed/Glassdoor.
- One visible browser page, reused sequentially.
- CAPTCHA handoff; masked credentials; lock lease.
- Tracker bootstrap, PDF publishing, checkpoint, presubmit guard, event log, queue, sweep, migration.
- Start/stop only; no 24/7 unattended running.

### Migration notes (keep/rewrite/delete/move)

| Area | Action | Notes |
|---|---|---|
| `AGENTS.md` | **Keep contract, rewrite carefully** | Primary orchestrator contract; do not remove hard rules. Update budgets/contracts as needed by overhaul tests. |
| `agent/` | **Keep/rewrite** | Skills remain canonical; align with orchestrator/sub-agent model. |
| `.opencode/agent/*.md` | **Add/keep** | Native sub-agent definitions; OpenCode-only. |
| `opencode.jsonc` | **Keep/rewrite** | Native MCP/config; no credentials. |
| `scripts/`, `tests/` | **Keep/update by dedicated changes** | This doc pass does not touch them; overhaul stabilizes baseline failures and updates budgets/contracts. |
| `web/`, `start-ui.cmd` | **Add** | Localhost-only UI and one double-click launcher. |
| `scripts/scan/fetch_jd.py` | **Add** | Targeted JD fetch for a specific scanner candidate only. |
| `README.md`, `SETUP.md`, `PREREQUISITES.md`, `agent-block-diagram.md` | **Rewrite** | Document new architecture, UI, MCP scope, and live-data status; architecture diagram is a GitHub-rendered Mermaid flowchart in Markdown. `data/PROJECT_STRUCTURE.txt` is legacy local data, not tracked, and is superseded by the diagram. |
| `.github/`, `.claude/`, `.vscode/`, `.mcp.json`, `CLAUDE.md`, adapter sync generator | **Delete/remove from branch** | OpenCode-only branch; no Claude/Copilot/VS Code adapters or sync generator. |
| `data/` | **Keep untouched** | Live local source of truth; gitignored; never committed. |

### Validation baseline

- Clean `origin/main` baseline: 84 tests with 2 pre-existing failures (AGENTS.md budget and a date-rotted lock fixture).
- Current working tree before overhaul: 89 tests with 4 failures.
- Overhaul stabilizes these and updates budgets/contracts.

### Live data note

- `data/` is source of truth and was left untouched.
- Narrow slices showed: mode `running` with stale lease, cursor `Aurora`, a queued Nuro role, 113 tracker rows.
- Old handoff note was stale: it reported `stopped/Motional/empty queue/Zoox manual-needed`.

## [Unreleased] - maintenance refactor (branch `refactor/harness-agnostic`)

### Phase 0 - Safety net (2026-10-31)

- Rollback point committed on branch `refactor/harness-agnostic` (`chore: checkpoint
  harness-agnostic refactor before maintenance pass`); `data/` excluded by `.gitignore`.
- Data backup: `data/backups/pre-refactor-2026-10-31.zip` (13.6 MB, 207 entries).
  Regenerable Chrome profile caches under `data/vault/` are excluded; `credentials.txt`,
  all JSON, tracker, applications and portal notes are included. Nothing deleted.
- Python 3.12.10 installed locally, `.venv` created, Playwright Chromium installed.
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

### Interview-prep skill (2026-11-06)

- Added `interview-prep` (user directive 2026-11-06): when the user says they have an interview,
  screening, phone screen, or recruiter call, build a per-job study pack as a PDF in that job's
  folder — introduction script, 30-second version, facts at hand, delivery notes, prepared answers,
  technical drill-down, STAR stories, questions to ask. Structure lives in
  `reference/pack-template.md`; the pack reads only the job folder and master resume, never invents
  facts, and records `Interview` plus the file path in the tracker. First use: the Lucid
  ADAS/AD Simulation Engineer – Tools screening (2 pages, `..._Screening_Introduction.pdf`).
- Fitted `AGENTS.md` back under budget without dropping a rule: tightened the canonical-source
  paragraph and shortened the tenure parenthetical to `via Actalent` (**5,113 B**, budget 5,120 B).
- Fixed a date-rotted test: `test_briefing_reports_a_held_lock` hardcoded a 2026-10-31 lease, so the
  12-hour lease looked expired and the assertion failed from 2026-11-01 onward. The fixture now
  stamps the current time. Tests: **84/84 pass**; session start **7,154 B**, worst phase
  **10,562 B**, no file over budget.
