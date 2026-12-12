# PHASE0_REPORT.md - stabilize in place

Branch: `phase0-stabilize` (based on `overnight-overhaul`, not merged).
Scope: the six steps in `AUDIT_REPORT.md`. No refactor, no new features, no dead-code removal.
Nothing under `data/` was written by any test or by this phase.

## Step results

| # | Change | Files | Verification command | Result |
|---|---|---|---|---|
| 1 | One data-root helper honouring `JOB_AGENT_DATA_DIR` (default `./data`); every runtime path routed through it; tests seed a throwaway tree and a browser guard blocks Chrome/Playwright launches | `scripts/runtime/paths.py` (new), `_common.py`, `checkpoint.py`, `archive.py`, `sweep.py`, `apply.py`, `gen.py`, `build_all.py`, `match_score.py`, `prepare_job.py`, `verify_pdf.py`, `jd_gates.py`, `scripts/ui/server.py`, `tests/support.py` (new), all 5 test modules | `python -m unittest discover -s tests -t tests` | PASS - 195 tests OK (5 browser tests skipped by design); 35/35 modules import; `data/` fingerprint: `NO CHANGES under data/` (297 files) |
| 2 | `replace_with_retry` (8 attempts, 20 ms exponential backoff, ~0.7 s cap) on every atomic writer; readers open-read-close; `/api/search`, `/api/state`, `/api/live` use one cached checkpoint read; checkpoint migration runs once at startup, not per request | `_common.py`, `checkpoint.py`, `discovery.py`, `companies.py`, `creds.py`, `migrate_state.py`, `tracker.py`, `scripts/ui/server.py`, `tests/test_session_runtime.py` | 200-write reader-race test + live server with 1 s UI polling for 60 s | PASS - 200 writes with a reader holding the file: 0 failures, final value correct; live poll: 1,129 writes, 0 write failures, `/api/state` 20x200, `/api/search` 20x200, `/api/live` 20x200, slowest request 1.03 s, no `WinError 5` in the server log |
| 3 | `reap_stale_lock`: dead PID releases the lease and resets `running` -> `stopped`; live PID is respected; Windows also checks the process image is Python; UI calls it at boot and on `/api/live` (max once per 5 s) and logs one `stale_lock_reaped` line | `scripts/runtime/checkpoint.py`, `scripts/ui/server.py`, `tests/test_session_runtime.py` | `test_session_runtime.py` (dead PID vs live PID) + boot against an isolated copy carrying the audit's dead-PID lock | PASS - dead PID: `reaped:true`, lock file gone, `mode: stopped`, one log line `{"event":"stale_lock_reaped","pid":2147483647,"mode":"stopped"}`; live PID: `reaped:false`, lock kept, `mode: running` |
| 4 | `AGENT APPLY` resolves the explicit per-job choice, then `profile.application_mode`, and refuses a manual job with the required sentence; Jobs gets an Agent/Manual toggle on the existing `POST /api/jobs/<key>` route (404 unknown key, 400 invalid choice); batch candidates skip manual jobs | `scripts/ui/server.py`, `web/index.html`, `tests/test_workflow_contract.py` | 4 contract tests + isolated server probe + browser click | PASS - manual default refused with `This job is set to manual. Choose Agent apply for this job to override.`; explicit agent choice proceeds (`status: applying`, worker started); fake key 404; `sometimes` 400; browser toggle flips `choice: job` and the refusal toast appears |
| 5 | One completion path: `job_action(applied)` delegates to `applied_manually`; all `Job.md` readers use `utf-8-sig`; legacy `Applied - manual` / `Applied - agent` statuses count in the Dashboard; `unattributed_applied` makes the totals reconcile | `scripts/ui/server.py`, `scripts/runtime/apply.py`, `finalize.py`, `match_score.py`, `tracker.py`, `tests/test_workflow_contract.py` | 3 new contract tests + real-data read-only metrics + browser manual apply | PASS - both paths reach the same record/stage/archive state; BOM `Job.md` parses in all 4 readers; fixture 85 applied / 2 agent / 5 manual / 78 unattributed; real tracker: `{"applied":85,"agent_applied":2,"manual_applied":5,"unattributed_applied":78}` |
| 6 | Full gate, blocker repros, UI inventory on port 8815 | none (verification only) | `python -m unittest discover -s tests -t tests`, `python scripts/maintenance/validate_all.py`, isolated server + headless Playwright inventory | PASS - 195 tests OK; `{"ok":true,"gates":{"tests":true,"opencode":true,"context":true,"dry_run":true}}`; inventory on `127.0.0.1:8815` covers Search / Jobs / Dashboard / sidebar; `data/` fingerprint unchanged |

