# JD_QUALITY_REPORT.md

Branch `jd-quality` (base `coverage-fix` @ `bb84b2e`). Every run below used a temp copy of
`data/`; nothing was applied, submitted or written to the real profile. Execution order:
Part 1, Part 2, Part 4, Part 3, Part 5.

## Part 1: JD text quality and availability

| Change | Where |
|---|---|
| `scan.jd_boilerplate_markers`, `scan.jd_section_markers` added (values exactly as specified) | `config/search-profile.json` |
| `jd_quality(text) -> (ok, reasons)` with the two SUSPECT rules plus the length rule | `scripts/scan/jd_quality.py`, re-exported as `jd_score.jd_quality` |
| Extraction order api -> json-ld -> page-json -> page-main, quality checked after each | `scripts/scan/fetch_jd.py` |
| `jd_method` stored on every candidate and in the scan details (new column) | `jd_score.py`, `jd_scan.py`, `discovery.py`, `server.py`, `web/index.html` |
| Listing descriptions passed through for ashby/lever; SmartRecruiters URL built from the id | `scripts/scan/fresh_scan.py` |
| 429/503 waits for Retry-After (cap 30 s, absent 10 s), two retries, one request per host at a time | `scripts/scan/fetch_jd.py` |
| `jd_status=fetched` only for text that passes `jd_quality`; suspect text is unavailable with `extraction suspect: ...` | `jd_score.py` |

### Part 1.6 diagnosis (same posting the old capture used, per company)

| Company | Posting | Old result | New result |
|---|---|---|---|
| Rivian | Early Career - Finance Associate, EDV Program | ok, 674 chars: Early Career - Finance Associate, EDV Program in Irvine, California / Rivian Skip to Main Content Toggle navigation Home Work Life Emerging Talent Search Jobs en-US English Fran?ais (Canada) / home Re | ok, method json-ld, 11568 chars: About Rivian Rivian is on a mission to keep the world adventurous forever. This goes for the emissions-free Electric Adventure Vehicles we build, and the curious, courageous souls we seek to attract. |
| PACCAR | Manufacturing Engineering Data Analytics Intern Summer 2027 | ok, 9300 chars: Manufacturing Engineering Data Analytics Intern Summer 2027 Job Details / PACCAR We use cookies to offer you the best possible website experience. Your cookie preferences will be stored in your browse | failed: extraction suspect: page-main: shorter than min_jd_chars (80 < 400); no sections, 1 long sentences |
| Stellantis | CMM Programmer/Operator | ok, 9099 chars: CMM Programmer/Operator, Stellantis Job #2023405, Kokomo, IN CMM Programmer/Operator, Stellantis Job #2023405, Kokomo, IN Open MenuHide Menu English Italiano Fran?ais Portugu?s ???? ??? (Japanese) ??? | ok, method json-ld, 2808 chars: CMM Programmers/Operators are highly skilled employees responsible for operating/programming a Coordinate Measuring Machine (CMM) and various other measurement equipment in an automotive manufacturing |
| Lucid Motors | Accounting Intern | failed: HTTP Error 404: Not Found | ok, method json-ld, 5830 chars: About Lucid At Lucid, we are creating exceptional mobility experiences through innovation to drive the world forward. Built on Lucid?s proprietary technology and software-defined vehicle architecture, |
| Scout Motors | ADAS Calibration and Validation Engineer | ok, 7871 chars: Here at Scout Motors, we're carrying forward the heritage of one of the most iconic American vehicles in history. A vehicle dating back to 1960. One that forged the path for future generations of rugg | ok, method api, 7871 chars: Here at Scout Motors, we're carrying forward the heritage of one of the most iconic American vehicles in history. A vehicle dating back to 1960. One that forged the path for future generations of rugg |
| General Motors | 2027 Summer Intern - Warehouse Operations Intern | ok, 12464 chars: 2027 Summer Intern - Warehouse Operations Intern, Burton, Michigan plus 2 locations / General Motors Careers Skip to main content We care about your privacy Thank you, your preferences have been updat | ok, method json-ld, 5780 chars: The Role This 12-week Operations internship will be based in a GM Automotive Parts warehouse and drives the operational efforts of GM?s Customer Care and Aftersales organization. The position supervis |
| Waymo | 2027 Summer Intern, BS, Infrastructure Software Engineer, Si | ok, 10451 chars: 2027 Summer Intern, BS, Infrastructure Software Engineer, Simulation - Mountain View, California, United States Why Waymo Working at Waymo Working at Waymo Culture Benefits Belonging Community Engagem | ok, method json-ld, 3428 chars: Waymo is an autonomous driving technology company with the mission to be the world's most trusted driver. Since its start as the Google Self-Driving Car Project in 2009, Waymo has focused on building |
| Applied Intuition | System Designer | ok, 35 chars: System Designer @ Applied Intuition | ok, method json-ld, 6006 chars: Applied Intuition, Inc. is powering the future of physical AI. Founded in 2017 and now valued at $15 billion, the Silicon Valley company is creating the digital infrastructure needed to bring intellig |
| Ouster | People Operations Associate | ok, 36 chars: People Operations Associate @ Ouster | ok, method json-ld, 10359 chars: Build the Senses of Physical AI At Ouster (NASDAQ: OUST), we are powering the era of Physical AI. While generative AI lives on screens, the future belongs to intelligent machines that sense, think, ac |
| Bosch |  | failed: unknown url type: '' | no posting in the old capture; the adapter now builds https://jobs.smartrecruiters.com/BoschGroup/<id> (test) |
| Adient |  | failed: no postings | board still rate limited at capture time; no posting captured |
| Gentex | Technical Business Administrator | failed: HTTP Error 429: Too Many Requests | failed: HTTP Error 404: Not Found |

