# COVERAGE_REPORT.md

Branch `coverage-fix` (base `scan-fix` @ `ed2e764`). Execution order used: Part 1, Part 3,
Part 2A, Part 2B. Nothing is merged and no real `data/` file was written: every run imported,
scanned and measured on a temp copy. Part 2A was closed as "not pursued" after your message that
those OEM/legacy boards do not interest you; its verified findings are below.

## What changed per part

| Part | Change | Files |
|---|---|---|
| 1 | New `tiers` block (on-target 60, Strong 55/overlap 50, Stretch 40, Adjacent 40, near_miss 30), evaluation order, provisional capped at Adjacent, sort order, near-miss section, skip/tailor decision records, calibration script | `config/search-profile.json`, `scripts/scan/jd_score.py`, `jd_scan.py`, `calibrate.py`, `scripts/ui/server.py`, `web/index.html`, README |
| 3 | Blank/Remote locations kept with `location_unknown`, US-marker listing gate, JD location gate via `config/geo.json`, first-seen date fallback, two new rejection reasons | `config/geo.json`, `jd_score.py`, `jd_scan.py`, `server.py`, `index.html` |
| 2A | **Closed per user decision** (the legacy OEM boards are no longer wanted). Verified board types only; no scraper built. See the table below. | none committed |
| 2B | Startup seed (9 verified), idempotent importer with exclusion check and backup, automotive gate for three categories, hard cap 200 with oldest-first selection, per-company seconds and Category/ATS columns | `config/companies.seed.automotive.json`, `scripts/profile/import_companies.py`, `companies.py`, `fresh_scan.py`, `jd_scan.py`, `jd_score.py`, `server.py`, `index.html`, README |

## Tiers before / after

| Before | After |
|---|---|
| Strong: score >= 70 and overlap >= 60 | Strong: on_target (alignment >= 60), overlap >= 50, score >= 55 |
| Stretch: score >= 55 and alignment >= 60 | Stretch: on_target and score >= 40 (includes overlap null) |
| Adjacent: score >= 40 | Adjacent: not on_target and score >= 40 |
| else rejected | near_miss: score >= 30 (not a candidate, read-only section) |
| provisional: Adjacent if >= 40 | unchanged (capped at Adjacent; below 40 -> near_miss/rejected) |

Sort order: Strong, Stretch, Adjacent, then score descending (also for near misses by score).

## Gates before / after

| Gate | Before | After |
|---|---|---|
| Location | non-US strings rejected before title | US marker passes; blank/Remote kept and flagged; recognizable non-US -> `non-US (listing)`; JD names a non-US place without a US marker -> `non-US (JD)`; both -> multi_location |
| Date | missing date rejected (`no-date`) | missing/unparseable uses first-seen (`date_source=first_seen`), never rejected for the missing date alone |
| Automotive | none | companies in `semiconductor`, `software_tools`, `engineering_services` need >= 2 distinct `automotive_terms` in the JD, else `not automotive` |
| Coverage cap | none | `max_companies_per_scan=200`, first 200 by oldest `last_checked`, `summary.capped` |
| Whole scan | no deadline | `scan_timeout_seconds=1500`; on expiry no new company starts, in-flight gets 30 s grace, the rest are `not_reached` with reason `scan timeout`, `summary.timed_out` / `summary.not_reached` set, UI appends " · timed out after 25 min; N boards not reached" |
| Per company | none | 120 s per board (`COMPANY_TIMEOUT`); expiry marks `unreachable` / `company timeout` and the scan continues |
| Per request | 20 s | unchanged (`REQUEST_TIMEOUT`, urllib timeout in `_request`) |

## Part 3 acceptance

| Case | Result |
|---|---|
| Listing says "United States", JD says Herzliya, Israel | rejected `non-US (JD)` (test) |
| "Paris, Texas" posting | kept (US marker wins) |
| "New Mexico" posting | kept (state marker wins, multi_location when the JD repeats it) |
| Blank location + US JD | kept, `location_unknown=true` |
| Plain "Remote" | kept, `location_unknown=true` |
| Missing date with first-seen | kept, `date_source=first_seen`, row shows "(date: first seen)" |
| Both new reasons | appear in `rejection_counts` (fixture: 1 listing, 1 JD) |

## Coverage before / after (measured on a temp copy)

| Metric | Before (real 50) | After (seed imported, 59) |
|---|---|---|
| Approved companies | 50 | 59 |
| Boards read (`ok`) | 28 | **37** |
| No adapter | 15 | 15 |
| Unreachable | 7 | 7 |
| Postings fetched | 4,954 | 5,352 |
| Passed title | 167 | 186 |
| Within 7 days | 19 | 15 |
| JDs scored | 19 | 14 (9 fetched, 5 unavailable) |
| Candidates | 1 | 2 (both Stretch) |
| Near misses | 3 | 2 |
| Whole scan time | 23 s | **24.8 s** |

