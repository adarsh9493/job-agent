# AUDIT_REPORT.md — job-agent

Audit date: 2026-12-12. Auditor scope: structure, backend, frontend, agent contract, dead code.
No project file was modified except this report. No application was submitted. No run was started
on the real data directory.

---

## 1. Executive summary

| Area | Score | One line |
|---|---|---|
| UI | **5 / 10** | All 7 controls I could reach answer correctly; but 7 backend routes are unreachable, one job field is silently lost, and polling nearly saturates the server. |
| Backend | **4 / 10** | Correct atomic-write intent is undermined by concurrent readers: a scan dies at random with `WinError 5`. Two tracker write paths disagree. |
| Architecture | **3 / 10** | The UI backend does the orchestrating itself and never calls the agent layer. No APPLY agent, no placeholder agent, no UI agent. |
| Code cleanliness | **5 / 10** | ~112 dead Python lines, 1 dead JS function, 5 dead CSS blocks, 4 orphan data files, 2 stale docs. |
| **Overall** | **4.5 / 10** | Works on the happy path, fails on isolation, concurrency and contract. |

**Top 5 blockers**

1. **Scan crashes mid-run (WinError 5).** Reproduced: scan died at 27/39 boards. `discovery.py:61` / `checkpoint.py:196` `os.replace` onto `state.json` fails while any reader holds the file open (proven with a 5-line experiment). The UI polls `/api/search` every 4 s during a scan, so the UI itself triggers the crash.
2. **Tests are not isolated.** The contract test appends to the real `data/state/ui.log` and `data/state/apply.log` and can launch a real visible Chrome. `validate_all.py` also runs `test_ui_playwright.py`, which boots the real server against real `data/`.
3. **Architecture ≠ target.** `.opencode/agent/` has 7 agents; target needs orchestrator + 3 sub-agents + UI agent. There is no APPLY agent (execution lives in `server.py`), no placeholder, no UI agent. `server.py` writes state directly, breaking "data is the sole tracking writer".
4. **Per-job apply choice is write-only.** `profile.application_mode = "manual"`, but `AGENT APPLY` (`server.py:703`) never reads it and never reads `state.apply_choices`. The only route that writes a choice (`/api/jobs/<key>`, `server.py:1273`) is never called by the UI and accepts nonexistent job keys.
5. **A run is "in progress" on paper only.** `state.mode = running` since 2026-12-01, `run.lock` `released:false` with a dead PID 12924, heartbeat 10 days old. The UI shows **Running** while nothing runs.

---

## 2. Pre-flight findings

| # | Check | Result |
|---|---|---|
| P1 | `data/state/run.lock` | `{"pid":12924,"since":"2026-12-01T00:08:21-05:00","heartbeat_at":"2026-12-02T11:18:43-05:00","released":false}`. PID 12924 **does not exist** (`Get-Process` empty). Age 10 d 2 h. Verdict: **stale lock, a run is recorded as in progress but is not.** Not deleted, not cleared. |
| P2 | `state.json` mode | `mode: "running"`, `since: 2026-12-01T00:08:21`. `boot.py` reports `lock: "free"` because `_lock_state()` expires the 12 h lease, but `mode` is never repaired → UI shows Running. |
| P3 | `NEEDS_MY_INPUT.md` | 4 open items: Scout Motors wrong "do you work for us" answer (row 117), citizenship audit, Torc submission, unexercised real OTP. This file is a leftover human-intake note, not consumed by any code. |
| P4 | `MORNING_REPORT.md` | 8.6 KB overnight-overhaul report referencing branch `overnight-overhaul` and commits `8f54068/66c5ae5/a6cca1b`. Stale artifact; `git status` is clean and no such branch is referenced by code. |
| P5 | Port 8765 listener | **PID 11688**, command `python scripts/ui/server.py`, started 2026-12-12 13:51:47. `/api/health` → `{"ok":true,"build":"2026-12-01-ui15"}`. Source `server.py` mtime 2026-12-02 10:16 → **server is NOT stale**; it was started after the last code change and its build string matches the source. |
| P6 | Test server | Started on **port 8799** from an isolated copy at `%TEMP%\ja-audit\repo` (400 files, `.git`/`.venv`/`browser-profile` excluded). `server.py:1526` reads `JOB_AGENT_UI_PORT`, so the port argument works. Real `data/` untouched by UI tests. |
| P7 | Real-data integrity | 297 files under `data/` (excluding `browser-profile`) fingerprinted (size+mtime) before/after test runs. Only `apply.log` (+319 B) and `ui.log` (+428 B) changed — see §9 T6. |

---

## 3. Frontend / UI

Legend — PASS: exercised on the isolated server, expected result. PARTIAL: reachable, only the validation/error branch exercised. SKIPPED – unsafe: would launch a browser, submit, or write real data.

