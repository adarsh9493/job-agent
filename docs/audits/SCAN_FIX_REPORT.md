# SCAN_FIX_REPORT.md

Branch `scan-fix` (from `phase1a-cleanup`). Tags: `scan-fix-part-a`, `-b`, `-c`, `-c2`.

## Part C - JD-driven scan (pipeline only; scan logic and UI still unchanged)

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

No scan has been run against the new pipeline beyond these replays, and no UI file changed.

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

JD acquisition: fetched **14**, cached 0, skipped by cap 0, unavailable 5, from listing text 0. Only postings that reached the JD stage were fetched; the cap was not reached.

### Candidates

| Company | Title | Posted | Tier | Score | Align | Overlap | Matched | Gaps | JD |
|---|---|---|---|---|---|---|---|---|---|
| Lucid Motors | Sr. Test Engineer, DU | 2026-12-11 | Adjacent | 41 | 75.0 | 0.0 | validation, verification, integration | mechatronics, traction-motor, eol | fetched |
| General Motors | Principal TLM, Driving Behavior Validation | 2026-12-10 | Adjacent | 45 | 100.0 | 22.2 | autonomous vehicle, autonomous driving, av | machine learning, robotics, software engineering | fetched |
| General Motors | Staff Software Systems Engineer - Autonomous Vehicles Validation Confidence | 2026-12-08 | Adjacent | 43 | 100.0 | 16.7 | adas, autonomous vehicle, av | av, safety-relevant systems, automated triage | fetched |

### Scored but below threshold

| Company | Title | Score | Align | Overlap | JD |
|---|---|---|---|---|---|
| Waymo | Systems Test Engineer | 0 | 0.0 | 0.0 | fetched |
| Lucid Motors | Sr. Test Engineer, Inverter | 28 | 50.0 | 0.0 | fetched |
| Lucid Motors | Sr. Testing Engineer, Calibration | 28 | 50.0 | 0.0 | fetched |
| General Motors | Integration and Validation engineer | 38 | 50.0 | 22.2 | fetched |
| General Motors | Staff Hardware Validation Engineer, SDV Aggregator | 37 | 100.0 | 4.0 | fetched |
| General Motors | Staff Engineer, Systems Test / QA | 38 | 100.0 | 6.9 | fetched |
| Stellantis | Test Tech & Analysis | 0 | 0.0 | 0.0 | fetched |
| PACCAR | Electrical Validation Engineer | 14 | 25.0 | 0.0 | fetched |
| PACCAR | ECU Test Engineer | 0 | 0.0 | 0.0 | fetched |
| Bosch | Content Artist (3D), Testing & Technical Deployment Consultant | 0 | 0.0 | 0.0 | unavailable (provisional) |
| Bosch | eAxle Transmission Validation Team Leader | 14 | 25.0 | 0.0 | unavailable (provisional) |
| Bosch | eAxle Validation Engineer | 14 | 25.0 | 0.0 | unavailable (provisional) |
| Bosch | Backend development és QA support gyakornok | 0 | 0.0 | 0.0 | unavailable (provisional) |
| ZF Group | Test Engineer | 0 | 0.0 | 8.0 | fetched |
| Scout Motors | Engineer, Range Extender Calibration and Testing | 28 | 50.0 | 0.0 | fetched |
| Gentex | Laboratory Validation Engineer I - Mechanical Test Lab | 14 | 25.0 | 0.0 | unavailable (provisional) |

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
