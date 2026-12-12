# SCAN_FIX_REPORT.md

Branch `scan-fix` (from `phase1a-cleanup`). Tags: `scan-fix-part-a`, `-b`, `-c`, `-c2`.

## Part C - JD-driven scan (pipeline + replay; the live scan was wired in Part D)

New files: `scripts/scan/jd_score.py` (gates, JD provider, scoring, tiers) and
`scripts/scan/replay_scan.py` (replay harness). `config/search-profile.json` gains the `scan`
and `scoring` blocks exactly as specified. `fetch_jd.py` and the live scan path are untouched,
so nothing the UI runs has changed yet.

C2 note: `fetch_jd.py` has **no cache** (verified). Per your decision, caching is added
*around* it in `jd_score.JdProvider` under `data/discovery/jd-cache/<sha1(url)>.json`;
`fetch_jd.py` is byte-identical. Cold replay: 14 fetched, 0 cached. Warm rerun against the
same copy: **0 fetched, 14 cached**, identical results - cached JDs do not count against the cap.

Findings from the replay:

1. The first replay failed one acceptance row: Waymo "Systems Test Engineer" was rejected at
   `duplicate-url` because `discovery._url_key()` stripped the query string, collapsing every
   `careers.withwaymo.com/jobs?gh_jid=...` URL onto one key. Part C2 fixes that helper (keep the
   query, drop tracking parameters, sort the rest) with three tests. Replayed again: the row is
   now **decided on its JD** (below threshold), and all three named rows pass.
2. The GM listing for "Integration and Validation engineer" carries location "United States"
   in the listing but its JD places the role in Herzliya, Israel. The location gate therefore
   cannot see it; the JD is what costs it points. Pre-existing adapter data problem.
3. Principal/staff/lead titles are penalised (-20) rather than gated, because C4 defines the
   seniority penalty and C7 requires the GM "Driving Behavior Validation" row to be decided on
   its JD. Consequence: GM "Principal TLM, Driving Behavior Validation" reaches Adjacent (45).
   Per your decision this stays; adding `principal`, `staff`, `lead` to `want.excluded_roles`
   later would hide them without code changes.
4. Calibration: GM validation roles sit at 35-45 because JD requirement extraction from prose
   yields noun phrases, so overlap stays low even when alignment is 100. The thresholds are
   applied exactly as configured; this is a tuning observation, not a code defect.
5. 5 JD fetches were unavailable (remote page errors or shorter than 400 chars); those postings
   were scored provisionally from the title and capped at Adjacent, per C3.

At checkpoint 2 no live scan or UI change had happened; Part D then wired this pipeline into `_run_full_scan` and the Search page.

## Part D - Search page (scan side)

Files: `scripts/ui/server.py`, `web/index.html`, new `scripts/scan/jd_scan.py`,
`scripts/scan/jd_score.py` (themes field), `tests/test_workflow_contract.py`.

- **D1** the keyword-focus dropdown is gone. One line reads
  `Scanning for: ADAS/AV validation · HIL/SIL · test automation · validation-led integration · senior engineer`,
  with a collapsed `Advanced: narrow results by theme` section holding one checked chip per profile
  theme. With no career profile the page prints the build command and falls back to the old focus
  select (the only place `/api/focus` is still used).
- **D2** `Scan now` still scans every approved board.
- **D3** the summary line is rendered verbatim from `last_search.summary`.
- **D4** the banner is two lines (no adapter / failed to fetch) plus `Retry failed boards`, which
  posts `{"keys": [...]}` to `/api/search/start`. Validation is server-side: empty -> 400
  `empty board list`, unknown -> 400 `unknown board`, not currently failed -> 400
  `board is not currently failed` (all three verified live).
- **D5** the sidebar group is labelled `Session (Start/Stop)` with the subtitle
  `Scan now starts it automatically; Stop ends it.` Behaviour unchanged.
- **D6** zero candidates prints `No candidates in the last scan. Top reasons: ...` from
  `rejection_counts`.
- **D7** Scan details shows Company / Found / Title / JD pass / Rejections with a Totals row.

Old scan path replaced for the UI: `_run_full_scan` now calls `scripts/scan/jd_scan.py`, which
fetches boards with the existing scanners, applies the C1 gates + JD scoring, and feeds
`discovery.record-scan` (unchanged) for first-seen, company and one-per-company selection. Scored
fields (`tier`, `score`, `alignment`, `overlap`, `matched`, `gaps`, `evidence`, `jd_status`,
`provisional`, `themes`) are merged onto the recorded candidates and held rows.
`last_search` gains `summary`, `failed`, `failed_keys`, `board_health`, `rejection_counts`.

