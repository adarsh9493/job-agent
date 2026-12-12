# PHASE1A_REPORT.md - dead code removal

Branch: `phase1a-cleanup`, created from `overnight-overhaul` after it was fast-forwarded to
`phase0-stabilize` (`b5554a3`) and tagged `phase0-done`. Not merged.

Source of truth: `docs/audits/AUDIT_REPORT.md` section 8 (deletion order), plus
`docs/audits/PHASE0_REPORT.md`.

## Batches

| Batch | Items removed | Files / lines removed | Verification | Commit |
|---|---|---|---|---|
| Baseline fix (not an audit batch) | Reaper no longer kills the lease a started run just took; a `running` mode with no lock resets to stopped | `checkpoint.py` +31/-16, `test_session_runtime.py` +28 | suite 197 OK, `validate_all.py` ok, smoke 21/21 x4 | `d5a8dbe` |
| 1 | Audit rows 12-15 (unused imports) + the `os` import left over from Phase 0 | 4 files, 10 deletions / 5 additions (`check_opencode.py` -1, `mail_read.py` 1/1, `runtime_queue.py` 1/1, `tracker.py` 1/2) | py_compile 0, suite 197 OK, `validate_all.py` `{"ok":true,...}`, smoke 21/21 | `fde1856` |
| 2 | Audit rows 1, 8, 9, 10: `_job_title`, `statusGroup`, `.topbar/.tabs/.tiles/.tile/.board` styles (incl. media query), `scanDetails` id | 3 files, 32 deletions / 2 additions (`server.py` -4, `index.html` -27/+1, contract test 1/1) | py_compile 0, `node --check` 0, suite 197 OK, `validate_all.py` ok, smoke 21/21 | `28cc2d8` |

Every batch re-grepped the whole repo (scripts, tests, `web/`, agent/skill files, `.opencode`,
`opencode.jsonc`, route tables, `getattr`/`importlib`) before deleting; no name was referenced.

No test was weakened or skipped. The only test edits remove assertions about deleted things
(`id="scanDetails"`; the `docs` root check now expects exactly `docs/audits`).

## Tests that only covered deleted code

None. `_job_title`, `statusGroup`, the CSS rules and the removed imports had no tests.

## Skipped items and why

| Audit row | Item | Why skipped |
|---|---|---|
| 5 | `job_action()` | PROBABLY UNUSED, not SAFE TO DELETE. Batch 5 needs B4/B5 decisions. |
| 2, 3, 6, 7 | `review_candidate`, `prepare_candidate`, `maintenance`, 7 orphan routes | PROBABLY UNUSED. Deleting also edits `test_workflow_contract.py:1150-1157`, which guards the route strings. |
| 11 | 7 hardcoded focus `<option>`s | REFACTOR (keep as fallback). |
| 16 | `config/company-verdicts.json` missing keys | REFACTOR. |
| 18, 19, 20, 21, 22 | `data/profile/tailoring-jobs/`, `unmatched-questions.json`, `prior-applications.md`, one `.bak`, `data/PROJECT_STRUCTURE.txt` | All live under `data/`. Phase 1A rule: never touch `data/`. Row 22 is SAFE TO DELETE but stays until you say otherwise. |
| 23, 24 | `MORNING_REPORT.md`, `NEEDS_MY_INPUT.md` | PROBABLY UNUSED, not SAFE TO DELETE. |
| 25, 27, 28, 30 | CHANGELOG, `context_report.py`, `migrate_state.py`, `requirements.txt` rows | Verdict KEEP. No package was SAFE TO DELETE, so `requirements.txt` is unchanged. |
| 29 | Route-string assertions in the contract test | REFACTOR; only relevant if batch 5 runs. |
| 31, 32 | `SETUP.md:109`, `PREREQUISITES.md:39` | Not SAFE TO DELETE rows. Row 32 is now accurate: Phase 0 added the per-job Agent/Manual choice, so the text is no longer wrong. |

## PROBABLY UNUSED - the exact question for you on each