| # | Element (id / label) | Handler (JS) | Route | Backend handler | Test result | Evidence | Severity | Suggested fix |
|---|---|---|---|---|---|---|---|---|
| 1 | `data-view="search"` Search jobs | `showView` (`index.html:340`) | none | none | PASS | `#view-search` visible, `#view-jobs`/`#view-dashboard` hidden | — | KEEP |
| 2 | `data-view="jobs"` Jobs | same | none | none | PASS | view toggle works | — | KEEP |
| 3 | `data-view="dashboard"` Dashboard | same | none | none | PARTIAL | view exists (`index.html:262`); counts depend on #22 | — | KEEP |
| 4 | `modeButton` Start | `index.html:363` | `POST /api/start` | `set_mode("running")` `server.py:1246` | PASS | `200 {"ok":true,"brief":{"mode":"running","lock":"held:<pid>"}}` | — | KEEP |
| 5 | `modeButton` Stop | same | `POST /api/stop` | `set_mode("stopped")` | PASS | `200 {"ok":true,"brief":{"mode":"stopped","lock":"free"}}` | — | KEEP |
| 6 | `refresh` Refresh | `index.html:374` | 7 GETs in parallel | `refresh()` JS | PASS | all 7 return 200 | — | KEEP, but see #28 |
| 7 | `scanFocus` dropdown | `onchange` `index.html:375` | `POST /api/focus` | `set_focus` `server.py:133` | PASS / bug | valid focus `200 ok:true`; invalid `200 {"ok":false,"error":"invalid search focus"}` | Low | HTML hardcodes 7 options (`index.html:211-217`) **and** `loadFocusOptions()` rebuilds from config — two sources of truth |
| 8 | `scanNow` Scan now | `index.html:384` | `POST /api/search/start` | `start_search` `server.py:286` | **FAIL** | `200 {"ok":true,"companies":[39 boards]}`; 24 s later `status=error`, `ERROR: [WinError 5] Access is denied: '...\.state.json.*.tmp'` at 27/39 | **Blocker** | See §5 B1 |
| 9 | `scanStatus` progress text | `renderSearch` `index.html:434` | poll `/api/search` | `search_snapshot` `server.py:233` | PASS | shows "Scanning approved boards (25/39)" | — | KEEP |
| 10 | `scanDetails` `<details>` | none (`index.html:229`) | `/api/search` payload | `renderScanDetails` | PASS | funnel/coverage/held render; `id="scanDetails"` unused in JS | Low | drop the unused id |
| 11 | Candidate "Official posting" link | `index.html:475` | external | — | PASS | `target=_blank rel=noopener` | — | KEEP |
| 12 | **"Proceed with tailoring"** | `startTailoring` `index.html:564` | `POST /api/candidate/tailor` | `start_tailoring` `server.py:573` | PARTIAL | empty payload → `200 {"ok":false,"error":"candidate needs a company, title and posting URL"}`; positive run not executed (writes folders + network) | Medium | positive path only covered by `test_ui_playwright.py`, which is unsafe (§9 T5) |
| 13 | Candidate skip-reason `<select>` | `index.html:497` | none (local) | — | PASS | options come from `search.skip_reasons` | — | KEEP |
| 14 | Candidate "Skip" | `index.html:514` | `POST /api/candidate/skip` | `skip_candidate` `server.py:836` | PASS | invalid reason → `{"ok":false,"error":"invalid skip reason"}` | — | KEEP |
| 15 | `batchApply` Agent apply to remaining | `index.html:396` | `POST /api/batch/start` | `start_batch` `server.py:510` | PASS (guard) | `{"ok":false,"error":"no remaining candidates to apply"}` — correct with empty queue; the multi-job loop itself is untested on real data | Medium | add a 2-job fixture test |
| 16 | `batchStop` Stop | `index.html:404` | `POST /api/batch/stop` | `stop_batch` `server.py:523` | PASS | `{"ok":true,"stop_requested":true}` | — | KEEP |
| 17 | `batchStatus` | `renderBatch` `index.html:411` | poll `/api/live` | `live_payload` `server.py:1374` | PASS | hidden when no batch | — | KEEP |
| 18 | Job doc links Resume / Cover / Job description | `index.html:685-700` | `GET /api/file/<key>/<file>` | `job_file` `server.py:1295` | PASS | resume `200 application/pdf`; `Job.md` `200 text/markdown`; `Job.exe` `404`; `../Job.md` `404` | — | KEEP (traversal guarded) |
| 19 | Job "Official posting" link | `index.html:705` | external | — | PASS | — | — | KEEP |
| 20 | **`AGENT APPLY`** | `startAgentApply` `index.html:779` | `POST /api/jobs/<key>/apply` | `start_agent_apply` `server.py:703` | PARTIAL | unknown key → `{"ok":false,"error":"job not found"}`. Success path **SKIPPED – unsafe** (launches visible Chrome). Static review: ignores `application_mode` and `apply_choices` | **High** | gate on the resolved per-job choice |
| 21 | **`APPLIED MANUALLY`** | `startManualApply` `index.html:796` | `POST /api/jobs/<key>/manual` | `applied_manually` `server.py:801` | PASS | full E2E on fixture job: `200 {"ok":true,"status":"submitted"…"tracker":{"row":120,"added":true},"archive":{"moved":true}}`; job then left `/api/jobs`; `manual_applied 0→1` | — | KEEP (best-behaved control) |
| 22 | Dashboard `agentCount` / `manualCount` | `renderCounts` `index.html:814` | `/api/metrics` | `metrics_payload` `server.py:1359` | **FAIL (data)** | `{"applied":85,"agent_applied":2,"manual_applied":0}` — 85 applied vs 2+0 accounted; 5 tracker rows have status `Applied - manual` that the notes-based counter never sees | High | count `Applied - manual` rows, or migrate those 5 rows |
| 23 | `appliedList` rows | `renderAppliedJobs` `index.html:818` | `/api/tracker` | `tracker_summary` `server.py:1347` | PASS | rows render with company/title/status/date | — | KEEP |
| 24 | Job `Retry` (tailoring error) | `retryTailoring` `index.html:805` | `POST /api/jobs/<key>/retry` | `retry_tailoring` `server.py:666` | PASS | unknown key → `{"ok":false,"error":"tailoring job not found"}` | — | KEEP |
| 25 | `SAVE ANSWERS & RETRY` + answer inputs | `index.html:748` | `POST /api/jobs/<key>/answers` | `save_answers` `server.py:774` | PASS (guard) | unknown key → `{"ok":false,"error":"job not found"}`; bank write path not exercised (would touch real `answers-bank.json`) | Medium | add a bank fixture test |
| 26 | Held roles `Promote` | `index.html:613` | `POST /api/held/<key>` | `promote_held` `server.py:866` | PASS (route) | route wired; no held roles present to promote | Low | — |
| 27 | `toast` | `index.html:326` | — | — | PASS | error toasts surface `result.error` | — | KEEP |
| 28 | Poll loop (4 s) | `index.html:880` | `/api/live`, `/api/search` | `live_payload`, `search_snapshot` | **FAIL (perf)** | `/api/live` **1.36 s**, `/api/search` **1.52 s**, `/api/state` 0.48 s per call; each spawns 5-14 Python subprocesses. At 4 s cadence the server is ~40 % saturated before any real work | High | one aggregate endpoint, in-process reads |
| 29 | Job card title | `renderJobs` `index.html:672` | `/api/jobs` | `_job_meta` `server.py:882` | **FAIL** | `Job.md` saved with a UTF-8 BOM → `title: ""` and the card shows `ACME · ACME_999`. Non-BOM file parses correctly (`"HIL Validation Engineer"`) | Medium | read with `utf-8-sig` at `server.py:890` |
| 30 | `scanFocus` value fallback | `index.html:432` | — | — | FAIL (latent) | `search.focus \|\| "ivi"` — `"ivi"` is no longer a valid key (`search-profile.json`), so an empty focus leaves the select blank | Low | use `profile.default` |
| 31 | 404 path "restart the UI with start-ui.cmd" | `api()` `index.html:295` | any 404 | — | PASS | `GET /api/does-not-exist` → `404 {"ok":false,"error":"not found"}`. Message is accurate for a missing route; the 8765 server is **not** stale (P5), so if a button 404s on 8765 the cause is a route/typo, not staleness | Low | soften the message |

