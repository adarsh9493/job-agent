# Changelog

All notable changes to this project. Maintenance sessions follow the phase plan in the maintenance brief; every phase records its test state here.

## [Unreleased] - JD quality: requirement terms are skills (2026-12-12)

- **Requirement stoplist:** scan.requirement_stoplist plus automatic exclusions (degree/education words, $/#/digit-only tokens, trailing colons, the posting's company name, geo places and US state abbreviations, sub-3-character terms not in the profile). Fewer than three surviving terms means overlap=null and limited_evidence=true.

## [Unreleased] - JD quality: title gate and level band (2026-12-12)

- **Title gate:** config-driven 	itle_terms / on_target_title_terms / bove_band_title_terms / 	itle_negative_terms; gate order is existing excludes, bove band, excluded domain (title), then the positive rule (a test word, or integration plus an on-target word). Senior stays in band; Lead/Leader/Chief/Staff/Principal/TLM are out.

## [Unreleased] - JD quality: provisional candidates for unavailable JDs (2026-12-12)

- **No silent drops:** a clean-title posting whose JD is unavailable becomes an Adjacent provisional candidate (with a short reason in the row) instead of disappearing; the three supplier categories are rejected JD unavailable (non-core category). Retries continue on later scans, at most 3 attempts and only within 14 days.

## [Unreleased] - JD quality: re-measure and close-out (2026-12-12)

- **Re-measure:** 30-day baseline on a temp copy with the seed imported and the JD cap at 200 in memory: 31 JD-stage postings, 20 fetched JDs (13 JSON-LD, 8 api), 7 unavailable, 20 candidates (7 provisional Adjacent); acceptance (i), (iii), (iv) PASS and (ii) FAIL on one company-token term (
obotics, Torc Robotics), reported as measured. Docs: docs/audits/SCAN_REVIEW_2.md, docs/audits/JD_QUALITY_REPORT.md.

## [Unreleased] - Apply answers: bank matching, typing and saving (2026-12-13)

- **Bank matching:** apply now strips the form's required/optional decoration before lookup, answers work authorization and state/region from the profile, acknowledges privacy policies, answers current/former-employer questions from the employer list, and fills EEO fields (gender, race, veteran, disability) from the profile instead of skipping them.
- **Typing preserved:** the answer panel keeps drafts and stops rebuilding on every live refresh, so typed answers are no longer erased.
- **Save button:** a Save answers to bank action stores new answers without leaving the run, and the required-question labels are reported clean (no 
equired: prefix).

## [Unreleased] - Tailoring recovery and JD cache (2026-12-13)

- **Stale jobs:** a server start marks leftover queued/	ailoring rows as retryable error ("Interrupted before completion; retry."), and a queued row older than 60 s can be re-queued instead of blocking the button.
- **JD cache:** tailoring reuses the JD the scan already fetched (exact-URL cache) before hitting the network, so a candidate whose posting now throttles can still be tailored.

## [Unreleased] - UI tailoring unblocked (2026-12-13)

- **Tailoring start:** the tailor lock is reentrant (RLock), so start_tailoring no longer deadlocks when it records the job stage while holding it; the button used to hang on "Proceed with tailoring" and leave the job queued.
- **Jobs view:** _set_stage now persists the job folder, so a freshly tailored job appears in Jobs (with Resume, Cover letter and Job.md) without restarting the server.

## [Unreleased] - JD quality: part 6 bug fixes (2026-12-12)

- **Page-main wrapper:** a chrome-matched element is only removed when its text is under scan.page_main_chrome_max_chars (1,500) or it is a dialog/modal; PACCAR's long cookie wrapper no longer deletes the job text.
- **Company words:** terms equal to a 4+ letter word of the posting company name are excluded unless the profile has them (Torc 
obotics).
- **Titles:** penetration and pentest are excluded domains; ATS titles are HTML-unescaped (including double encoding) without changing job ids or keys.

## [Unreleased] - JD quality: extraction order, quality gate, availability (2026-12-12)

- **Quality gate:** scan.jd_boilerplate_markers / scan.jd_section_markers and jd_quality(text); jd_status=fetched only for text that passes (short, two-marker head, or no-sections-no-long-sentences all become unavailable with extraction suspect).
- **Extraction order:** ATS API description, then JSON-LD JobPosting, then embedded page JSON, then cleaned page main; jd_method recorded on candidates and in the Scan details table.
- **Availability:** ashby/lever listing descriptions passed through, SmartRecruiters URLs built from the posting id, 429/503 honours Retry-After (cap 30 s, absent 10 s) with two retries and one request per host.

## [Unreleased] - Coverage fix: tiers, locations, startup seed (2026-12-12)

- **Tiers:** alignment-on-target 60, Strong 55/overlap 50, Stretch 40, Adjacent 40, near_miss 30; provisional capped at Adjacent; near misses shown read-only and kept out of tailoring.
- **Locations and dates:** blank/Remote kept and flagged, listing and JD location gates with config/geo.json, first-seen date fallback, new 
on-US (listing) / 
on-US (JD) reasons.
- **Startup seed:** config/companies.seed.automotive.json with 9 verified automotive startups, idempotent import_companies.py with exclusions and backup, automotive gate for supplier categories, 200-company scan cap, per-company seconds and Category/ATS columns.

## [Unreleased] - Scan fix: profile-driven discovery, one apply path (2026-12-12)

- **Scan from the resume:** `scripts/profile/build_career_profile.py` extracts the master resume into `data/profile/career-profile.json`; scanning scores postings against it and the JD, not a keyword dropdown.
- **JD-driven gates and tiers:** location -> age -> visa -> excluded title -> loose test/validation title -> duplicate -> JD; alignment/overlap score with Strong/Stretch/Adjacent tiers, JD evidence, gaps and a provisional path when a JD is unavailable.
- **Honest counts:** every rejection is counted per gate before the 40-item display sample; the Search page shows boards read, postings, title passes, JDs scored (fetched/cached/unavailable) and candidates.
- **Retry failed boards:** the banner offers a retry of just the boards that failed to fetch, validated server-side.
- **One candidate action:** each candidate has one `Skip`; one `Proceed with tailoring (N)` button tailors the rest one at a time and reports failures as Needs attention.
- **One apply path:** Jobs rows have no per-job buttons; checked rows use `Agent apply (N)` after one confirmation or `Mark applied manually (N)`. The new `apply_batch.py` keeps one visible browser, waits between jobs, pauses for CAPTCHA and missing answers, and finalizes through the single path.

## [Unreleased] - Phase 1A cleanup (2026-12-12)

- **Dead code, batch 1:** four unused imports removed (`sys` in `check_opencode.py`, `datetime` in `mail_read.py` and `tracker.py`, `write_json` in `runtime_queue.py`).
- **Dead code, batch 2:** removed `_job_title`, the unused `statusGroup()` helper, the dead `.topbar/.tabs/.tiles/.tile/.board` styles and the unused `scanDetails` id.

## [Unreleased] - Overnight improvements (2026-12-02)

- **Dry-run apply:** browser opens, fills the form, passes two verification checks and presubmit, then stops before final Submit; saves `dry_run.md`, `dry_run_screenshot.png` and `answers_used.md`. Real submit remains enabled.
- **Accuracy guards:** H-1B profiles can never select U.S. Citizen/PR; employer questions use profile employers; sensitive bank matches require high confidence; per-application sources recorded.
- **OTP:** persistent Chrome profile, email-code detection, narrow portal/company mail query, resend once, no code/body logging, page stays open if unresolved.
- **Scan profile:** `config/search-profile.json` drives focuses, includes, second-tier and excludes; new Search options and match reasons.
- **Batch apply:** one job at a time with progress and Stop; failures park and continue.
- **Dashboard:** left sidebar; only Agent/Manual counts and applied jobs list.

## [Unreleased] - Apply reliability, answer bank, dashboard and stages (2026-12-01)

- **Agent apply reliability:** added apply/ui logs, explicit visible errors, fixed the Retry button calling the wrong endpoint, repaired Greenhouse react-select/checkbox/file-upload filling, and added two-pass field validation against the answers bank and tailored attachments before automatic submit. CAPTCHA/login stops for the user.
- **Employer questions:** current/previous employer questions now compare against the profile employers (`Scout Motors` and `Volkswagen` → `No`; Ford/Actalent → `Yes`), instead of low-confidence bank matches.
- **Citizenship guard:** H-1B profiles can never select “U.S. Citizen or Legal Permanent Resident”. The filler selects “Citizen/LPR of a different country”, unchecks any US-citizen box, and validation blocks submission if one is checked. Country detail is `India`.
- **Security codes:** after Submit the browser stays open and waits up to 150s for a verification screen; it reads only recent portal/company mail, enters the code, and verifies. If no code arrives it stops for the user without closing the page. The browser closes only after confirmed submission.
- **Answer bank:** every form reads `data/profile/answers-bank.json` by meaning; missing answers are asked and appended in the same format; legal/EEO/sponsorship/salary are never guessed. The no-terminal UI answer form saves and retries.
- **Dashboard:** moved navigation to a left sidebar; Dashboard now shows only Agent/Manual counts and the applied-jobs list (company, title, date, how, link, match/status). Stage filters, search, sorting, ready/skipped tiles and extra drawers were removed.
- **Stages:** `state.job_stages` keeps one stage per job (`candidate`, `tailored`, `applied_agent`, `applied_manual`). Search shows candidates only, Jobs tailored only, Dashboard applied only; scans dedupe against the tracker and current/history/old folders.
- **Playwright reliability:** renamed `scripts/runtime/queue.py` to `runtime_queue.py` so it no longer shadows Python's stdlib `queue`; confirmation screenshots now save reliably.

## [Unreleased] - UI wiring (2026-12-01)

- **Search focus:** removed the "All in-scope roles" option and its default; a scan runs one selected keyword (IVI by default). Legacy `search_focus: all` checkpoints migrate to `ivi`.
- **Visa/eligibility screen:** scanner and JD gates drop postings that require US citizenship, permanent residency, a security clearance or ITAR/US-person status, and postings that explicitly offer no sponsorship. Silence is kept as `Visa Sponsorship: Not sure`; explicit offers are recorded as `Available`.
- **Proceed with tailoring:** new `/api/candidate/tailor` endpoint builds one folder with `Job.md`, resume PDF and cover PDF, tracks Queued -> Tailoring -> Ready/Error, guards double clicks and archived jobs, and exposes Retry.
- **Jobs tab:** ready cards show company, title, match score, document links and the official posting. Exactly two actions remain: `AGENT APPLY` and `APPLIED MANUALLY`.
- **Apply backend:** `AGENT APPLY` runs guard, two-pass review evidence, presubmit and a visible Playwright submit; CAPTCHA or unknown required fields hand the page back. `APPLIED MANUALLY` never opens a browser.
- **Tracking after either action:** tracker row (date, link, match, applied-by, status), per-job record, narrow portal-domain mail check, and folder move out of `current/`. Dashboard tiles now show applied, agent, manual, ready and skipped from canonical tracker metrics.
- **Live refresh:** `/api/live` polling updates cards and counts without a manual reload.
- **Needs-my-attention answers:** when Agent apply stops on required portal questions, the card now shows one input per missing question plus `SAVE ANSWERS & RETRY`. Answers are written to the answers bank and Agent apply restarts; no terminal access is needed.
- **Stale-server 404 fixed:** duplicate UI servers could share `127.0.0.1:8765`, so a click could hit an old build without `/api/candidate/tailor`. The server now refuses a second bind, `start-ui.cmd` stops the old instance first, `/api/health` reports the build, and Playwright tests cover the real click path and the two Jobs actions.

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
- **Added** localhost-only `127.0.0.1` web UI with Start/Stop, prepared jobs, and per-job buttons; the current UI has exactly Search, Jobs, and Dashboard tabs.
- **Single-click UI:** consolidated the launchers into one Windows double-click file, `start-ui.cmd`, which starts the server hidden and opens the local URL. The current UI has Search / Jobs / Dashboard tabs, live tracker counts, per-job choices, and fixture-only validation/dry-run actions. macOS starts the same server manually with `python3 scripts/ui/server.py`.
- **Fixed Start on a fresh setup:** the UI now follows the documented start sequence — create/validate the checkpoint, seed both sweep cursor fields from the approved company list, initialize the tracker, then open the run. Failed starts release the stale lease and the dashboard shows the exact runtime error in a toast. Stop always releases the lock, including when the checkpoint was already stopped.
- **Dashboard details:** the UI reports run state, tracker status mix, responses, follow-ups, interview leads, and configured OpenCode model without exposing credentials; secondary content is now grouped in collapsed Details drawers.
- **Interviews in progress:** tracker summaries return active interview rows (excluding ended, rejected, declined, withdrawn, cancelled, and not-a-fit statuses) and separate pending recruiter-call/scheduling leads. The Dashboard exposes these in Details drawers with saved evidence and without inventing confirmed interviews.
- **Session search focus:** the Search-tab selector saves `search_focus` in the checkpoint, the briefing carries it to `job-search`, and `fresh_scan.py --focus` narrows discovery to IVI validation, test & validation, ADAS, autonomous driving, or HIL / SIL / MIL without widening the validation gate. The Jobs tab is capped at 12 attention-worthy roles.
- **Interview evidence display:** active interview rows now carry their saved evidence notes into the dashboard, and an active lead can have an empty applied date without the tracker or UI inventing one.
- **User-facing Search tab:** a single **Scan now** action opens a supervised run if needed and scans every approved board using `fresh_scan.py --all`; results, first-seen snapshots, and funnel records use data-owned helpers. The UI shows candidates, targeted JD review, coverage, held roles, and rejection reasons.
- **Architecture consolidated in README:** the canonical Mermaid flowchart, block reference, handoff statuses, and MCP scope now live together in `README.md`; separate diagram files and their dashboard/server routes were removed after their content was merged.
- **Gmail MCP:** dropped the failed Google remote OAuth path (no user Google OAuth client was available) and kept `gmail` out of repo config. The user-level `mcp-mail-server` uses IMAP/SMTP with an app password stored only in private config/secrets; SETUP documents setup, narrow checks, and troubleshooting.
- **Documentation roles:** `README.md` is the single architecture overview; SETUP/PREREQUISITES keep only setup-specific details, and `AGENTS.md` remains the binding contract.
- **Removed unreferenced files:** `agent/TOOLS.md`, `agent/MODEL_POLICY.md`, `scripts/maintenance/MAINTAIN.md`, and the one-off `scripts/maintenance/split_tailoring.py`. Two-pass reference/import audit found no runtime, config, test, or skill references; `AGENTS.md`, skills, and OpenCode agent files remain the active contract.

### Full-board discovery and three-tab control center

- **Full scan per click:** Search now visits every approved board with bounded concurrency, timeouts, retries, and polite host waits. The cursor resumes interrupted scans only; it no longer limits a normal run to a small rotating batch.
- **First-seen freshness:** Unknown dates are preserved and qualify once through snapshots under gitignored `data/discovery/`. The first full scan without snapshots is a one-time 30-day baseline; subsequent runs use deltas with 24-hour and 7-day preferences.
- **Auditable discovery:** Added title buckets, targeted JD gates, company verdict evidence, job-ID/URL dedupe, same-company held roles, coverage ranking, append-only funnel events, and review-only rule proposals. Candidate and rejection details are visible in Search's collapsed Scan details drawer.
- **Three-tab UI:** Replaced the previous multi-tab dashboard with exactly Search, Jobs, and Dashboard. Dashboard count tiles use canonical tracker metrics and exclude malformed mail-note rows. Prepared jobs expose document links, regeneration requests, stage/legal badges, and explicit per-job choices.
- **Policy correction:** Discovery prepares qualifying roles promptly, then honors the per-job choice; it does not apply immediately without the required gates and user intent.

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
| `README.md`, `SETUP.md`, `PREREQUISITES.md` | **Rewrite** | Document new architecture, UI, MCP scope, and live-data status; architecture diagram is a GitHub-rendered Mermaid flowchart in `README.md`. `data/PROJECT_STRUCTURE.txt` is legacy local data, not tracked, and is superseded by the diagram. |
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