### UI diff vs Step 0.4 baseline

| Element | Before | After | Class |
|---|---|---|---|
| Keyword focus select (`scanFocus`) | present | removed (fallback only, no profile) | removed-intended (D1) |
| `scanningFor` line | - | new, profile themes + band | new (D1) |
| `scanAdvanced` details + `themeChips` | - | new, 4 checked chips | new (D1) |
| `scanSummary` line | - | new, exact D3 template | new (D3) |
| Banner | one line `Unscanned boards: ...` | two lines + `Retry failed boards` | changed (D4) |
| `Session (Start/Stop)` label + subtitle | none | new | new (D5) |
| Scan details columns | Company/Found/Title/Fresh/Eligible/Not dup/JD pass/Rejections | Company/Found/Title/JD pass/Rejections + Totals | changed (D7) |
| Start/Stop, Refresh, Scan now, nav, Jobs, Dashboard rows | unchanged | unchanged | kept |

Evidence captured live on port 8839: `28/50 boards read · 15 no adapter · 7 failed · 4956 postings ·
166 passed title · 19 within 7 days · 19 JDs scored (10 fetched, 0 cached, 9 unavailable) · 0 candidates`;
banner `15 boards have no adapter (cannot be scanned)` then `7 boards failed to fetch [Retry failed boards]`;
details totals `4956 / 166 / 0`; chips all checked; no console errors.

Two tests were rewritten because their controls were intentionally replaced (named in the commit):
`test_full_scan_persists_candidates_and_held_roles_without_cursor_batching` now stubs
`jd_scan.scan_all` (the scan moved behind the JD pipeline), and
`test_ui_has_live_run_and_applied_jobs_details` expects `scanningFor`/`scanSummary`/`themeChips`
and asserts `scanFocus` is gone. Four new `FailedBoardRetryTests` cover the D4 validation.
A `BrokenPipeError`/`ConnectionAbortedError` guard in `_send` keeps closing a tab mid-poll from
printing a server traceback (regression-gate requirement).

Also fixed while wiring: `jd_scan` sets `counts.title` so the details Totals row shows real title
counts, and `search_snapshot` filters funnel rows to the current `run_id` so totals are not summed
across old runs.

## Part E - candidates: Skip / Proceed with tailoring

Files: `scripts/ui/server.py`, `web/index.html`, `scripts/scan/jd_scan.py`,
`scripts/tailoring/prepare_job.py`, `tests/test_workflow_contract.py`,
`tests/test_ui_playwright.py`.

- **E1** each candidate row is now: title, `company · posted`, tier badge, `Score N`,
  `provisional` when applicable, `Matched:` and `Gaps:` (up to 3 each), the `Official posting`
  link and exactly one button, `Skip`. Verified live on a fixture copy: three rows, each with
  `["Skip"]` and one link; no other buttons.
- **E2** `POST /api/candidates/<key>/skip` (no body) stores
  `skipped_candidates[key] = {skipped_at}` and returns 200; unknown key -> 404 `not found`.
  The row is removed from the DOM immediately. Skipped keys are checked in `jd_score.evaluate`
  (C1 step 6) by giving each posting its `discovery._job_key` before evaluation. The old
  reason picker, its second confirmation, `/api/candidate/skip`, `skip_candidate()` and
  `_SKIP_REASONS` are gone.
- **E3** one header button `Proceed with tailoring ({N})` calls `POST /api/tailoring/start`.
  The worker walks the remaining candidates in page order, one at a time, reusing
  `start_tailoring`/`_run_tailoring`; a second click while running returns 409
  `tailoring already running`; progress is `Tailoring {i} of {N} - {company}, {title}`; a failure
  is written as `Needs attention: <reason>` on that candidate and the batch continues. A tailored
  job leaves Search via the existing stage filter. Per-job wait is capped at 300 s.
- **E4** `Job.md` now carries `Tier`, `Matched`, `Gaps`, a `## JD evidence` section, the posting
  link, the job description and visa sponsorship, next to the match score. Visa "No sponsorship"
  is still blocked by the eligibility gate before any document is written.