**Routes with no UI caller at all** (see §8): `POST /api/candidate/jd`, `POST /api/candidate/review`, `POST /api/validate`, `POST /api/dry-run`, `POST /api/jobs/<key>/status`, `POST /api/jobs/<key>/regenerate`, `POST /api/jobs/<key>`.

---

## 4. Frontend / UI — what's good

| # | Element / behaviour | Why keep it | Evidence |
|---|---|---|---|
| G1 | `APPLIED MANUALLY` end-to-end | Tracker row, per-job record, mail check, folder archive and stage flip all happen in one call, and the job leaves Jobs | `server.py:801-833`; live test row 120 + `archive.moved:true` |
| G2 | Path-traversal guard on document serving | `Path(filename).name == filename` + `is_relative_to` + extension allow-list | `server.py:1295-1306`; `../Job.md` → 404 |
| G3 | Stage-driven screens | A job shows on exactly one screen; verified: after manual apply it disappeared from `/api/jobs` | `server.py:1146-1177`, `_set_stage` |
| G4 | Double-click protection | Tailoring and apply both return `already_running`/`already_tailored` instead of starting twice | `server.py:584-591`, `715-719` |
| G5 | Error surfacing | Every failed call renders `result.error` in a toast; no silent failures found | `index.html:291-333` |
| G6 | Disabled-state handling | Buttons disable on click and re-enable on the next poll | `index.html:714-733` |
| G7 | Single launcher with stale-server kill | `start-ui.cmd` stops an old `server.py` before starting; `allow_reuse_address = False` prevents two servers on one port | `start-ui.cmd:15`, `server.py:1520-1522` |
| G8 | Config-driven focus list | `/api/search/profile` rebuilds the dropdown from `config/search-profile.json` | `index.html:849-861` |
| G9 | Answer form only appears when needed | `questions` array drives inputs; empty → plain retry button | `index.html:734-772` |
| G10 | Accessible labels | `aria-label` on skip selects, `role="status" aria-live` on toast, `aria-hidden` on decorative dots | `index.html:279, 498` |

---

## 5. Backend logic

| # | Module / file | Function or route | Problem | Evidence | Severity | Suggested fix |
|---|---|---|---|---|---|---|
| B1 | `scripts/runtime/discovery.py` + `checkpoint.py` + `scripts/ui/server.py` | `_save_state` / `write_state_atomically` / `boot` / `search_snapshot` | **Concurrent read+replace of `state.json` crashes the scan.** Any reader holding `state.json` open makes `os.replace` fail with `WinError 5`; the UI polls `/api/search` every 4 s during a scan (which also calls `boot()` → `migrate_state --apply`) | `discovery.py:54,61`; `checkpoint.py:188,196`; `server.py:99,235`; live: scan `status=error` at 27/39; mechanism proven: `os.replace` on an open file → `PermissionError [WinError 5]`, succeeds after close | **Blocker** | One writer process/queue + a `.lock` file around state I/O; retry-with-backoff on `PermissionError`; make readers use a shared read lock; stop calling `migrate_state --apply` per request |
| B2 | `scripts/ui/server.py` | `start_search` → `_run_full_scan` progress callback | Two writers per company: `runtime_payload("discovery","record-scan")` then `save_state(...)` — plus the UI's `state.py get` readers | `server.py:342-375` | High | Same single-writer fix as B1 |
| B3 | `scripts/ui/server.py` | `_set_apply` | Read-modify-write of `apply_jobs` with **no lock**, called from worker threads | `server.py:1080-1085` vs locked `_set_tailoring:1071` | High | wrap in `_APPLY_LOCK` (or a `_STATE_LOCK`) |
| B4 | `scripts/ui/server.py` | `set_choice` + catch-all route | Accepts **any** key; persists `apply_choices["nope"]="agent"` for a job that does not exist. Any unknown `/api/jobs/<k>/<junk>` POST falls through to it | `server.py:1273-1286`, `1490-1492`; live: `POST /api/jobs/nope {"choice":"agent"}` → `{"ok":true,...}` | High | validate the key against `jobs()`; return 404 for unknown sub-routes |
| B5 | `scripts/ui/server.py` | `job_action("applied")` | Second, inconsistent "applied" path: writes the tracker but does **not** archive, flip the stage, or write a per-job record; title falls back to the folder name | `server.py:1314-1333`; live: row 119 created with `"title":"ACME_999"` while the job stayed on Jobs | High | delete this branch; route "applied" through `applied_manually`/`finalize` |
| B6 | `scripts/ui/server.py` | `AGENT APPLY` path | `start_agent_apply` never consults `profile.application_mode` (**currently `"manual"`**) or `state.apply_choices`; `apply_choices` is only read by `finalize.py` to delete the entry | `server.py:703-732`; `profile.json:4`; `finalize.py:201-215`; grep: only `set_choice` writes it | High | resolve the choice once (profile default → per-job override) and refuse `agent` when the choice is `manual` |
| B7 | `scripts/ui/server.py` | `_job_meta` | Reads `Job.md` with `utf-8`, not `utf-8-sig`; a BOM silently drops `# title` | `server.py:890`; live: BOM file → `title:""`, non-BOM → parsed | Medium | `encoding="utf-8-sig"` (as `_ready_docs` neighbours already do) |
| B8 | `scripts/ui/server.py` | `_run_batch` | `_batch_candidates` supplies `folder` from a stage row that `_run_full_scan` never populates (`server.py:392-396` sets no `folder`), so the "already tailored" branch can pass an empty folder to `start_agent_apply` | `server.py:449-451`, `484-497` | Medium | derive the folder from `tailoring_state`/`_already_tailored`, not from the stage row |
| B9 | `scripts/ui/server.py` | `boot()` | Runs `migrate_state.py --apply` **on every** `/api/state` and every `search_snapshot` call (a subprocess + migration check per request) | `server.py:97-108`, `235`, `291`, `686` | Medium | run the migration once at startup |
| B10 | `scripts/ui/server.py` | `state_value` / `save_state` / `run` | Each request spawns a Python subprocess per field read; `/api/live` = 5-14 processes, 1.4 s | latency test: `/api/live` 1.36 s, `/api/search` 1.52 s | Medium | in-process import of the runtime helpers, or one batched slice endpoint |
| B11 | `scripts/ui/server.py` | `main()` | `ensure_stages()` runs at startup and rewrites `state.json` before the server listens — a second writer racing any other process | `server.py:1527` | Medium | move seeding to an explicit data-agent step |
| B12 | `scripts/ui/server.py` | `do_POST` | No `Content-Type` check, no body-size cap (`Content-Length` trusted) | `server.py:1461-1462` | Low | cap at ~1 MB, reject non-JSON |
| B13 | `scripts/ui/server.py` | `maintenance` | `/api/validate` runs the full 182-test suite (and `dry-run`) synchronously inside a request handler | `server.py:1395-1404` | Low | separate maintenance CLI, not an HTTP route |
| B14 | `scripts/runtime/finalize.py` | `check_mail` | Every manual/agent record performs a live IMAP check inline; a slow/unreachable mailbox stalls the record step | `finalize.py:222-245` | Medium | queue the mail check (`mail_check_requests` exists already) |
| B15 | `scripts/runtime/apply.py` | `run()` → `_browser_submit` | Guard chain is correct (presubmit twice, second immediately before click) but the **dry-run path still launches visible Chrome** with the persistent profile | `apply.py:1085-1092`, `1025`, `1064` | Medium | headless + temp profile in dry-run |
| B16 | `scripts/scan/fresh_scan.py` | `scan_all` | No explicit close/atomic handoff for `first-seen.json` vs `state.json`; a crash can leave `last_search.status=running` with no resumer | `server.py:254-260` handles it, but only for `scan_version == 2` | Low | mark stale runs by heartbeat age |
| B17 | `scripts/maintenance/validate_all.py` | `main` | Runs `unittest discover` including `test_ui_playwright.py`, i.e. the real server + real `data/` | `validate_all.py:21`; §9 T5/T6 | High | separate "safe" and "live" suites |
| B18 | `scripts/runtime/mail_read.py` | `build_query` | Hard 30-day cap makes the two contract tests fail once the calendar moves past their hardcoded `2026-11-09` | `mail_read.py:48`; §9 T4 | Medium | inject "today" into the tests |
| B19 | `scripts/runtime/runtime_queue.py` | module | Generates `data/state/queue.md`, which does not exist; `AGENTS.md` tells the agent to read `queue.md`. The queue is effectively always empty | `_common.py:19`; no `queue.md` on disk; `/api/queue` → `[]` | Low | generate on demand at Start, or drop the doc reference |
| B20 | `scripts/runtime/company_policy.py` | `importance()`, `proposals()` | Read `importance` / `proposed_companies` keys that **do not exist** in `company-verdicts.json` → always `0` and `[]` | `company_policy.py:69-84`; config keys = `version, updated_at, purpose, excluded_companies, business_lines, verdicts` | Low | add the keys or delete the two UI panels they feed |
| B21 | `config/company-verdicts.json` | data | 29 of 50 verdicts are `unverified`; the "automotive-first classification" is therefore mostly unknown | `Counter({'unverified':29,'in':21})` | Low | backfill evidence or mark as unclassified |