Acceptance "boards read higher than 28" passes: 37 > 28. The gain is exactly the 9 seed boards
(7 av_adas + 2 tier1). Failures remain the 15 legacy no-adapter and 7 unreachable boards listed
in `COVERAGE_BEFORE.md`; per your instruction they are not pursued.

Per ATS after: greenhouse 18, lever 4, ashby 3, workday 2, successfactors_rss 3,
smartrecruiters 2, aurora_api 1, rivian_api 1, hawksearch 1, gm_html 1, mcloud 1, none 22.
Per category after: av_adas 7/7 boards ok (324 postings), tier1 2/2 (74 postings), existing
companies keep their sector strings (OEM 11 companies / 3 ok, Tier 1 11 / 3, etc.).

## Company list added and dropped

Added (verified against the public JSON board on 2026-12-12, postings at verification time):

| Company | Category | ATS | Postings |
|---|---|---|---|
| Waabi | av_adas | lever/waabi | 69 |
| Stack AV | av_adas | greenhouse/stackav | 12 |
| Outrider | av_adas | greenhouse/outrider | 16 |
| Bot Auto | av_adas | greenhouse/botauto | 19 |
| Avride | av_adas | greenhouse/avride | 55 |
| Glydways | av_adas | greenhouse/glydways | 10 |
| Wayve | av_adas | ashby/wayve | 143 |
| Aeva | tier1 | lever/aeva | 47 |
| Ouster | tier1 | ashby/ouster | 27 |

Dropped because no public board was found or the board was empty (2B.2 requires a live check):

| Company | Reason |
|---|---|
| Luminar | no public ATS board found (404 on greenhouse/lever guesses) |
| Innoviz | no public ATS board found |
| Arbe | no public ATS board found |
| LeddarTech | no public ATS board found |
| Cognata | no public ATS board found |
| Bollinger Motors | SmartRecruiters returned 0 postings |
| Motiv Power Systems | SmartRecruiters returned 0 postings |
| Phoenix Motor | SmartRecruiters returned 0 postings |
| rFpro | SmartRecruiters returned 0 postings |
| Mechanical Simulation | SmartRecruiters returned 0 postings |
| IPG Automotive | SmartRecruiters returned 0 postings |
| Tesla | no public JSON board (custom search site) |
| Einride | no public ATS board found |
| Foretellix | no public ATS board found |

Defunct/acquired and excluded up front: Cruise, Argo AI, Embark, Locomation, Fisker, Canoo,
Lordstown, Proterra, MonoDrive, Nikola.

## Final UI diff (baseline in `UI_BASELINE_COVERAGE.md` -> now)

| Element | Before | After | Class |
|---|---|---|---|
| Search candidate row | one Skip, tier, score, matched, gaps | unchanged | kept |
| Near-miss section | - | collapsed "Just below threshold (n)", read-only rows, no buttons | new (Part 1) |
| Candidate date | posted date | adds "(date: first seen)" when `date_source=first_seen` | changed (Part 3) |
| Scan details columns | Company, Found, Title, JD pass, Rejections | Company, Category, ATS, Found, Title, JD pass, Secs, Rejections + totals | changed (2B.5; 2A.5 folded in) |
| Scan summary line | D3 template | unchanged unless the deadline hits, then appends the timeout sentence | changed on timeout only |
| Banner | no-adapter + failed-to-fetch lines | unchanged (no-adapter count still sums needs_manual if present) | kept |
| Proceed/Agent apply/Mark manual/Stop/Refresh/Start | unchanged | unchanged | kept |
| Dashboard | unchanged | unchanged | kept |

Live inventory after 2B: 0 console errors; the only diffs versus baseline were data variance
(27 vs 28 boards, 2 vs 3 near misses) and one candidate present during the Jobs snapshot.

## Route mapping

No route was added, removed or renamed in this phase. The mapping is the same 36 routes as
`ROUTES_BEFORE_COVERAGE.md`; only response fields changed (`scan_summary.capped`, `near_misses`,
`failed`, `rejection_counts`, candidate `date_source`/`location_unknown`/`multi_location`, funnel
`category`/`ats`/`duration_s`).

## Verification per part

| Part | Tests | validate_all | py_compile / node | UI diff |
|---|---|---|---|---|
| 1 | 239 OK | `{\"ok\":true}` | 0 / 0 | near-miss section only |
| 3 | 247 OK | `{\"ok\":true}` | 0 / 0 | near-miss count variance only |
| 2B (final) | 254 OK (6 browser skipped) | `{\"ok\":true}` | 0 / 0 | intended columns + data variance |
| 2c (final) | 260 OK (6 browser skipped) | {"ok":true} | 0 / 0 | near-miss section only + data variance |

Tests rewritten for intentional behavior changes: `test_tier_thresholds` became the new
boundary table (Part 1). No test was weakened or skipped; browser tests remain env-gated as before.
Added `tests/test_location.py` (Part 3) and `tests/test_seed_import.py` (seed schema, idempotent
import, exclusions, backup, gate categories, hard cap).

### Part 2A verified types (closed per user decision)

