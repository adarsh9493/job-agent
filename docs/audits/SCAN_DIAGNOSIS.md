# SCAN_DIAGNOSIS.md - why "Scan now" ends with 0 candidates

Read-only diagnosis. Real `data/` was only read; all runs used copies under `%TEMP%`
(`ja-scan-repro-*`, `ja-scan-ui-*`). No browser launched, nothing applied, no project file changed
except this report.

## 1. What Start/Stop actually does (two sentences)

Start/Stop only flips `state.mode` and takes or releases `data/state/run.lock`
(`scripts/ui/server.py:1316`, `scripts/runtime/checkpoint.py:452`, `:298`, `:316`); no code in the
scan path reads the mode. "Scan now" (`POST /api/search/start`) calls `boot()`, and if the mode is
not `running` it calls `set_mode("running")` itself before scanning every approved board
(`scripts/ui/server.py:350-363`), so scanning works from either state and never needs Start - it
opens the run for you and leaves it open until you press Stop.

## 2. The real 3:08 PM scan, reconstructed

Source: `data/state/state.json` -> `last_search`, `data/state/events.jsonl`, `data/state/ui.log`,
`data/discovery/first-seen.json`. Run `2026-12-12T15-07-41-05-00`, finished `15:08:04` (23 s),
focus `adas`, `baseline: false`, `done 50/50`, `errors: []`.

| Stage | Count |
|---|---|
| Approved boards | 50 |
| Boards with an adapter and a real response | 28 |
| Boards with no adapter | 15 |
| Boards that did not respond | 7 (Toyota, Volvo, Polestar, Cummins, Lear, BorgWarner, Adient) |
| Postings fetched | 4,954 |
| Passed the title/visa gate | 7 |
| Within the 7-day window | 0 |
| Candidates | 0 (held: 0) |

Postings per scanned board (from the real funnel): Aptiv 640, Rivian 600, General Motors 587,
Lucid 563, Stellantis 374, Waymo 332, Applied Intuition 259, Zoox 259, Scout 193, Woven 150,
Redwood 102, Bosch 100, Continental 100, Nuro 90, Aurora 80, Harbinger 79, Motional 74, Gatik 63,
Geotab 49, Kodiak 43, Torc 43, ChargePoint 42, May Mobility 32, NVIDIA 20, BMW 20, PACCAR 20,
ZF 20, Gentex 20.

Full gate split (reproduced on a copy, same 4,954 postings - the log only keeps a truncated sample):

| Gate | Postings |
|---|---|
| non-US location | 795 |
| visa-ineligible | 0 |
| No test/validation word in the title | 2,625 |
| Config exclude word (technician 333, intern 144, manufacturing 120, machine learning 97, ML 73, sales 72, planning 57, mechanical 55, architect 40, ...) | 1,264 |
| Not in the `adas` focus vocabulary | 222 |
| Manager/director | 35 |
| Junk (driver, recruiter, ...) | 6 |
| **Title pass** | **7** |
| Stale (> 7 days) | 7 |
| **Candidates** | **0** |

What the logs do **not** contain: the per-title rejection list. `scan_company` keeps only the first
40 rejected postings per board (`scripts/scan/fresh_scan.py:663`), so `last_search.funnel[].rejections`
is a sample, not a count - the UI shows `no-tester-keyword: 570` while the true number is 2,625.
There are also no per-request timings or HTTP statuses, only `status: no_adapter|unreachable|ok`.
That is why the gate table above comes from the reproduction, not from the log.

## 3. Cursor, batches and the banner

- There is **no batching**. `scan_all` selects every approved company unless `resume_from` is set
  (`scripts/scan/fresh_scan.py:696-703`), and `start_search` only sets `resume_from` when the previous
  run was `running`/`interrupted` (`scripts/ui/server.py:366-372`). One click = all 50 boards; the
  next click rescans all 50. Measured: 24-28 s per click.
- `state.search_cursor` / `state.sweep.cursor` ("May Mobility") is a different pointer - the rotating
  company cursor of the OpenCode sweep (`scripts/runtime/sweep.py:8-9`), surfaced as `brief.next`
  (`scripts/runtime/boot.py:78`). The UI scan never reads it.