Live evidence (fixture data, port 8841): header `Proceed with tailoring (3)` -> after one skip
`(2)`; `POST /api/tailoring/start` -> 200 `{total: 2}`; a second call -> 409
`tailoring already running`; progress text `Tailoring 1 of 2 - Acme Robotics, ADAS Validation
Engineer`. Unknown skip key -> 404. No console errors (one deliberate 404 fetch).

Tests changed because the controls moved (named here and in the commit):
`test_skip_success_hides_candidate_from_live_search_and_saved_snapshot` now exercises
`skip_candidate_key` and the `{skipped_at}` shape; `test_candidate_rows_have_the_requested_actions_
and_explicit_skip` now asserts the new row (tier/score/matched/gaps, one Skip button, no reason
picker); `test_ui_has_status_tracker_queue_and_check_endpoints` swaps `/api/candidate/skip` for
`/api/candidates/` and adds `/api/tailoring/start`; `test_ui_uses_minimal_local_accessible_styles_
and_live_metrics` drops the removed tokens and adds the new helpers;
`test_new_routes_exist` expects `/api/tailoring/start`; the gated Playwright test now clicks the
header button. Added: `TailoringBatchTests` (order, failure-continuation, 409, remaining-filter),
`JobMdTests` (E4 fields) and a 404 skip test.

`discovery.record_skip` (the data helper) still exists but no longer has a UI caller; left in
place per the no-dead-code-removal rule and listed in the report's "noticed, not fixed".

## Part F - Jobs page: one Agent apply path

Files: `scripts/ui/server.py`, `web/index.html`, new `scripts/runtime/apply_batch.py`,
`config/search-profile.json`, `tests/test_workflow_contract.py`, `tests/test_ui_playwright.py`.
`scripts/runtime/apply.py`, `guard.py`, `presubmit.py` and `finalize.py` are untouched (called only).

- **F1** every per-job action button is gone: Agent apply, Applied manually, the Phase 0
  Agent/Manual toggle, Regenerate and Retry. A row now shows a selection checkbox (checked by
  default, unchecked state kept in the page across polls), `company · title`, the status badge,
  tier and score, and the Resume / Cover letter / Job.md / Official posting links. Badge values:
  Ready, Applying, Waiting for you (CAPTCHA), Needs your answer, `Needs attention: <reason>`.
  A submitted job leaves Jobs through `finalize` immediately.
- **F2** two global buttons act on checked rows only: `Agent apply (N)` and
  `Mark applied manually (N)`, both disabled at zero or while a batch runs.
- **F3** `POST /api/jobs/mark-manual {"keys":[...]}` runs the single `applied_manually` path per
  key and returns per-key results; empty -> 400 `keys are required`, unknown -> 404.
- **F4** `Agent apply` opens one confirmation panel listing the company/title pairs with
  `Apply to N jobs` / `Cancel`, then posts `{"keys":[...],"confirm":true}` to
  `POST /api/apply/start`. Missing confirm or empty keys -> 400 `explicit confirm and keys
  required`; unknown key -> 404; a key in `current/` but not on Jobs -> 400 `job is not on the
  Jobs page`; a running batch -> 409 `apply batch already running`. The profile
  `application_mode` refusal, `apply_choices`, `resolved_choice`, `set_choice` and the Phase 0
  choice route are removed.
- **F5** `scripts/runtime/apply_batch.py` opens one visible persistent Chrome at batch start and
  reuses the same page for every job, waits `apply.delay_between_jobs_seconds` between jobs, and
  reuses `apply._browser_submit`, so the two-pass review, `guard.evaluate` and
  `presubmit.evaluate` run before every submit. CAPTCHA is never bypassed: the badge becomes
  `Waiting for you (CAPTCHA)` and the worker waits `apply.captcha_wait_seconds` before marking
  Needs attention and continuing. Missing answers raise `Needs your answer`, show one panel at
  the top of Jobs (company, title, question, input, `Save and continue`,
  `Mark this job Needs attention`), save through `answers.py add` and resume; after
  `apply.answer_wait_seconds` the job is marked Needs attention and the batch continues. On a
  real submit it calls the single `finalize` path. A dry-run never clicks Submit.
- **F6** while running, the Jobs action row shows `Stop after current job` and
  `Applying {i} of {N} - {company}, {title}`. `POST /api/apply/stop` sets a stop flag checked
  between jobs and during waits (never mid-submit); the sidebar Stop requests the same safe stop
  before releasing the session.