Reading the table: Rivian, Stellantis, Lucid, GM, Waymo, Ouster and Applied Intuition now
extract through the page's JSON-LD instead of page chrome; Lucid's old 404 was the wrong
greenhouse token and the page itself works; Bosch had no URL at all (the SmartRecruiters list
omits `jobUrl`, so the public `/{token}/{id}` URL is built now); Adient was rate limited on the
board fetch and has no first posting to compare; Gentex's Workday page returns 404 for that
posting both times.

PACCAR is the one loss: its SuccessFactors page wraps the whole body in
`<div class="outershell cookiemanageroutershell">`, which the specified chrome rule
("any element whose id or class contains cookie") removes with its children, so page-main
sees only the title and the text is reported as `extraction suspect` instead of being
scraped with the cookie banner still in it. The rule was applied literally; the consequence
is in "problems noticed but not fixed".

### Part 1 verification

| Check | Result |
|---|---|
| `tests/test_jd_quality.py` | 16 tests: quality rules, all four extraction methods, 429/503
  Retry-After (value, 30 s cap, absent 10 s), Bosch URL, ashby description, listing
  short-circuit, no `fetched` for suspect text |
| Full suite | 276 tests OK (6 browser tests skipped) |
| `validate_all.py` | `{"ok": true}` |
| py_compile / node --check | 0 / 0 |
| UI inventory + headers | 0 console errors; Scan details header list now
  `Company, Category, ATS, Found, Title, JD pass, JD method, Secs, Rejections`; the only
  element diff versus `UI_BASELINE_JDQ.json` was data variance (28 vs 29 boards scanned, and
  a snapshot taken before the page's first render) |

## Part 2: requirement terms that are really skills

| Change | Where |
|---|---|
| `scan.requirement_stoplist` added (33 entries, exactly as specified) | `config/search-profile.json` |
| `term_allowed()` applies the stoplist, `$`/`#`/digit-only tokens, trailing `:`, company name, geo places/state abbreviations, and the 3-character rule (unless the term is in `have` or the vocabulary) | `scripts/scan/jd_score.py` |
| `requirement_terms()` filters through `term_allowed`; `score_text()` filters `matched` the same way and passes the company through | `jd_score.py` |
| overlap is computed only when at least three requirement terms survive (otherwise `overlap=null` and `limited_evidence=true`, score = alignment) | `jd_score.py` |
| requirement collection stops at a bulleted section line (`- Location: ...`, `- Travel: ...`) | `jd_score.py` |

Before/after on the Part 2 fixture JD (degree lines, salary, `Location: Auburn Hills, MI`, cookie
text, `toggle navigation`, the company name, and four skill bullets):

| Field | Before | After |
|---|---|---|
| requirement terms | bachelor, computer science, electrical engineering, master, experience, can-fd, hil, ros, salary range, location: auburn hills, acme, mechatronics | can-fd, hil, python, ros |
| gaps | degree words and location strings could appear | only the surviving terms |
| overlap with 2 terms | computed from those 2 | `null` + `limited_evidence` |

Part 2 verification: `tests/test_requirement_terms.py` (5 tests: stoplist/location/company/cookie
excluded, CAN-FD/HIL/Python/ROS kept, matched+gaps filtered end to end, <3 terms -> null overlap,
provider path passes the company). Full suite 281 OK (6 browser skipped). Two existing tests were
rewritten for the intentional 2.3 change and are named in the commit message: the near-miss
fixture now carries three uncovered requirement terms inside a body that still matches the
vocabulary, and the automotive-gate test asserts the gate verdict instead of the tier.

## Part 4: title gate and level

| Change | Where |
|---|---|
| `scan.title_terms`, `scan.on_target_title_terms`, `scan.above_band_title_terms`, `scan.title_negative_terms` added (whole-word, case-insensitive) | `config/search-profile.json` |
| Gate order: existing excluded roles -> `above band` -> `excluded domain (title)` -> positive gate (`title_terms`, or "integration" plus an on-target term) -> `title-not-test` | `scripts/scan/jd_score.py` |
| `penalty_seniority` untouched; excluded titles are rejected before scoring, so it cannot fire for them | `jd_score.py` |

Before/after for the table cases:

| Title | Before | After |
|---|---|---|
| Senior Test Engineer | pass | pass |
| Staff Software Systems Engineer - AV Validation | pass | rejected `above band` |
| System Test Lead | pass | rejected `above band` |
| Validation Team Leader | pass | rejected `above band` |
| Validation Project Chief | pass | rejected `above band` |
| eAxle Validation Engineer | pass | rejected `excluded domain (title)` |
| NVH Automotive Test Mechanic | pass (test word) | rejected `excluded domain (title)` |
| Autodrive Functional Integration Engineer | rejected (no test word) | pass (integration + on-target) |
| Integration Engineer, Chassis | rejected | rejected `title-not-test` |
| Software Engineer in Test | pass | pass |
| Systems Test Engineer | pass | pass |

Whole-word checks: "Misleading Validation Engineer" passes (inside a word), "ADAS Test Lead"
rejects, "Senior" is not above band, and `Leader` only matches because it is listed separately.

Part 4 verification: `tests/test_title_gate.py` (6 tests including the 11-row table, whole-word
cases, config sourcing, the two new reasons through `evaluate`, and the seniority penalty still
applying to a scored principal title). Full suite 287 OK (6 browser skipped); validate_all ok;
py_compile/node 0; UI diff only the scanned-board count.

## Part 3: no silent drops for unavailable JDs

| Change | Where |
|---|---|
| A posting that passes location/age/visa/excludes/Part 4 titles with `jd_status=unavailable` becomes a candidate, `tier=Adjacent`, `provisional=true`, regardless of score | `scripts/scan/jd_score.py` |
| The three supplier categories are rejected with `JD unavailable (non-core category)` instead (the automotive gate cannot be checked) | `jd_score.py` |
| `jd_reason` carries a short label (`rate limited`, `no readable text`, `no URL`, `timeout`, `retry limit reached`, `outside retry window`, `skipped by cap`, `not found`) | `jd_score.py`, `server.py` |
| Candidate row shows `JD unavailable - provisional` plus the reason in the existing grey meta line; still exactly one Skip button | `web/index.html` |
| Provisional rows sort after every scored Adjacent row | `scripts/ui/server.py` |
| Retry: a posting is fetched again on a later scan while it has fewer than 3 attempts and is not older than 14 days; attempts persist in `data/discovery/jd-attempts.json` and `jd_attempts` travels on the candidate | `jd_score.py` |

Retry semantics in detail: the attempt counter is per posting key (falling back to the URL), written
before the request, capped at 3, and skipped once the posting is more than 14 days old. Skipped
postings never reach the provider. When a retry succeeds and the text passes `jd_quality`, the
normal scoring/tier path runs (no provisional flag). A posting that has never been attempted is
always fetched on first sight, whatever its age.

Part 3 verification: `tests/test_provisional.py` (9 tests: clean-title unavailable -> provisional
Adjacent, low score still Adjacent, above-band and negative titles still rejected, all three
non-core categories rejected with the exact reason, short-reason mapping, retry upgrades when the
JD arrives, attempts stop at 3, no retry past 14 days). Full suite 296 OK (6 browser skipped);
validate_all ok; py_compile/node 0; UI inventory 0 console errors, 4 candidates instead of 3 in
the temp run (an unavailable-JD posting now surfaces as provisional), no other element diff.

## Part 5: re-measure

One 30-day baseline on a temp copy with the 9 seed companies imported and `scan.jd_fetch_cap=200`
in memory only (`docs/audits/SCAN_REVIEW_2.md`). 110.0 s over
59 approved companies.

| Metric | SCAN_REVIEW.md (before this phase) | SCAN_REVIEW_2.md (after) |
|---|---|---|
| Postings reaching the JD stage | 41 | 31 |
| JDs fetched | 28 | 20 |
| JDs from the listing text | 0 | 2 |
| JDs cached | 0 | 0 |
| Unavailable JDs | 12 | 7 |
| Candidates | 7 | 20 (7 provisional Adjacent) |
| `title-not-test` rejections | 1,202 | 893 |
| `above band` / `excluded domain (title)` | not present | 239 / 82 |
| JD method mix | not recorded | api 8 (6 fetched + 2 listing), json-ld 13, page-json 0, page-main 0; 10 rows had no JD |

The two runs do not line up posting for posting: the Part 4 gate removes above-band and domain
titles before the JD stage and admits more plain "test" titles, so 31 rows is a different set, not
a shrunken copy of the old 41. `SCAN_REVIEW_2.md` carries the per-row old/new comparison for the
rows that exist in both.

### Hard acceptance (5.2)

| Check | Result |
|---|---|
| (i) no `fetched` text fails `jd_quality` | **PASS** - 0 failures across 20 fetched, 2 listing, 0 cached |
| (ii) no gap/matched term is stoplisted, cookie, navigation, location or company | **FAIL** - 1 case: Torc Robotics "Senior, Quality/Test Engineer" matched `robotics`, a token of the company name |
| (iii) unavailable JD -> provisional candidate or explicit rejection | **PASS** - 0 silent drops |
| (iv) no candidate is above band | **PASS** - 20 candidates, all re-checked by `title_gate` |

The (ii) failure is reported as measured, not hidden: Part 2.2 excludes a term equal to or
containing the full company name, so a term that equals one word of the company name survives
(`robotics` in "Torc Robotics"). No threshold or special case was added to make the check pass.

### Final UI diff

| Element | Baseline (`UI_BASELINE_JDQ`) | Now | Class | Evidence |
|---|---|---|---|---|
| Sidebar: Start/Stop, Refresh | present | unchanged | kept | inventory, flows after_start/after_stop |
| Search: Scan now, scan summary line | present | unchanged (timeout suffix only when `timed_out`) | kept | inventory, header check |
| Search: candidate row, one Skip | present | unchanged | kept | inventory |
| Search: provisional label | `provisional` badge | `JD unavailable - provisional` + grey reason | changed (Part 3.2) | code + inventory (4 vs 3 candidates after Part 3) |
| Search: candidate ordering | tier then score | tier, then scored before provisional, then score | changed (Part 3.2) | `server.py` |
| Search: near-miss section | read-only, zero buttons | unchanged | kept | inventory (details element only) |
| Search: Scan details columns | Company, Category, ATS, Found, Title, JD pass, Secs, Rejections | + JD method, + totals | changed (Part 1.4) | header check: `Company, Category, ATS, Found, Title, JD pass, JD method, Secs, Rejections` |
| Jobs: rows, official links, Resume/Cover letter/Job.md | present | unchanged | kept | inventory file links, 200s |
| Jobs: Agent apply / Mark applied manually | present, call their routes | unchanged | kept | inventory calls, no submission executed |
| Dashboard counts | reconcile with `/api/metrics` | unchanged | kept | metrics equal between runs |
| Console / server errors | 0 / 0 | 0 / 0 | kept | every inventory run |

Regression gate for Part 5: full suite 296 OK (6 browser skipped), `validate_all` `{"ok": true}`,
py_compile 0, node --check 0, UI inventory diff only data variance (scanned-board count, one extra
provisional candidate), 0 console errors.

## New risks

1. Provisional candidates are Adjacent by rule regardless of score, so a title that only passes
   the loose gate (for example Waymo "Penetration Tester", score 0, JD unavailable) can enter the
   tailoring queue. Part 3.1 requires this; the JD retry is what eventually removes or upgrades it.
2. A page whose wrapper element has `cookie` in its class (PACCAR's
   `outershell cookiemanageroutershell`) loses its whole body to the page-main rule and stays
   unavailable as `no readable text`; there is no site-specific exception.
3. The broader `title_terms` list admits many plain "test"/"QA" titles; the JD and the automotive
   gate carry more of the filtering load than before.
4. Requirement terms still come from the resume extractor, which only recognises acronyms,
   digit-bearing names and short phrases: `Python` is found as a standalone bullet, not inside
   prose such as "HIL and Python".
5. `data/discovery/jd-attempts.json` is new runtime state; deleting it resets retry counts (the
   candidates themselves are unaffected).
6. `jd_method` on historical funnel rows is empty (`-`) until the next scan rewrites them.

## Problems noticed but NOT fixed

- `fetch_jd.TIMEOUT` is 25 s while the stated rule and `fresh_scan.REQUEST_TIMEOUT` are 20 s; the
  constant was left as it was (no drive-by change).
- Titles from some ATS feeds keep HTML entities (`&amp;`) because the listing is not unescaped.
- Phrase extraction still yields fragments such as `zero`, `loads`, `& instrumentation` in gaps;
  they are not stoplisted and were not hand-cleaned.
- The earlier data debt stands: free-text `ats` values in `companies.json` and the legacy board
  tables as a second source of truth.
- 22 legacy OEM boards remain unread by the earlier decision; this phase did not touch them.

## Commits and tags

```
203d51d  jd-quality part 1: JD text quality, extraction order and availability fixes  (jd-quality-part-1)
a4a8fe2  jd-quality part 2: requirement terms that are really skills                  (jd-quality-part-2)
6cf401b  jd-quality part 4: title gate and level band                                 (jd-quality-part-4)
8cf863e  jd-quality part 3: provisional candidates for unavailable JDs                (jd-quality-part-3)
<next>   jd-quality part 5: re-measure and close-out report                           (jd-quality-part-5)
```

Nothing is merged; `jd-quality` sits on top of `coverage-fix` @ `bb84b2e`.