- The yellow banner is `last.unreachable`, which the server fills with **both** `no_adapter` and
  `unreachable` boards (`scripts/ui/server.py:447-449`, rendered at `web/index.html:416`). It is
  accurate about coverage but misleading about intent: those 22 boards cannot become scanned by
  clicking again - 15 need an adapter, 7 need their adapter/network fixed. The same list reappears
  after every click, forever.

## 4. Safe reproduction

Method: copy `data/` (minus `browser-profile`) to `%TEMP%`, set `JOB_AGENT_DATA_DIR`, start the real
server on port 8819, call `POST /api/search/start` and poll `/api/search`. Nothing touched the real
folder.

| Click | Mode before | Companies selected | Scanned | Postings | Candidates | Mode after | Time |
|---|---|---|---|---|---|---|---|
| 1 | stopped | 50 | 28 | 4,954 | 0 | running | 28.3 s |
| 2 (immediately after) | running | 50 | 29 | ~4,954 | 0 | running | 24.4 s |
| 3 (after explicit `POST /api/stop`) | stopped | 50 | 29 | ~4,954 | 0 | running | 27.7 s |

Conclusions: clicking again does not advance a cursor - it repeats the full scan; Stop does not
block the next scan, it only closes the session until the scan reopens it. The scan-to-scan
difference (28 vs 29 boards) is one Workday board that failed once and answered the next time -
transient, not a batching effect.

## 5. Verdict

**Primary cause - the `adas` focus gate is too literal (title-level).** 222 postings were dropped
because their title lacks ADAS/AD-specific vocabulary, including roles posted in the last 7 days
that name validation work at AV/OEM companies. `title_bucket` requires the focus regex to match
(`scripts/scan/fresh_scan.py:519-545`), and that regex is only
`ADAS | advanced driver assist | driver assist | sensor validation | perception testing | ...`
(`config/search-profile.json`), so "Systems Test Engineer" at Waymo or "Integration and Validation
engineer" at GM cannot pass even though the JD would.

Counterfactual measured on the same 4,954 postings:

| Focus | Title-pass (any age) | Also within 7 days |
|---|---|---|
| adas (used) | 7 | 0 |
| autonomy | 26 | 3 |
| hil | 12 | 0 |
| integration | 28 | 2 |
| automation | 4 | 0 |
| second_tier | 4 | 1 |
| all | 229 | 29 |

**Secondary cause - the 7-day age gate emptied the 7 survivors.** All seven title-passers were
19-187 days old, so the age gate (correctly, per the rule) produced 0. This is not a bug, but it
means the title gate has to be loose enough to leave fresh roles to age-check.

**Not the cause - coverage.** 28/50 boards were read in 23 s and produced 4,954 postings. The 22
"unscanned" boards add volume, not filter passes; fixing them alone changes nothing today.

**Not the cause - fetch failures or parsing.** The 7 unreachable boards returned nothing (0
postings), so they cannot explain rejections. A fresh single-threaded re-fetch returned exactly
4,954 postings, the same per-board counts as the UI run - no parsing loss.

**Not the cause - a stale "Running" label.** The run really was open from 15:06:35 until you pressed
Stop at 15:09:31 (`state.started_at` / `last_stop_at`, `run.lock` released at 15:09:31). The label
was true; it is confusing because the scan does not need it.

### Ten rejected examples (from the same 4,954 postings)

| # | Company | Title | Posted | Gate | Looks relevant? |
|---|---|---|---|---|---|
| 1 | Waymo | Systems Test Engineer | 2026-12-09 | focus:adas | Yes - 3 days old |
| 2 | General Motors | Integration and Validation engineer | 2026-12-07 | focus:adas | Yes |
| 3 | General Motors | Staff Software Systems Engineer - Autonomous Vehicles Validation Confi... | 2026-12-08 | focus:adas | Yes |
| 4 | General Motors | Principal TLM, Driving Behavior Validation | 2026-12-10 | focus:adas | Yes |
| 5 | General Motors | Staff Engineer, Systems Test / QA | 2026-12-07 | focus:adas | Yes |
| 6 | Stellantis | Autodrive Functional Integration Engineer | 2026-12-07 | focus:adas | Yes |
| 7 | Lucid Motors | Sr. Test Engineer, DU | 2026-12-11 | focus:adas | Partly (powertrain test) |
| 8 | PACCAR | ECU Test Engineer | 2026-12-11 | focus:adas | Partly |
| 9 | Bosch | V&V Test Manager - Validation Lead / Test Architect | 2026-12-11 | exclude:architect | Yes (title says V&V) |
| 10 | Zoox (Amazon) | Data Scientist - Perception Verification and Validation | 2026-09-09 | focus:adas | Marginal |