---

## 6. Backend logic — what's good

| # | Module | Why keep it | Evidence |
|---|---|---|---|
| G1 | `_common.write_json`, `checkpoint.write_state_atomically` | Genuinely atomic writes (tempfile + `fsync` + `os.replace`), no half-written state after a crash | `_common.py:39-55`; `checkpoint.py:180-200` |
| G2 | `checkpoint` run lease | 12 h lease + PID check + `release`, so a Ctrl-C'd session does not brick Start | `checkpoint.lock_status`, `acquire_lock` |
| G3 | `guard.py` / `presubmit.py` | Fail-closed, evaluated twice, second call immediately before the click; also blocks LinkedIn/Indeed/Glassdoor | `apply.py:1025-1030`, `1064`, `1085-1090`, `1075-1077` |
| G4 | Citizenship / employer guards | H-1B can never select "U.S. Citizen/PR"; employer questions use profile employers | `apply.py:286-296`, `514-542`; `test_guard_presubmit` 21/21 |
| G5 | Path safety in `job_file` | name-only filename, extension allow-list, `resolve()`+`is_relative_to` | `server.py:1295-1306` |
| G6 | `tracker.metrics()` | Canonical counts, filters mail-note rows, derives agent/manual from notes | `tracker.py`; `test_workflow_contract:786-831` |
| G7 | Stage model | One stage per job, rank-based merge, ensured at startup | `server.py:926-1062` |
| G8 | Mail narrowness | One domain + date window + 30-day cap + never enumerates the inbox | `mail_read.build_query`, `search` |
| G9 | Scanner adapters | 7 board types with per-host waits, retries, coverage accounting; "no adapter = unsearched" honoured | `fresh_scan.py`; `search_snapshot.coverage` |
| G10 | Dedupe | Tracks job id, URL, `current/`, `history/`, `applications_old/` before tailoring | `_already_tailored` `server.py:1098-1119` |
| G11 | Test depth | 177 assertions in the contract suite alone, fixtures only, no network in unit tests | §9 |

---

## 7. Architecture fit

