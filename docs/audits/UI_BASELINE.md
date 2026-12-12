# UI_BASELINE.md - controls before any change

Branch `scan-fix` (base `8a89eef`). Server `scripts/ui/server.py` on **port 8830**, data = temp copy
of `data/` (no `browser-profile`) plus two fixture jobs (ACME_1, ACME_2). Headless Playwright;
everything below was observed, not inferred. Machine copy: `UI_BASELINE.json`.

Scan was run once with the focus selector set to "autonomous vehicle validation": 50/50 boards,
**1 candidate** (General Motors "Principal TLM, Driving Behavior Validation"), 6 held roles.

## Sidebar

| Element | Handler | Route | Status | State change |
|---|---|---|---|---|
| Search jobs / Jobs / Dashboard | `showView` index.html:322 | none | - | view switches |
| modeButton "Start" | index.html:337 | `POST /api/start` | 200 | mode running, lock held |
| modeButton "Stop" | index.html:337 | `POST /api/stop` | 200 | mode stopped, lock free (only after Refresh: the label lags) |
| Refresh | index.html:348 | 7 GETs (`/api/state`,`/api/metrics`,`/api/jobs`,`/api/tracker`,`/api/queue`,`/api/search`,`/api/live`) | 200 | re-render |

## Search

| Element | Handler | Route | Status | State change |
|---|---|---|---|---|
| `scanFocus` select | index.html:349 | `POST /api/focus` | 200 | `search_focus=autonomy` |
| `scanNow` | index.html:358 | `POST /api/search/start` | 200 | 50/50 boards, 1 candidate, mode running |
| Scan details | native | none | - | coverage table: 28/50 scanned, 15 no adapter, 7 unreachable |
| Official posting | href | external | - | - |
| Proceed with tailoring | index.html:540 | `POST /api/candidate/tailor` | not exercised | starts a tailoring run |
| skip reason select | index.html:471 | none | - | 6 options |
| Skip with no reason | index.html:496 | no request | - | toast "Choose a skip reason first" |
| Skip with reason | index.html:496 | `POST /api/candidate/skip` | 200 | candidate removed (1 -> 0) |
| Promote (held) | index.html:589 | `POST /api/held/<key>` | 200 | held role promoted |

## Jobs

| Element | Handler | Route | Status | State change |
|---|---|---|---|---|
| `batchApply` "Agent apply to remaining jobs" | index.html:370 | `POST /api/batch/start` | not exercised | starts a browser batch |
| `batchStop` | index.html:378 | `POST /api/batch/stop` | not exercised | hidden at baseline |
| Resume / Cover letter | href | `GET /api/file/...` | 200 (pdf) | - |
| Job description | href | `GET /api/file/<key>/Job.md` | 200 (markdown) | - |
| Official posting | href | external | - | - |
| Apply mode: Agent apply | index.html:687 | `POST /api/jobs/<key>` | 200 | `apply_choices[key]=agent` |
| Apply mode: Manual | index.html:687 | `POST /api/jobs/<key>` | 200 | default active |
| AGENT APPLY | index.html:775 | `POST /api/jobs/<key>/apply` | not exercised | opens the visible browser |
| APPLIED MANUALLY | index.html:792 | `POST /api/jobs/<key>/manual` | 200 | job archived, stage applied_manual, dashboard manual 5 -> 6 |
| How the two buttons work | native | none | - | - |

## Dashboard

| Element | Handler | Route | Status | Evidence |
|---|---|---|---|---|
| agentCount | renderCounts | `/api/metrics` | 200 | 2 |
| manualCount | renderCounts | `/api/metrics` | 200 | 6 |
| applied list | renderAppliedJobs | `/api/live`, `/api/tracker` | 200 | 8 rows; 2 + 6 + 78 = 86 applied |
| Job link | href | external | - | 5 legacy rows carry `href="Applied - manual"` (pre-existing) |

## Baseline health

- JS console errors: **0**. Server tracebacks: **0**.
- Not exercised (would start a real run): `/api/jobs/<key>/apply`, `/api/candidate/tailor`,
  `/api/batch/start`, `/api/batch/stop`. Their routes are covered by the contract tests.
- Observations to keep as the diff baseline:
  1. `scanStatus` text stays at "Scanning approved boards (49/50)" after a finished scan until Refresh.
  2. `modeButton` label lags after Start; a quick second click repeats Start instead of Stop.
  3. `ui.log` writes `stale_lock_reaped` with `pid: null` while nothing is reaped (the Part A1 bug).