- **F7** `apply_batch.py --dry-run` (and `JOB_AGENT_APPLY_DRY_RUN=1` from the UI) fills, verifies
  twice and stops; the row shows the dry-run reason instead of disappearing.
- **F8** removed in the same commit: `batchApply`/`batchStop` buttons, `renderBatch`,
  `/api/batch/start`, `/api/batch/stop`, `start_batch`, `stop_batch`, `_run_batch`,
  `_batch_candidates`, `_set_batch`, `batch_state`, `_wait_batch`, and the `batch` key in
  `/api/live`. `ROUTES_BEFORE.md` shows no caller for those routes other than the removed UI and
  tests.

Live evidence (fixture copy, port 8843): Jobs row rendered with **0 buttons**, one checked
checkbox and the four links; header counts `Agent apply (1)` / `Mark applied manually (1)`;
confirm panel listed the company/title with `Apply to 1 jobs` / `Cancel` and Cancel hid it;
`/api/apply/start` returned 400 for empty keys and for a missing confirm, 404 for an unknown key;
`/api/jobs/mark-manual` returned 400 for empty keys. No console errors.

Tests changed because the controls were removed (named here and in the commit):
deleted `test_agent_apply_refuses_a_job_left_on_the_manual_default`,
`test_agent_apply_proceeds_on_an_explicit_per_job_choice`, `test_unknown_job_key_is_a_404`,
`test_invalid_choice_is_a_400`, `test_choice_route_sets_the_agent_override` and the old
`BatchTests` class; `test_agent_apply_guards_double_clicks_and_starts_a_worker` and
`test_agent_apply_retries_a_needs_attention_job` lost their `apply_choices` patches;
`test_search_config_and_batch_endpoints_are_wired` became
`test_search_config_and_apply_endpoints_are_wired`; the two gated Playwright tests now assert
zero per-row buttons and the global answer panel. Added `ApplyBatchTests` (validation, 409,
event-to-badge mapping, mark-manual, safe stop).

Legacy routes that no longer have a UI caller (`/api/jobs/<key>/apply`, `/manual`, `/answers`,
`/retry`, `/status`, `/regenerate`) are left in place and listed in "noticed, not fixed".

## Replay candidate detail (evidence per candidate)

| Company | Title | Matched (weight order) | Gaps | Evidence (JD sentences, 25 words max) |
|---|---|---|---|---|
| Lucid Motors | Sr. Test Engineer, DU | validation, verification, integration | mechatronics, traction-motor, eol, dynamometer, nvh | Maintain angle-torque verification standards and DC/EC tool integration, calibration status and traceability for DU assemblies. / The Senior Test Engineer role will be responsible for production test engineering across Drive Unit end-of-line (EOL), noise, vibration and harshness (NVH), electrical and torque-verification / Validation, Correlation and Diagnostic Coverage / Support FAT/SAT, commissioning, equipment acceptance, safe launch, run-at-rate and capacity verification with objective evidence and disciplined punch-list closure. / Control test-application, database, product-configuration, process, software and limit changes through documented risk assessment, approval, validation, revision history and rollback or containment planning. |
| General Motors | Principal TLM, Driving Behavior Validation | autonomous vehicle, autonomous driving, av, perception, validation, v&v | machine learning, robotics, software engineering, data science, qualifications | Experience with autonomous driving, robotics, or other safety-critical domains , especially in perception, prediction, planning, validation, safety, or systems engineering roles. / As a Principal TLM - Driving Behavior Validation on the Software Validation team within the AV organization, you will lead a team focused on building / The Autonomous Vehicle (AV) organization is dedicated to advancing the development of autonomous vehicles through cutting-edge simulation technologies and novel iterative development processes. / You will partner closely with autonomy, simulation, safety, and product teams to define how behavior is judged against human drivers and integrate behavior critic signals / The Software Validation team focuses on unlocking software launches and continuous release decisions via simulation-led verification and validation strategies, prototypes, and protocols. |
| General Motors | Staff Software Systems Engineer - Autonomous Vehicles Validation Confidence | adas, autonomous vehicle, av, validation | av, safety-relevant systems, automated triage, scorecards, confidence metrics | Set technical direction for how we evaluate autonomous vehicle (AV) software and establish confidence in its performance. / Set and evolve the strategy for AV validation confidence across simulation and on-road testing, including coverage, sampling, metrics, confidence, and regression detection. / Lead analysis and triage of AV deficiencies, regressions, uncertainty, and data issues; improve validation throughput and repeatability. / Experience with AV testing, simulation, scenario-based evaluation, large-scale test execution, or validation infrastructure. / Experience with production AV or ADAS stacks, safety-relevant systems, automated triage, or behavioral failure analysis. |