| Target role | Current file(s) that cover it | Status | Gap | Recommendation |
|---|---|---|---|---|
| **Main orchestrator** (delegates only) | `AGENTS.md`, `.opencode/agent/orchestrator.md`; in practice `scripts/ui/server.py` | **Partial** | The orchestrator *description* is right, but the real executor is `server.py`, which calls scan/tailor/apply/finalize itself and writes state. There are **two orchestrators**: the OpenCode one and the HTTP one. | Declare the UI backend a *controller* that only invokes the same data-owned CLIs; every decision goes through the agents |
| **Sub-agent 1 — JOB SEARCH** | `.opencode/agent/job-search.md`, `agent/skills/job-search/`, `scripts/scan/*` | **OK** | Emits the documented candidate shape; config-driven filters; no UI coupling problem | Keep; add the `WinError 5` hardening (§5 B1) |
| **Sub-agent 2 — APPLY** (a: manual, b: agent) | `apply-decision.md` (decision only), `agent/skills/application-fill/` (procedure), `apply.py` (execution), `server.py:703/801` (trigger), `finalize.py` (record) | **Partial / mis-scoped** | No agent owns APPLY. `apply-decision` explicitly "never submits". Manual mode has no agent at all — it is `server.py` + `finalize.py`. The per-job choice that both modes depend on is unreachable (§5 B4/B6). | Create one `apply.md` agent with `mode: manual \| agent`; move `start_agent_apply`/`applied_manually` triggers behind it; make `apply_choices` the single resolver |
| **Sub-agent 3 — PLACEHOLDER** | none | **Missing** | No stub exists | Add `.opencode/agent/placeholder.md` with `mode: subagent`, deny `edit`, deny `mcp__playwright__*`, deny `mcp__gmail__*`, body "reserved; do nothing" |
| **UI sub-agent** | none (`tests/test_ui_playwright.py` is a test, not an agent) | **Missing** | No agent verifies controls after a change | Add `ui-verify.md` + `agent/skills/ui-verify/SKILL.md` (draft in §12) |
| **Data sole writer** | `data.md`, `tracker.py`, `checkpoint.py` | **Redundant / violated** | `server.py` writes `state.json`, `job_stages`, `apply_jobs`, `tailoring_jobs`, `batch_apply`, `apply_choices`, `preparation_requests` directly; `finalize.py` writes stages too. Three writers. | Route all UI writes through one `data` entry point; forbid `save_state` outside it |
| `tailoring` agent | `tailoring.md`, `agent/skills/tailoring/`, `prepare_job.py` | **OK** | Shared build engine is genuinely reused by the UI | Keep |
| `feedback` agent | `feedback.md`, `mail.py`, `mail_read.py` | **OK** | Narrow scope respected | Keep |
| `interview-prep` agent | `interview-prep.md`, `render_pdf.py` | **OK** | — | Keep |
| `onboarding` / `company-research` skills | `agent/skills/onboarding/`, `agent/skills/company-research/` | **Orphan** | Not referenced by any agent file, `AGENTS.md`, or code; only `check_opencode.py:25` (a file-name allowlist) and `boot.py:81` (`onboarding_confirmed`) mention anything related | Either wire them into the orchestrator or move them to `docs/` |

---

## 8. Dead / stale / unnecessary code

Dynamic-use check performed for every row: repo-wide `grep` over `scripts/**/*.py`, `tests/*.py`, `web/index.html`, `agent/**/*.md`, `.opencode/agent/*.md`, `*.md`, plus a string/regex reference counter (route tables, config-driven names, subprocess paths).