1. Row 2 `review_candidate` + `POST /api/candidate/review`: **Is a human review step on a candidate planned, or can the function and route go?**
2. Row 3 `prepare_candidate` + `POST /api/candidate/jd`: **Do you want a per-candidate "fetch full JD" action in the Search page, or can the function and route go?**
3. Row 5 `job_action` + `POST /api/jobs/<key>/status` and `/regenerate`: **Is anything outside the web UI (scripts, OpenCode prompts) calling these, or can both go?** (`applied` now delegates to the shared finalize path.)
4. Row 6 `maintenance()` + `POST /api/validate` / `POST /api/dry-run`: **Do you run these from the UI on purpose, or is `validate_all.py` from a shell enough?**
5. Row 7 the seven orphan routes: **Confirm that no external caller uses them** - then they can go with row 2/3/5/6 in one batch.
6. Row 11 hardcoded focus `<option>`s: **Keep as an offline fallback (my recommendation), or delete and rely on `config/search-profile.json` always being readable?**
7. Row 16 `config/company-verdicts.json`: **Should I add `importance`/`proposed_companies`, or delete the consumers in `company_policy.py`?**
8. Row 21 migration backups: **Keep one `.bak` for rollback (my recommendation), or none?**
9. Row 22 `data/PROJECT_STRUCTURE.txt`: **Safe to delete, but it is under `data/` - do you want me to remove it, or will you?**
10. Rows 23/24 `MORNING_REPORT.md` and `NEEDS_MY_INPUT.md`: **Archive to `docs/audits/`, or delete?** (The Scout item in `NEEDS_MY_INPUT.md` is not resolved.)
11. Row 26 `agent/skills/onboarding/`, `agent/skills/company-research/`: **Wire them into `AGENTS.md`, or archive the two skill folders?**
12. Row 29 route-string assertions: **If batch 5 runs, may I replace them with an assertion that the routes are gone?**

## Before / after counts

| Metric | Before (`phase0-done`) | After cleanup | Delta |
|---|---|---|---|
| Tracked files | 90 | 91 | +1 (`docs/audits/AUDIT_REPORT.md` added; the two reports moved) |
| Python files (`scripts/` + `tests/`) | 44 | 44 | 0 |
| Python lines (`scripts/` + `tests/`) | 13,201 | 13,237 | +36 (the run-lock fix and its 3 tests) |
| Cleanup-only Python deletions | - | 10 deleted / 5 added | net -5 |
| Cleanup-only frontend deletions | - | 27 deleted / 1 added | net -26 (19 CSS, 7 JS) |
| Files deleted | - | 0 | - (all remaining SAFE rows are under `data/`) |

Against the audit estimate for SAFE rows (~27 Python lines, ~12 CSS lines, 1 attribute, 1 data
file): 10 Python lines and 19 CSS lines actually went; the attribute went; the data file did not
(`data/` is off limits). The audit's 27 Python lines counted some PROBABLY UNUSED rows.

## New risks

1. The reaper now keeps any **fresh** lease even if its PID is dead. That is required because
   `checkpoint.py set-mode` owns the lease and exits. A crashed session therefore blocks Start
   until the 12-hour lease expires (`LOCK_MAX_AGE_HOURS`), which is the pre-existing design.
2. `reap_stale_lock` now rewrites `state.json` when `mode` is `running` and there is no lock. The
   next real UI boot will stop the mode your current `data/state/state.json` claims (it says
   `running` with no lock today). That is the intended repair, but it changes real state on the
   next start.
3. Removing the `scanDetails` id means any external automation selecting `#scanDetails` breaks;
   nothing in the repo did.

## Commits

```
387337f  docs: keep audit and phase 0 reports
d5a8dbe  fix: keep the fresh lease a started run just took
fde1856  cleanup batch 1: drop four unused imports (audit rows 12-15)
28cc2d8  cleanup batch 2: remove _job_title, statusGroup and dead styles (audit rows 1, 8, 9, 10)
<next>   docs: phase 1a changelog and report
```