## Route mapping after Parts C-G

| Route | State | Caller now |
|---|---|---|
| GET `/`, `/favicon.ico`, `/api/state`, `/api/jobs`, `/api/live`, `/api/health`, `/api/tracker`, `/api/metrics`, `/api/queue`, `/api/search`, `/api/search/profile`, `/api/file/<key>/<name>` | kept | page / poll / links |
| POST `/api/start`, `/api/stop` | kept | sidebar (Stop also requests the apply batch stop) |
| POST `/api/search/start` | kept + `keys` | Scan now / Retry failed boards |
| POST `/api/candidates/<key>/skip` | **new** | candidate Skip |
| POST `/api/tailoring/start` | **new** | Proceed with tailoring |
| POST `/api/apply/start`, `/api/apply/stop`, `/api/apply/answer`, `/api/apply/attention` | **new** | Jobs global actions and answer panel |
| POST `/api/jobs/mark-manual` | **new** | Mark applied manually |
| POST `/api/focus` | kept | only the no-profile fallback select |
| POST `/api/held/<key>` | kept | Promote in Scan details |
| POST `/api/validate`, `/api/dry-run`, `/api/candidate/jd`, `/api/candidate/tailor`, `/api/candidate/review` | kept, no UI caller | - |
| POST `/api/jobs/<key>/apply`, `/manual`, `/answers`, `/retry`, `/status`, `/regenerate` | kept, no UI caller | - |
| POST `/api/batch/start`, `/api/batch/stop` | **removed** | - |
| POST `/api/jobs/<key>` (choice) | **removed** | - |
| POST `/api/candidate/skip` (reason) | **removed** | - |

## Final UI diff (Step 0.4 baseline -> after Part F)

| Element | Before | After | Class |
|---|---|---|---|
| Search focus select | present | removed; profile line + Advanced theme chips | removed-intended / new |
| `scanningFor` line | - | `Scanning for: themes · band` | new |
| `scanSummary` line | - | exact D3 template | new |
| Banner | one `Unscanned boards:` line | no-adapter line + failed line + `Retry failed boards` | changed |
| Scan details | 8 columns | Company/Found/Title/JD pass/Rejections + Totals | changed |
| Candidate row | Official posting, Proceed with tailoring, skip reason select, Skip | tier, Score, matched/gaps, provisional, Official posting, one Skip | changed |
| Candidates header | counter only | `Proceed with tailoring (N)` + progress | new |
| Sidebar run group | mode dot + Start/Refresh | `Session (Start/Stop)` + subtitle | changed |
| Jobs row | Agent apply / Manual toggle, AGENT APPLY, APPLIED MANUALLY, Retry | checkbox, badge, tier/score, links only | changed |
| Jobs global actions | `Agent apply to remaining jobs` batch | `Agent apply (N)`, `Mark applied manually (N)`, confirmation panel | changed |
| Answer panel | per-card inputs + SAVE ANSWERS & RETRY | one top panel with Save and continue / Mark Needs attention | changed |
| Stop/progress | batch Stop + status | `Stop after current job` + `Applying i of N - company, title` | changed |
| Dashboard | Agent/Manual counts + applied list | unchanged | kept |
| Start/Stop, Refresh, nav, links | unchanged behaviour | unchanged | kept |

## Verification per part

| Part | Suite | validate_all | py_compile + node | UI inventory |
|---|---|---|---|---|
| 0 baseline | - | - | - | recorded on 8830 |
| A | 202 OK | ok | 0 / 0 | identical (repeated Promote counts only) |
| B | 207 OK | ok | 0 / 0 | identical |
| C | 207 OK | ok | 0 / 0 | identical |
| C2 | 210 OK | ok | 0 / 0 | identical |
| D | 214 OK | ok | 0 / 0 | intended Search diff (select removed, chips/summary/retry added) |
| E | 219 OK | ok | 0 / 0 | candidate row single Skip; tailoring 200/409/progress live |
| F | 220 OK | ok | 0 / 0 | Jobs rows 0 buttons, 2 global buttons; apply validation live |
| G (final) | 235 OK (6 browser tests skipped) | {"ok":true} | 0 / 0 | static + gated G13 checks pass |