| # | Category | File:line / path | What it is | Why it looks unused | Dynamic check | Verdict | Size |
|---|---|---|---|---|---|---|---|
| 1 | Python | `scripts/ui/server.py:878-879` | `_job_title()` | Whole-repo counter = 1 (definition only) | Y — grep + AST ref counter, no `getattr`/`importlib`/route table uses it | **SAFE TO DELETE** | 2 |
| 2 | Python | `scripts/ui/server.py:862-863` | `review_candidate()` | Only caller is route `/api/candidate/review`, which no JS calls | Y — checked UI fetch list and tests (tests only assert the route *string*) | PROBABLY UNUSED | 2 |
| 3 | Python | `scripts/ui/server.py:527-555` | `prepare_candidate()` | Only route `/api/candidate/jd`; no JS caller | Y — same | PROBABLY UNUSED | 29 |
| 4 | Python | `scripts/ui/server.py:1273-1286` | `set_choice()` | Only route is the catch-all `POST /api/jobs/<key>`; no JS caller; and it accepts bogus keys | Y — same | PROBABLY UNUSED (but see B4: delete or fix) | 14 |
| 5 | Python | `scripts/ui/server.py:1309-1344` | `job_action()` | Routes `/status` and `/regenerate` have no JS caller | Y — same | PROBABLY UNUSED (contains B5 bug) | 36 |
| 6 | Python | `scripts/ui/server.py:1395-1404` | `maintenance()` | Routes `/api/validate`, `/api/dry-run` have no JS caller | Y — same | PROBABLY UNUSED | 10 |
| 7 | Route | `server.py:1472-1477`, `1490-1492`, `1501-1504`, `1507-1508`, `1512-1515` | 7 orphan routes | No matching `fetch()` in `index.html` (list printed by the frontend scanner) | Y — fetch-path extraction vs route table | PROBABLY UNUSED (tests assert the strings at `test_workflow_contract.py:1150-1157`, so deleting needs a test edit) | ~21 |
| 8 | Frontend | `web/index.html:344-350` | `statusGroup()` | JS call counter = 1 (definition only) | Y — regex over the `<script>` block | **SAFE TO DELETE** | 7 |
| 9 | Frontend | `web/index.html` `<style>` | `.board`, `.tabs`, `.tile`, `.tiles`, `.topbar` | 0 occurrences in HTML/JS | Y — class extractor over style vs body | **SAFE TO DELETE** | ~12 |
| 10 | Frontend | `web/index.html:229` | `id="scanDetails"` | No JS reference (the `<details>` works without it) | Y — id extractor | **SAFE TO DELETE** (attribute only) | 0 |
| 11 | Frontend | `web/index.html:211-217` | 7 hardcoded focus `<option>`s | Duplicated by `loadFocusOptions()` from config | Y — traced both sources | REFACTOR (keep as fallback, mark it) | 7 |
| 12 | Python | `scripts/maintenance/check_opencode.py:7` | `import sys` | Never referenced | Y — AST F401 scan | **SAFE TO DELETE** | 1 |
| 13 | Python | `scripts/runtime/mail_read.py:23` | `from datetime import datetime` | Never referenced | Y — AST F401 | **SAFE TO DELETE** | 1 |
| 14 | Python | `scripts/runtime/runtime_queue.py:14` | `write_json` import | Never referenced in that module | Y — AST F401 | **SAFE TO DELETE** | 1 |
| 15 | Python | `scripts/runtime/tracker.py:19` | `from datetime import datetime` | Never referenced | Y — AST F401 | **SAFE TO DELETE** | 1 |
| 16 | Config | `config/company-verdicts.json` | `importance`, `proposed_companies` | **Absent** keys that code reads with defaults → features always 0/[] | Y — read every `config.get(...)` in `company_policy.py` | REFACTOR (add keys or remove consumers) | — |
| 17 | Config | `opencode.jsonc:6-28` | `context7`, `filesystem`, `github`, `sequential-thinking` MCP servers | No skill/agent/script in this repo references them; only `playwright` (apply) and user-level `gmail` are used | Y — grep for `mcp__`/server names; `check_opencode.py:11` *enforces* them, so they are a deliberate contract | KEEP (but note: 4 idle servers started per session) | — |
| 18 | Data | `data/profile/tailoring-jobs/` (15 JSON) | Per-job tailoring presets | **0 references** anywhere | Y — repo-wide grep for `tailoring-jobs` | PROBABLY UNUSED | 15 files |
| 19 | Data | `data/profile/unmatched-questions.json` | Question queue | 0 references | Y — repo-wide grep | PROBABLY UNUSED | 1 file |
| 20 | Data | `data/profile/prior-applications.md` | Historical list | 0 references | Y — repo-wide grep | PROBABLY UNUSED | 1 file |
| 21 | Data | `data/state/state.json.pre-schema-v1.bak`, `state.json.pre-schema-v1-30b22e8bb82d.bak` | One-time migration backups | Migration is idempotent and already applied (`schema_version` present) | Y — `migrate_state.py:79-98` only needs them for rollback | PROBABLY UNUSED (keep one as rollback) | 2 files |
| 22 | Data | `data/PROJECT_STRUCTURE.txt` | 2026-12-02 structure snapshot | Generated artifact, not read by code | Y — grep | SAFE TO DELETE (it is stale and duplicates this report) | 1 file |
| 23 | Doc | `MORNING_REPORT.md` | Overnight branch report | References an unmerged branch and commits; `git status` clean | Y — no code reads it | PROBABLY UNUSED | 8.6 KB |
| 24 | Doc | `NEEDS_MY_INPUT.md` | Human intake note | Not read by code; 3 of 4 items resolved in the file itself | Y — no code reads it | PROBABLY UNUSED (archive the Scout item first) | 2.0 KB |
| 25 | Doc | `CHANGELOG.md` 25 KB | History | Contains superseded statements (e.g. "IVI by default") | Y — historical by design | KEEP (it is the migration record) | — |
| 26 | Skill | `agent/skills/onboarding/`, `agent/skills/company-research/` | 2 skills | Not referenced by any agent file or `AGENTS.md` | Y — grep over agent files | REFACTOR (wire in or archive) | 2 files |
| 27 | Script | `scripts/maintenance/context_report.py` | Context-budget report | Only caller is `validate_all.py` | Y — grep | KEEP | — |
| 28 | Script | `scripts/runtime/migrate_state.py` | One-time migration | Still called on **every** UI request (B9) | Y — `server.py:99,1237` | KEEP (but call once) | — |
| 29 | Test | `tests/test_workflow_contract.py:1150-1157` | Asserts orphan routes exist | Guards dead code as if it were live | Y — read the test | REFACTOR | 8 |
| 30 | Dependency | `requirements.txt` | `playwright`, `openpyxl`, `pypdf` | All three imported (`apply.py`, `tracker.py`, `verify_pdf.py`) | Y — import grep; no undeclared third-party imports found | KEEP | — |
| 31 | Doc | `SETUP.md:109` | Describes a "full-JD side panel with `Prepare application`" | No such panel/button exists | Y — HTML inventory | PROBABLY UNUSED text → delete | 2 |
| 32 | Doc | `PREREQUISITES.md:39` | "per-job choices" in the UI | No per-job choice control exists | Y — control inventory | DELETE/REWORD | 1 |

**Totals**

| Verdict | Rows | Estimated removable |
|---|---|---|
| SAFE TO DELETE | 9 | ~27 Python lines + ~12 CSS lines + 1 attribute + 1 data file |
| PROBABLY UNUSED | 13 | ~112 Python lines, ~21 route lines, 7 files, ~11 KB docs |
| REFACTOR | 6 | — |
| KEEP | 5 | — |

**Estimated total if every SAFE TO DELETE and confirmed PROBABLY UNUSED item is removed:**
≈ **140 lines of Python**, **~19 lines of HTML/CSS**, **7 orphan files** (2 docs + 3 data + 2 backups) — about **3.5 % of the Python surface**, with a disproportionate readability gain because those lines sit in the middle of `server.py`.

**Proposed deletion order (lowest risk first)**

1. Unused imports (`#12-15`) — 4 lines, cannot break anything.
2. `_job_title` + `statusGroup` + unused CSS + `id="scanDetails"` (`#1,8,9,10`).
3. Stale docs `SETUP.md:109`, `PREREQUISITES.md:39`, `data/PROJECT_STRUCTURE.txt`, `MORNING_REPORT.md` (`#22,23,31,32`) — after copying the Scout item out of `NEEDS_MY_INPUT.md`.
4. Orphan data files `tailoring-jobs/`, `unmatched-questions.json`, `prior-applications.md`, one `.bak` (`#18-21`).
5. Orphan routes + their functions (`#2-7`) **only after** fixing B4/B5, because that deletes the bug rather than the symptom. Requires editing `test_workflow_contract.py:1150-1157` in the same commit.

---

## 9. Test results