## Audit blockers re-checked

| Audit item | Check | Result |
|---|---|---|
| B5 - second "applied" path skips archive/stage/record | `job_action(key, "applied")` now calls `applied_manually` (unit test asserts the delegation); live manual apply archived the folder and flipped `applied_manual` | PASS |
| B6 - Agent apply ignores `application_mode` / `apply_choices` | manual default refused with the exact sentence; explicit per-job agent choice proceeds | PASS |
| B7 / #29 - BOM `Job.md` loses the title | `_job_meta`, `_ready_docs`, `apply.job_meta`, `finalize.job_meta`, `match_score` all read `utf-8-sig`; BOM fixture returns the real title | PASS |
| #22 - Dashboard counts ignore legacy `Applied - manual` | legacy status now attributes to Manual; `agent + manual + unattributed = applied` | PASS |
| Step 2 blocker - `WinError 5` under UI polling | 1,129 writes during 60 s of 1 s polling with zero failures | PASS |
| Step 3 blocker - dead PID lock keeps the UI "running" | isolated boot reaps it and stops the mode | PASS |
| 404 path message | `/api/does-not-exist` -> `404 {"ok":false,"error":"not found"}` | PASS |
| Invalid JSON / invalid skip reason / path traversal | 400 / `ok:false` / 404 | PASS |

## UI inventory (port 8815, isolated data)

| Screen | Elements | Result |
|---|---|---|
| Sidebar | Search jobs, Jobs, Dashboard, Start/Stop, Refresh | PASS - views switch, Start/Stop flips `brief.mode` and `run.lock` held/free |
| Search | `scanFocus` select, `scanNow`, `scanDetails` | PASS - rendered, wired to `/api/focus`, `/api/search/start` |
| Jobs | `batchApply`, `batchStop`, per-job Resume / Cover letter / Job description / Official posting links, Agent apply / Manual toggle, `AGENT APPLY`, `APPLIED MANUALLY`, `jobsDetails` | PASS - toggle persists `choice`, refusal toast shows, manual apply removes the job from Jobs |
| Dashboard | `agentCount`, `manualCount`, applied list with Job link | PASS - 0 Agent / 1 Manual after one manual apply |

## Unfinished items and why

- B14 (inline IMAP check inside `finalize`) - medium, outside the six steps. Observed in the isolated run: the mail step reports `AUTHENTICATIONFAILED` and queues the request, it does not block the record.
- Doc drift from `AUDIT_REPORT.md` section 10 (`SETUP.md` full-JD panel, README "tabs", `data.md` sole-writer wording) - documentation, deliberately untouched.
- `prepare_job.ROOT` still resolves to `scripts/` while its data paths come from `paths.DATA`; latent pre-existing oddity, no observed failure.
- Real `data/state/run.lock` still holds the dead PID 12924. It is left in place on purpose: the next real UI boot reaps it (verified on an isolated copy). Touching real data during Phase 0 was not allowed.
- `build_all.py` / `render_pdf.py` still import Playwright at import time (excluded from the import check); not exercised by tests.

## New risks

1. `/api/state`, `/api/search`, `/api/live` now read one cached `state.json`. A request that lands exactly while the file is being replaced can return an empty payload for one poll; real readers no longer hold the file open, so replaces always succeed.
2. `replace_with_retry` gives up after ~0.7 s. Any future process that holds `state.json` open longer than that reintroduces the failure.
3. `AGENT APPLY` refuses with HTTP 200 and `ok:false` (the UI reads `ok`). API clients must check `ok`, not the status code.
4. Metrics gained `unattributed_applied`; a consumer comparing the metric dict exactly would see one extra key.
5. Migration now runs only in the server `main()`. A long-running server will not migrate a checkpoint written by a newer schema until it restarts (intended: migrations must not run on a request path).
6. Observed (pre-existing, not fixed): after Start/Stop the sidebar button label updates only on the next Refresh; closing the tab mid-poll logs a `ConnectionAbortedError` traceback in the server console.

## Commits

```
6c341d5  Phase 0 step 1: isolate every test from the real data folder
2f1e8a7  Phase 0 step 2: stop the state write crash and the poll contention
ffad7d8  Phase 0 step 3: reap a run lock whose PID is dead
344ef6a  Phase 0 step 4: gate Agent apply on the per-job choice
14d9283  Phase 0 step 5: one finalize path, BOM-safe Job.md, reconciled counts
<next>   Phase 0 step 6: phase 0 report
```

`AUDIT_REPORT.md` is untracked on this branch and was left as-is.