| Company | Verified board | Notes |
|---|---|---|
| Toyota, Honda | Phenom (`cdn.phenompeople.com`, TOYOUS / AHMAHMUS) | JS-only, no public JSON |
| Navistar, Panasonic | iCIMS (`*.icims.com`) | no public JSON adapter |
| Qualcomm | Eightfold (`app.eightfold.ai/careers?domain=qualcomm.com`) | no adapter in scope |
| Valeo | Workday (`valeo.wd3.myworkdayjobs.com/en-EN/valeo_jobs`) | tenant/site unverified (429 on probing) |
| Adient | Workday (`adient.wd3.myworkdayjobs.com/External`) | existing spec already fails |
| Harman, Mobileye, Kia, Mercedes, Magna, Visteon, DENSO | no ATS host found on the careers page | custom/JS sites |
| Hyundai, VW, Nissan, Volvo, Polestar, Cummins, Lear, BorgWarner | timeout / DNS / HTTP 403 / 404 | not read |

## Known data debt

- `data/profile/companies.json` still carries free-text `ats` values such as `"Greenhouse?"` for
  the original 50. The scanner ignores those and falls back to the legacy `BOARDS` tables, so there
  are two sources of truth for those boards until each entry is replaced with a verified `ats`
  object (seed entries already carry one).
- The 22 legacy boards stay unread by your decision; the banner and `COVERAGE_BEFORE.md` keep
  listing them.
- The seed import has not been run against real data (by rule); real data still has 50 companies.
- Workday tenant/site verification for Valeo and Adient remains blocked by Workday rate limits.

### Diagnostics (30-day baseline, temp copy, JD cap 200 for that run only)

docs/audits/SCAN_REVIEW.md records the run: 41 postings reached the title stage, 28 JDs
fetched, 12 unavailable (4 no URL, 3 unreadable page, 3 shorter than 400 chars, 2 HTTP 429),
7 candidates (Stretch), 5 near misses, 27 below threshold, 1 duplicate-job-id and 1

on-US (JD) (the GM Herzliya row). Stale dominated the funnel (2,561), then the title gate
(1,202) and 
on-US (listing) (993).

### Final UI diff (regression gate for Part 2c)

| Element | Baseline | Now | Class |
|---|---|---|---|
| Sidebar (Session, Start/Stop, Refresh) | present | unchanged | kept |
| Search candidates (one Skip, tier, score, matched, gaps) | present | unchanged | kept |
| Near-miss section | - | Just below threshold (n), read-only | new (Part 1) |
| Scan details columns | Company, Found, Title, JD pass, Rejections | + Category, ATS, Secs, totals row | changed (2B) |
| Scan summary line | D3 template | unchanged; timeout suffix only when 	imed_out | changed on timeout only |
| Jobs rows and global actions | unchanged | unchanged | kept |
| Dashboard counts and applied list | unchanged | unchanged | kept |

Inventory against UI_BASELINE_COVERAGE.json: the only element diff is the near-miss section
(plus its Official posting link) and data variance in counts; 0 console errors; 0 server
tracebacks.

## New risks

1. The seed is 9 companies, not ~40: the startup pool with a public JSON board is small; the other
   14 candidates were dropped, so coverage growth is modest by construction.
2. Wayve is UK-headquartered with a US presence; Ouster sells outside automotive. Both are kept by
   your rule, but their boards carry non-automotive roles (Ouster) and non-US roles (Wayve); the
   location and automotive gates filter those.
3. `import_companies.py` was only run on temp copies. Until you run it on real data, the UI keeps
   reporting 50 approved companies.
4. The automotive gate only applies to the three supplier categories; no seed company is in them,
   so the gate is tested but not exercised by the new seed.
5. The hard cap selects by `last_checked`; entries without it sort first, which is fine for a
   one-off seed but will need `last_checked` refresh once scans run for real.
6. Scan timing is measured per company in `duration_s`, but the 25-minute whole-scan limit from the
   safety rules is not enforced in code (the existing scan has no global timeout).

## Problems noticed but NOT fixed

- 22 legacy boards remain unread (15 no adapter, 7 unreachable). You deprioritized them; the
  banner and `COVERAGE_BEFORE.md` still list them.
- General ATS detection (host/path + one page probe) was prototyped and reverted: it produced
  false positives on template strings, HTML entities and analytics hosts. Curated entries are the
  reliable path.
- Workday tenant/site verification is blocked by 429 rate limits when probed; Valeo and Adient
  remain unverified.
- Some `companies.json` entries use free-text `ats` ("Greenhouse?"), which the scanner ignores in
  favour of the legacy board tables.
- Real `data/profile/companies.json` still has 50 companies; the seed import is pending by design.

## Commits and tags

```
540ca46  coverage-fix part 1   (tag coverage-fix-part-1)
84fbef6  coverage-fix part 3   (tag coverage-fix-part-3)
b1c3694  coverage-fix part 2b  (tag coverage-fix-part-2b)
<next>   coverage-fix part 2c  (tag coverage-fix-part-2c)
```