| # | Test / script | Command | Result | Detail |
|---|---|---|---|---|
| T1 | `tests/test_data_slices.py` | `python tests/test_data_slices.py` | **PASS** 23/23 | `Ran 23 tests in 0.449s OK` |
| T2 | `tests/test_guard_presubmit.py` | `python tests/test_guard_presubmit.py` | **PASS** 21/21 | `Ran 21 tests in 0.103s OK` |
| T3 | `tests/test_session_runtime.py` | `python tests/test_session_runtime.py` | **PASS** 15/15 | `Ran 15 tests in 0.207s OK` |
| T4 | `tests/test_workflow_contract.py` | `python tests/test_workflow_contract.py` | **FAIL** 116/118 | `MailReadTests.test_query_uses_gmail_server_side_search_for_one_domain`: `ValueError: window too wide: 30 days max, narrow --since` (`mail_read.py:48`, called from the test with the hardcoded `2026-11-09`). `MailReadTests.test_search_never_enumerates_the_whole_inbox`: same error (`mail_read.py:99`). Both are calendar-bomb failures, not new code bugs. |
| T5 | `tests/test_ui_playwright.py` | not run | **SKIPPED – unsafe** | `test_ui_playwright.py:1-8,64-78` starts the **real** `scripts/ui/server.py` against the real `data/` (startup `ensure_stages()` + `/api/state` → `migrate_state --apply`), so it writes real `state.json`. |
| T6 | Test isolation probe | fingerprint 297 `data/` files before/after | **FAIL (isolation)** | `data/state/ui.log` → **15 475 B / 177 lines**, `data/state/apply.log` → **18 225 B / 171 lines**, both last written **2026-12-12 14:02:37**, i.e. by the audit's own test runs. Appended events include `"agent_apply_start","key":"ACME_1"`, `"agent_apply_submitted","dry_run":false`, `"manual_applied","key":"ACME_1"` and `"dry_run_browser_start"` (a real Chrome launch). The log grows on every suite run. `state.json`, `applications.xlsx`, `applications/`, `profile/`, `vault/` **unchanged**. |
| T7 | `scripts/maintenance/check_opencode.py` | `python scripts/maintenance/check_opencode.py` | **PASS** | `{"ok":true,"errors":[]}` |
| T8 | `scripts/maintenance/validate_all.py` | `python scripts/maintenance/validate_all.py` | **FAIL** (gates) | `{"ok":false,"gates":{"tests":false,"opencode":true,"context":true,"dry_run":true}}`, `Ran 182 tests in 25.895s FAILED (errors=2)` — the same two mail tests as T4. Note it runs 182 tests, i.e. it also runs T5. |
| T9 | `scripts/maintenance/dry_run.py` | not run standalone | **SKIPPED – unsafe** | `dry_run.py` patches `discovery._save_state` (safe), but its apply stage calls `apply_flow.run(..., dry_run=True)` which launches a **visible Chrome** with the persistent profile (`apply.py:1091-1092`, `1107-1108`). Its gate (`dry_run:true`) is reported by T8. |
| T10 | Syntax check, all `.py` | in-memory `compile()` (no `__pycache__` written) | **PASS** 42/42 | `files checked: 42 / syntax errors: 0` |
| T11 | Import resolution | AST F401/unused scan + module reference map | **PASS** | 0 unresolved imports; 4 unused imports (§8 #12-15); all 40 `scripts/` modules are referenced by import or by a documented subprocess path (no orphan modules) |
| T12 | UI endpoint battery | 29 requests to `127.0.0.1:8799` (isolated copy) | **PASS with findings** | See §3. No 5xx; every unknown route returns JSON 404/`ok:false`; invalid JSON body → `400`; traversal blocked |
| T13 | E2E on paper: Search → Tailor → Apply → Record | static trace + live partial | **PARTIAL** | Search: breaks at B1. Tailor: `prepare_job.py` shared engine is correct. Apply(manual): works end-to-end (row 120, archive moved). Apply(agent): blocked at B6 for a `manual` profile. Record: two divergent paths (B5). |

---

## 10. Doc drift and contradictions

| # | Doc claim | Reality | Severity |
|---|---|---|---|
| D1 | `SETUP.md:109` — Search page has "a targeted full-JD side panel with `Prepare application`" | No panel, no `Prepare application` button. The only action is `Proceed with tailoring` (`index.html:488`) | Medium |
| D2 | `PREREQUISITES.md:39` — UI has "per-job choices" | No per-job choice control exists; the choice route is unreachable (§5 B4) | High |
| D3 | `AGENTS.md` rule 1 — "LinkedIn/Indeed only as fallback" | `apply.py:1075-1077` hard-blocks those domains outright; `README.md:107` says "no LinkedIn/Indeed/Glassdoor" | Medium |
| D4 | `AGENTS.md` rule 9 + `apply-decision.md:18` — per-job choice overrides `profile.application_mode` | Nothing resolves the choice; `AGENT APPLY` ignores both (§5 B6). Profile says `manual` | **High** |
| D5 | `data.md` — "You are the only agent allowed to write `data/state`" | `server.py` writes `state.json` in 12 places and `finalize.py` writes stages | High |
| D6 | `AGENTS.md` slice CLIs — `runtime_queue.py view` / `data/state/queue.md` | `queue.md` does not exist; `/api/queue` returns `[]` | Low |
| D7 | `README.md:136` — "three top-level **tabs**" | Left-sidebar buttons, no tabs. Cosmetically stale | Low |
| D8 | `README.md:20` — "per-job choice" | Same as D2 | High |
| D9 | `CHANGELOG.md:26` — "a scan runs one selected keyword (IVI by default)" | Default is now `adas` (`search-profile.json:3`); the entry is historical but `index.html:432` still falls back to `"ivi"` | Low |
| D10 | `CHANGELOG.md:21, README.md:140` — Dashboard "only Agent/Manual counts" | True, but the counts are wrong for legacy rows (85 applied vs 2+0) | Medium |
| D11 | `.opencode/agent/*.md` permissions deny `mcp__gmail__*` for 6 agents | `opencode.jsonc` declares no `gmail` server; it is expected from the user-level config (`check_opencode.py:12-14`). Fine, but unverifiable from the repo | Low — UNVERIFIED |
| D12 | `MORNING_REPORT.md` — "Tests: 74/74 pass", branch `overnight-overhaul` | Current suite is 177 tests and 2 fail; branch not present | Low |
| D13 | `validate_all.py` docstring "offline validation" | It runs `test_ui_playwright.py`, which starts a live server and writes `data/state` | Medium |
| D14 | `AGENTS.md` — "Two-pass evidence in `<job folder>/review.json`" | `apply.py:115 write_review` writes it, but `server.py:643` **rejects** `review.json` as an "unexpected file" for the tailoring step and only tolerates it by name | Low |

---

## 11. Recommended fix order

Each step is safe or risky, with effort. Dead-code deletion comes before refactoring, as required.

| # | Step | Risk | Effort |
|---|---|---|---|
| 1 | Delete the SAFE TO DELETE items (§8 #1,8,9,10,12-15,22) — imports, `_job_title`, `statusGroup`, 5 CSS blocks, 1 attribute, 1 stale data file | **Safe** | 15 min |
| 2 | Stop the state race: one writer + `PermissionError` retry/backoff, or a process-wide `data/.state.lock` around every `state.json` read/replace. Remove `migrate_state --apply` from `boot()` | Risky (core) | 2-3 h |
| 3 | Make polling cheap: one `/api/overview` aggregate endpoint reading in-process, poll 4 s → keep 4 s but 1 request instead of 7 | Safe | 2 h |
| 4 | Resolve the per-job apply choice in one place and enforce it in `start_agent_apply` (B6); expose a UI toggle or honour `application_mode` | Risky (apply gate) | 2 h |
| 5 | Delete/fix the duplicate applied path (B5) and the catch-all choice route + validation (B4); then delete the 7 orphan routes and their functions (§8 #2-7) with a test edit | Risky (write path) | 2 h |
| 6 | Test isolation: `JOB_AGENT_DATA_DIR` override honoured by `_common.ROOT`; point every test at a temp copy; split `validate_all` into offline vs live suites; inject "today" into `mail_read` tests | Safe | 2-3 h |
| 7 | Fix `_job_meta` BOM encoding (B7) and legacy metric rows (B22/UI#22) | Safe | 30 min |
| 8 | Architecture: add `apply.md` (mode manual/agent), `placeholder.md`, `ui-verify.md` + skill (§12); move UI writes behind the `data` agent | Risky | 1 day |
| 9 | Split `server.py` (§11b) | Risky | 1-2 days |
| 10 | Doc reconciliation D1-D14 | Safe | 1 h |

### "Fix in place" vs "Split `server.py`"

| Option | Pros | Cons | Verdict |
|---|---|---|---|
| **Fix in place** | Smallest diff; you are applying again in hours; the 4 real bugs (B1, B4, B5, B6) are all local | `server.py` stays 1 545 lines mixing HTTP, scan, tailoring, apply, batch, staging and model detection | **Recommended first**, steps 1-7 |
| **Split into modules** | Each concern testable alone; clear ownership vs the agent contract | A big diff while the apply flow is fragile; every split risks breaking the one path that currently works | **Do after** you are applying again |

**Recommended split (7 modules, ~150-250 lines each)**

| Module | Responsibility |
|---|---|
| `scripts/ui/app/config.py` | `ROOT`, constants, `SERVER_BUILD`, `configured_model()`, `_jsonc_model()` |
| `scripts/ui/app/state_store.py` | the **only** place that reads/writes slices; the state lock; `PermissionError` retry; `state_value`, `save_state`, `runtime_payload` |
| `scripts/ui/app/search_service.py` | `search_snapshot`, `start_search`, `_run_full_scan`, `set_focus`, `skip_candidate`, `review_candidate`, `prepare_candidate` |
| `scripts/ui/app/tailor_service.py` | `start_tailoring`, `_run_tailoring`, `retry_tailoring`, `_ready_docs` |
| `scripts/ui/app/apply_service.py` | `start_agent_apply`, `_run_agent_apply`, `applied_manually`, `save_answers`, choice resolution, `_run_batch` |
| `scripts/ui/app/jobs_view.py` | `jobs()`, `_job_meta`, `_stage_*`, `ensure_stages`, `job_file`, tracker/metrics/live payloads |
| `scripts/ui/app/routes.py` | `Handler` + an explicit route table (`(method, pattern, function)`) instead of the `startswith` ladder |

---

## 12. Proposed spec for the UI sub-agent

`.opencode/agent/ui-verify.md`

```markdown
---
description: Verify every control in web/index.html against scripts/ui/server.py; reports, never submits
mode: subagent
permissions:
  - action: edit
    resource: "*"
    effect: deny
  - action: "mcp__playwright__*"
    resource: "*"
    effect: deny
  - action: "mcp__gmail__*"
    resource: "*"
    effect: deny
---

Read `agent/skills/ui-verify/SKILL.md`. Never submit an application, never start a scan against
real company boards, and never launch the apply flow. Report each control as PASS, FAIL, or
SKIPPED – unsafe, with the HTTP status and the response body.
```

`agent/skills/ui-verify/SKILL.md`

```markdown
---
name: ui-verify
description: Use after any change to web/index.html or scripts/ui/server.py. Re-test every UI control against an isolated server copy and report PASS/FAIL/SKIPPED.
---

# UI Verify

## Rules
- Work on a copy: `%TEMP%\ja-audit\repo` (or `/tmp/ja-audit/repo`), created with
  `.git`, `.venv`, `browser-profile` excluded. Never point a test at the real `data/`.
- Start the copy's server with `JOB_AGENT_UI_PORT=8799`. Never touch the 8765 server.
- Never call an endpoint that launches a browser, submits a form, or writes the real tracker.
  Mark those `SKIPPED – unsafe` and say what it would have done.
- Do not fix anything. Report only.

## Procedure
1. Inventory: extract every `<button>`, `<select>`, `<input>`, `<details>` and link from
   `web/index.html`. For each, record the id, the JS handler line, the `fetch()` path,
   the `server.py` route line and the handler function.
2. Cross-check: list routes in `server.py` with no UI caller and `fetch()` calls with no route.
   Any orphan route is a finding, not a pass.
3. Exercise each safe endpoint against port 8799 and record: status, body, whether state
   changed as expected, and any JS console error (Playwright headless against 8799 is allowed;
   headless only).
4. State-change checks: `POST /api/focus` → `state.search_focus` changes; `Start`/`Stop` →
   `brief.mode` flips and `run.lock` held/free; `Applied manually` on a fixture job → the job
   leaves `/api/jobs` and `manual_applied` increments by 1.
5. Negative checks that must always pass: unknown key → `ok:false`, path traversal → `404`,
   invalid JSON → `400`, invalid skip reason → `ok:false`.
6. Isolation check: fingerprint `data/**` (excluding `browser-profile`) before and after.
   Any change is a FAIL.
7. Output one table per screen (Search / Jobs / Dashboard / sidebar) with
   `# | element | handler | route | result | evidence | severity`, then a dead-wiring list.
```

---

### Evidence files kept outside the repo

`%TEMP%\ja-audit\` — `probe.py` (29-endpoint battery), `scan.py` (scan poll), `race.py` (WinError 5
proof), `latency.py`, `frontend.py` (dead CSS/JS/route scanner), `srv*.out/err`, and the isolated
repo copy. Nothing was written into the project tree except this report.