## New risks

1. **Scoring calibration** - JD requirement extraction from prose keeps overlap low, so real
   validation roles land at 35-50. Thresholds are applied exactly as configured; expect tuning.
2. **Shared browser page** - the batch reuses one Playwright page for every job. The persistent
   Chrome profile is the same as before, but a portal that caches per-tab state could behave
   differently from the old one-window-per-job flow.
3. **Answer labels** - the panel sends the exact validation text. `apply` can report generic
   issues ("missing required field"), so the panel may ask for a field that is really a widget.
4. **Skip identity** - a skipped key is `company|job_id-or-url`. If a board changes its id/url,
   the same role can reappear.
5. **Poll weight** - the Search view now polls `/api/search` every 4 s; the payload includes the
   funnel (120 rows), which is heavier than the old poll.
6. **Blocking waits** - the batch thread waits up to `answer_wait_seconds` for a human; the rest
   of the batch is paused for that job by design.
7. **Dry-run switch** - only `JOB_AGENT_APPLY_DRY_RUN=1` / `--dry-run`; no UI toggle.

## Noticed but NOT fixed (out of this prompt)

- `discovery.record_skip` has no UI caller after E.
- Legacy routes listed above remain (per-job apply/manual/answers/retry/status/regenerate,
  `/api/candidate/jd|tailor|review`, `/api/validate`, `/api/dry-run`).
- Dashboard renders 5 legacy rows with `href="Applied - manual"` (status text used as a URL).
- GM "Integration and Validation engineer" is listed as United States but its JD places the role
  in Herzliya, Israel.
- `apply.py` still launches its own browser for the legacy per-job route; only the batch path
  shares one page.
- `FOCUS_LABELS` and `loadFocusOptions()` are now used only by the no-profile fallback.

## Commits and tags

```
387337f  docs: keep audit and phase 0 reports
d5a8dbe  fix: keep the fresh lease a started run just took
fde1856  cleanup batch 1 ...
28cc2d8  cleanup batch 2 ...
8a89eef  docs: phase 1a changelog and report
726f735  docs: scan-fix step 0 routes, ui baseline and scan diagnosis
d1b4f65  scan-fix part a  (tag scan-fix-part-a)
293ad17  scan-fix part b  (tag scan-fix-part-b)
b8ae13a  scan-fix part c  (tag scan-fix-part-c)
bc752d6  scan-fix part c2 (tag scan-fix-part-c2)
8909b83  scan-fix part d  (tag scan-fix-part-d)
7136ede  scan-fix part e  (tag scan-fix-part-e)
db8cead  scan-fix part f  (tag scan-fix-part-f)
<next>   scan-fix part g  (tag scan-fix-part-g)
```

<!-- replay:start -->
## Part C replay - old vs JD-driven scan (12/12/2026 capture)

Postings replayed: **4954**, from the same capture as `SCAN_DIAGNOSIS.md`. JDs come from listing text when present, else the URL cache, else `fetch_jd.py` (unchanged) under `data/discovery/jd-cache/`.

### New pipeline funnel (first failing gate, in order)

| Stage | Rejected here | Remaining |
|---|---|---|
| 1. not US | 795 | 4159 |
| 2. older than 7 days | 3120 | 1039 |
| 2. no posted date | 543 | 496 |
| 3. visa ineligible | 0 | 496 |
| 4. excluded title word | 136 | 360 |
| 5. no test/validation word | 341 | 19 |
| 6. duplicate | 0 | 19 |
| scored, below threshold | 16 | 3 |
| **candidates** | 0 | **3** |

### Old pipeline rejections (first failing gate; different gate order)

| Gate | Count |
|---|---|
| no-tester-keyword | 2625 |
| non-US | 795 |
| exclude:technician | 333 |
| focus:adas | 222 |
| exclude:intern | 144 |
| exclude:manufacturing | 120 |
| exclude:machine learning | 97 |
| exclude:ML | 73 |
| exclude:sales | 72 |
| exclude:planning | 57 |
| exclude:mechanical | 55 |
| exclude:architect | 40 |
| exclude:battery | 40 |
| exclude:powertrain | 36 |
| manager | 35 |
| exclude:engine | 31 |
| exclude:body | 30 |
| exclude:operator | 25 |
| exclude:marketing | 21 |
| exclude:chassis | 20 |
| exclude:student | 19 |
| exclude:finance | 11 |
| exclude:charging | 11 |
| exclude:recruiter | 9 |
| stale | 7 |
| exclude:transmission | 7 |
| junk | 6 |
| exclude:co-op | 6 |
| exclude:perception engineer | 4 |
| exclude:EV charging | 2 |
| exclude:algorithm engineer | 1 |