Other genuine near-misses that were aged out: Applied Intuition "Sensor Validation Engineer"
(2026-11-23, 19 days), Lucid "Verification Engineer - ADAS Driving & Safety Features" (2026-10-12),
Harbinger "Software Test Engineer, ADAS" (2026-06-24).

Correct rejections, for balance: 2,625 postings have no test/validation word at all (counsel,
accountants, warehouse), 795 are outside the US, 333 are technicians, 144 interns. Those gates are
doing their job.

## 6. UI gaps and the smallest changes worth making

What the page should say after a scan, and whether the data exists:

| Wanted | Available today | Source |
|---|---|---|
| "28 of 50 boards read (15 no adapter, 7 failed)" | Yes | `coverage` |
| "4,954 postings, 7 passed title, 0 within 7 days, 0 candidates" | Partly | `funnel[].found/title/fresh` |
| "Top reasons: 2,625 no keyword, 1,264 excluded, 795 non-US, 222 focus" | No - counts are truncated to 40/board | needs `rejection_counts` |
| "Next click will rescan all 50; 22 boards cannot be scanned" | Logic exists, wording absent | `coverage.unscanned_ranked` |
| "What Start/Stop means" | Not explained anywhere | - |

Smallest changes (all inside existing code, no redesign):

1. `scripts/scan/fresh_scan.py:663` - count rejections into a `Counter` before truncating the
   sample; pass it through `_funnel_row` (`scripts/runtime/discovery.py:338`) as `rejection_counts`.
   Three lines, makes every number below honest.
2. `web/index.html:408` - replace "Last scan ... 0 candidates" with one summary line:
   `28/50 boards read · 15 no adapter · 7 failed · 4,954 postings · 7 title-pass · 0 within 7 days · 0 candidates`.
3. `web/index.html:416` - split the banner: `15 boards have no adapter (cannot be scanned)` and
   `7 boards failed to fetch - Retry`, with a Retry button that posts the failed keys. `start_search`
   already accepts `resume_from`; it needs a 5-line change to take an explicit key list
   (`scripts/ui/server.py:366`).
4. Sidebar: label the control `Session (Start/Stop)` with the subtitle "Scan now starts it
   automatically; Stop ends it." Optionally auto-stop at scan end.
5. Scan details: add a totals row and drop the stage columns that always read 0 (`Fresh`,
   `Eligible`, `Not dup`) or rename them; today they look like failures.

Is a full overhaul justified? No. The page already carries every fact it needs and has a details
drawer; the confusion is three words ("Unscanned", "Running", "0 candidates") plus a 40-item
truncation. Fixing those five points is a day of work and removes the ambiguity. A redesign would
add nothing that the summary line and the Retry button do not.

## Appendix - other findings seen while diagnosing

1. **False `stale_lock_reaped` log spam (Phase 1A regression).** After Stop, `reap_stale_lock` returns
   `reaped: True` even when it changed nothing, because the `free`/`no lock` branches report
   `reaped = (mode == "stopped")` (`scripts/runtime/checkpoint.py`, `reap_stale_lock`). `ui.log` has
   one line every 5-7 s from 15:09:33 onward. It does not affect scanning; it should return
   `reaped: False` unless it reset a running mode.
2. **Transient board failures.** One Workday board failed in click 1 and succeeded in clicks 2-3,
   flipping coverage 28 -> 29. Retry-only would recover those without a full scan.
3. **Funnel columns mislead.** `fresh`/`eligible`/`not_duplicate` are filled by the discovery step
   after the scan, so they read 0 for every board in `last_search.funnel` even when postings
   reached the title stage. Only `found` and `title` are meaningful there today.
4. **Real `data/` was not modified by this diagnosis.** The repeated `ui.log` writes during the
   window came from your own running UI server (the reaper above), not from the repro copies.
