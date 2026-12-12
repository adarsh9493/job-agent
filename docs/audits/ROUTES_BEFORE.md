# ROUTES_BEFORE.md - HTTP routes in scripts/ui/server.py

Captured on branch `scan-fix` (base `phase1a-cleanup`, commit `8a89eef`) before any Part A-G change.
Every route lives in `Handler.do_GET` / `Handler.do_POST` (`scripts/ui/server.py`). "Caller" is a
line in `web/index.html` unless marked otherwise.

## GET

| Method | Path | Handler | Caller |
|---|---|---|---|
| GET | `/` and `/index.html` | inline: serves `web/index.html` | browser |
| GET | `/favicon.ico` | inline: 204 | browser |
| GET | `/api/state` | `boot()` | index.html:859 (refresh) |
| GET | `/api/jobs` | `jobs()` | index.html:859 (refresh) |
| GET | `/api/live` | `live_payload()` | index.html:860, 878 (1 s poll) |
| GET | `/api/health` | inline: build + pid | none in UI; tests/test_workflow_contract.py |
| GET | `/api/tracker` | `tracker_summary()` | index.html:859 |
| GET | `/api/metrics` | `metrics_payload()` | index.html:859 |
| GET | `/api/queue` | `queue_rows()` | index.html:859 |
| GET | `/api/search` | `search_snapshot()` | index.html:859, 887 (after skip) |
| GET | `/api/search/profile` | `search_profile_payload()` | index.html:845 |
| GET | `/api/file/<key>/<name>` | `job_file()` | index.html:659, 666, 673 |

## POST

| Method | Path | Handler | Caller |
|---|---|---|---|
| POST | `/api/start` | `set_mode("running")` | index.html:342 |
| POST | `/api/stop` | `set_mode("stopped")` | index.html:342 |
| POST | `/api/jobs/<key>/status` | `job_action(key, status)` | none |
| POST | `/api/jobs/<key>/regenerate` | `job_action(key, document)` | none |
| POST | `/api/jobs/<key>/apply` | `start_agent_apply(key)` | index.html:775 |
| POST | `/api/jobs/<key>/manual` | `applied_manually(key)` | index.html:792 |
| POST | `/api/jobs/<key>/answers` | `save_answers(key, payload)` | index.html:784 |
| POST | `/api/jobs/<key>/retry` | `retry_tailoring(key)` | index.html:801 |
| POST | `/api/jobs/<key>` | `set_choice(key, choice)` | index.html:694 |
| POST | `/api/focus` | `set_focus(focus)` | index.html:352 |
| POST | `/api/search/start` | `start_search()` | index.html:363 |
| POST | `/api/batch/start` | `start_batch()` | index.html:372 |
| POST | `/api/batch/stop` | `stop_batch()` | index.html:380 |
| POST | `/api/candidate/jd` | `prepare_candidate(payload)` | none |
| POST | `/api/candidate/tailor` | `start_tailoring(payload)` | index.html:540 |
| POST | `/api/candidate/skip` | `skip_candidate(payload)` | index.html:529 |
| POST | `/api/candidate/review` | `review_candidate(payload)` | none |
| POST | `/api/held/<key>` | `promote_held(key)` | index.html:589 |
| POST | `/api/validate` | `maintenance("validate")` | none |
| POST | `/api/dry-run` | `maintenance("dry-run")` | none |

31 routes (11 GET including the page and favicon, 20 POST). 7 have no UI caller:
`/api/health`, `/api/jobs/<key>/status`, `/api/jobs/<key>/regenerate`, `/api/candidate/jd`,
`/api/candidate/review`, `/api/validate`, `/api/dry-run`.