JD acquisition: fetched **13**, cached 0, skipped by cap 0, unavailable 6, from listing text 0. Only postings that reached the JD stage were fetched; the cap was not reached.

### Candidates

| Company | Title | Posted | Tier | Score | Align | Overlap | Matched | Gaps | JD |
|---|---|---|---|---|---|---|---|---|---|
| Lucid Motors | Sr. Test Engineer, DU | 2026-12-11 | Adjacent | 41 | 75.0 | 0.0 | validation, verification, integration | mechatronics, traction-motor, eol | fetched |
| General Motors | Principal TLM, Driving Behavior Validation | 2026-12-10 | Adjacent | 45 | 100.0 | 22.2 | autonomous vehicle, autonomous driving, av | machine learning, robotics, software engineering | fetched |
| General Motors | Staff Software Systems Engineer - Autonomous Vehicles Validation Confidence | 2026-12-08 | Adjacent | 43 | 100.0 | 16.7 | adas, autonomous vehicle, av | av, safety-relevant systems, automated triage | fetched |

### Scored but below threshold

| Company | Title | Score | Align | Overlap | JD |
|---|---|---|---|---|---|
| Waymo | Systems Test Engineer | 0 | 0.0 | None | unavailable (provisional) |
| Lucid Motors | Sr. Test Engineer, Inverter | 28 | 50.0 | 0.0 | fetched |
| Lucid Motors | Sr. Testing Engineer, Calibration | 28 | 50.0 | 0.0 | fetched |
| General Motors | Integration and Validation engineer | 38 | 50.0 | 22.2 | fetched |
| General Motors | Staff Hardware Validation Engineer, SDV Aggregator | 37 | 100.0 | 4.0 | fetched |
| General Motors | Staff Engineer, Systems Test / QA | 38 | 100.0 | 7.1 | fetched |
| Stellantis | Test Tech & Analysis | 0 | 0.0 | 0.0 | fetched |
| PACCAR | Electrical Validation Engineer | 14 | 25.0 | 0.0 | fetched |
| PACCAR | ECU Test Engineer | 0 | 0.0 | 0.0 | fetched |
| Bosch | Content Artist (3D), Testing & Technical Deployment Consultant | 0 | 0.0 | None | unavailable (provisional) |
| Bosch | eAxle Transmission Validation Team Leader | 25 | 25.0 | None | unavailable (provisional) |
| Bosch | eAxle Validation Engineer | 25 | 25.0 | None | unavailable (provisional) |
| Bosch | Backend development és QA support gyakornok | 0 | 0.0 | None | unavailable (provisional) |
| ZF Group | Test Engineer | 0 | 0.0 | 8.3 | fetched |
| Scout Motors | Engineer, Range Extender Calibration and Testing | 28 | 50.0 | 0.0 | fetched |
| Gentex | Laboratory Validation Engineer I - Mechanical Test Lab | 25 | 25.0 | None | unavailable (provisional) |

### The ten example rows

| Company | Title | Outcome |
|---|---|---|
| Waymo | Systems Test Engineer | rejected: below threshold |
| General Motors | Integration and Validation engineer | rejected: below threshold |
| General Motors | Staff Software Systems Engineer - Autonomous Vehicles Validation | candidate: Adjacent (43) via fetched |
| General Motors | Principal TLM, Driving Behavior Validation | candidate: Adjacent (45) via fetched |
| General Motors | Staff Engineer, Systems Test / QA | rejected: below threshold |
| Stellantis | Autodrive Functional Integration Engineer | rejected: title-not-test |
| Lucid Motors | Sr. Test Engineer, DU | candidate: Adjacent (41) via fetched |
| PACCAR | ECU Test Engineer | rejected: below threshold |
| Bosch | V&V Test Manager | rejected: exclude:manager |
| Zoox (Amazon) | Data Scientist - Perception Verification and Validation | rejected: stale |

### Acceptance

- PASS
<!-- replay:end -->
