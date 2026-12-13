# ROUTES_BEFORE_COVERAGE.md

Routes in `scripts/ui/server.py` on branch `coverage-fix` (base `scan-fix` @ `ed2e764`), before this prompt's changes.

| Method | Path | Caller |
|---|---|---|
| GET | `/` | browser |
| GET | `/index.html` | browser |
| GET | `/favicon.ico` | browser |
| GET | `/api/state` | index.html refresh() |
| GET | `/api/jobs` | index.html refresh() |
| GET | `/api/live` | index.html refresh() + 4 s poll |
| GET | `/api/health` | none |
| GET | `/api/tracker` | index.html refresh() |
| GET | `/api/metrics` | index.html refresh() |
| GET | `/api/queue` | index.html refresh() |
| GET | `/api/search` | index.html refresh() + poll + waitForTailoring |
| GET | `/api/search/profile` | index.html loadFocusOptions (no-profile fallback) |
| GET | `/api/file/<key>/<name>` | index.html document links |
| POST | `/api/start` | index.html modeButton |
| POST | `/api/stop` | index.html modeButton |
| POST | `/api/jobs/<key>/status` | none |
| POST | `/api/jobs/<key>/regenerate` | none |
| POST | `/api/jobs/<key>/apply` | none (legacy per-job route) |
| POST | `/api/jobs/<key>/manual` | none (legacy) |
| POST | `/api/jobs/<key>/answers` | none (legacy) |
| POST | `/api/jobs/<key>/retry` | none (legacy) |
| POST | `/api/focus` | index.html fallback select only |
| POST | `/api/search/start` | index.html Scan now + Retry failed boards |
| POST | `/api/candidate/jd` | none |
| POST | `/api/candidate/tailor` | none |
| POST | `/api/candidates/<key>/skip` | index.html candidate Skip |
| POST | `/api/apply/start` | index.html Agent apply (confirm) |
| POST | `/api/apply/stop` | index.html Stop after current job |
| POST | `/api/apply/answer` | index.html answer panel |
| POST | `/api/apply/attention` | index.html answer panel |
| POST | `/api/jobs/mark-manual` | index.html Mark applied manually |
| POST | `/api/tailoring/start` | index.html Proceed with tailoring |
| POST | `/api/candidate/review` | none |
| POST | `/api/held/<key>` | index.html Promote |
| POST | `/api/validate` | none |
| POST | `/api/dry-run` | none |

36 routes. No-caller routes are listed in the coverage report's "noticed, not fixed" section.
