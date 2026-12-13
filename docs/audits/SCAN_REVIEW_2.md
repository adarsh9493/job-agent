# SCAN_REVIEW_2.md

Read-only re-measure after Parts 1-4. One 30-day baseline scan on a temp copy of `data/`
with the 9 seed companies imported and `scan.jd_fetch_cap` overridden to 200 in memory
only. Repo config unchanged; nothing applied or submitted; real `data/` untouched.

Run: 110.0 s over 59 approved companies. JD provider: {'listing': 2, 'cached': 0, 'fetched': 20, 'skipped_cap': 0, 'unavailable': 7}. 31 postings reached the JD stage.

## a) JD-stage table

| Company | Title | Posted | date_source | Age | JD | Method | Old tier | New tier / reason | Score | Align | Old overlap | New overlap | Matched | New gaps |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| General Motors | Senior Software Engineering - Autonomy Build &amp; I | 2026-12-09 | posted | 3 | fetched | json-ld | - | Stretch | 72 | 100.0 | - | 37.5 | adas, autonomous driving, av | building, driver-assistance, motio |
| General Motors | Senior Software, AV Platform Core Test | 2026-11-13 | posted | 29 | fetched | json-ld | Stretch | Stretch | 72 | 100.0 | 33.3 | 36.8 | adas, av, hil | capl, ex: wireshark, inca |
| General Motors | Component HIL Simulation and Integration Engineer | 2026-12-03 | posted | 9 | fetched | json-ld | - | Stretch | 64 | 100.0 | - | 20.0 | hil, sil, validation | mechanical, electrical, spi |
| General Motors | Senior System &amp; Subsystem HIL Simulation Integra | 2026-12-04 | posted | 8 | fetched | json-ld | - | Stretch | 63 | 100.0 | - | 16.7 | hil, test automation, verification | zero, loads, & instrumentation |
| General Motors | Senior System &amp; Subsystem HIL Simulation Integra | 2026-12-02 | posted | 10 | fetched | json-ld | - | Stretch | 63 | 100.0 | - | 16.7 | hil, test automation, verification | zero, loads, & instrumentation |
| General Motors | Software Engineering in Test | 2026-11-27 | posted | 15 | fetched | json-ld | Stretch | Stretch | 62 | 100.0 | 14.3 | 15.5 | adas, autonomous vehicle, av | regression, performance, bench tes |
| Stellantis | Autodrive Functional Integration Engineer | 2026-12-07 | posted | 5 | fetched | json-ld | - | Stretch | 62 | 100.0 | - | 15.0 | adas, hil, validation | cda, canape, can networks |
| Ouster | Senior Reliability and Verification Engineer | 2026-12-01 | posted | 11 | listing | api | rejected: below threshold | Stretch | 61 | 100.0 | None | 12.5 | autonomous vehicle, validation, ve | building test infrastructure, acce |
| Torc Robotics | Senior System Test Engineer - Simulation | 2026-11-18 | posted | 24 | fetched | api | Stretch | Stretch | 55 | 100.0 | 0.0 | 0.0 | autonomous vehicle, autonomous dri | asm, fault isolation, bonus points |
| Avride | Senior QA Engineer ? AV Behavior Simulation Testing | 2026-12-03 | posted | 9 | fetched | api | - | Stretch | 55 | 100.0 | - | 0.0 | autonomous vehicle, autonomous dri | sql, llm, radar |
| Torc Robotics | Senior, Quality/Test Engineer | 2026-11-18 | posted | 24 | fetched | api | Stretch | Stretch | 51 | 83.3 | 8.7 | 11.8 | autonomous vehicle, verification, | robotics, skills, develop |
| General Motors | System &amp; Subsystem HIL Simulation Integration En | 2026-12-02 | posted | 10 | fetched | json-ld | - | Stretch | 50 | 75.0 | - | 20.0 | adas, test automation, integration | preferably electrical, computer, i |
| Rivian | Sr. Power Electronics Software Validation Engineer | 2026-11-16 | posted | 26 | fetched | json-ld | rejected: below threshold | Stretch | 45 | 75.0 | 0.0 | 8.3 | hil, validation, integration | opal-rt dspace, py-test, jtag/dap |
| Waymo | Senior Machine Learning Engineer, Driver Refinement | 2026-11-17 | posted | 25 | unavailable | - | rejected: below threshold | Adjacent (provisional) | 25 | 25.0 | None | - | validation |  |
| PACCAR | Electrical Validation Engineer | 2026-12-12 | posted | 0 | unavailable | - | rejected: below threshold | Adjacent (provisional) | 25 | 25.0 | 0.0 | - | validation |  |
| Adient | Validation Engineer | 2026-11-17 | posted | 25 | unavailable | - | rejected: below threshold | Adjacent (provisional) | 25 | 25.0 | None | - | validation |  |
| Waymo | Penetration Tester | 2026-12-11 | posted | 1 | unavailable | - | - | Adjacent (provisional) | 0 | 0.0 | - | - |  |  |
| Waymo | Senior Software Engineer, Agentic Test Systems | 2026-11-13 | posted | 29 | unavailable | - | rejected: below threshold | Adjacent (provisional) | 0 | 0.0 | None | - |  |  |
| Waymo | Systems Test Engineer | 2026-12-09 | posted | 3 | unavailable | - | rejected: below threshold | Adjacent (provisional) | 0 | 0.0 | None | - |  |  |
| PACCAR | ECU Test Engineer | 2026-12-11 | posted | 1 | unavailable | - | rejected: below threshold | Adjacent (provisional) | 0 | 0.0 | 0.0 | - |  |  |
| Scout Motors | Engineer, Range Extender Calibration and Testing | 2026-12-09 | posted | 3 | fetched | api | rejected: below threshold | rejected: below threshold | 28 | 50.0 | 0.0 | 0.0 | validation, integration | what you?ll do, suv, rex |
| Rivian | Test Engineer II, Power Electronics | 2026-11-16 | posted | 26 | fetched | json-ld | rejected: below threshold | rejected: below threshold | 22 | 33.3 | 0.0 | 7.4 | validation, labview | pxi, cdaq, communication |
| Lucid Motors | Vehicle Test Engineer II, Vehicle Efficiency Enginee | 2026-11-12 | posted | 30 | fetched | json-ld | rejected: below threshold | rejected: below threshold | 19 | 25.0 | 10.0 | 11.1 | validation | coast-down, hvac, hbm |
| Applied Intuition | Sensor Validation Engineer | 2026-11-23 | posted | 19 | listing | api | rejected: below threshold | rejected: below threshold | 18 | 25.0 | None | 9.5 | autonomous vehicle | for, materials, write white papers |
| Rivian | Vehicle Software Quality Test Engineer | 2026-11-17 | posted | 25 | fetched | json-ld | rejected: below threshold | rejected: below threshold | 0 | 0.0 | 0.0 | 0.0 |  | aerospace, skills, workflow manage |
| Stellantis | Test Tech & Analysis | 2026-12-08 | posted | 4 | fetched | json-ld | rejected: below threshold | rejected: below threshold | 0 | 0.0 | 0.0 | 0.0 |  | high school diploma, ged, ase cert |
| Bosch | Backend development ?s QA support gyakornok | 2026-12-11 | posted | 1 | fetched | api | - | rejected: below threshold | 0 | 0.0 | - | 0.0 |  | tov?bbi inform?ci?k, grow, n?lunk |
| Continental | Internal - Quality Assurance Engineer | 2026-12-10 | posted | 2 | fetched | api | - | rejected: below threshold | 0 | 0.0 | - | - |  |  |
| Torc Robotics | Autonomy Software Integration Engineer II | 2026-11-19 | posted | 23 | - | - | - | rejected: duplicate-job-id | - | - | - | - |  |  |
| General Motors | Integration and Validation engineer | 2026-12-07 | posted | 5 | - | - | rejected: non-US (JD) | rejected: non-US (JD) | - | - | None | - |  |  |
| Scout Motors | Engineer, Whole Vehicle Test & Validation | 2026-11-20 | posted | 22 | - | - | rejected: duplicate-job-id | rejected: duplicate-job-id | - | - | None | - |  |  |

20 of the 31 rows also appeared in `SCAN_REVIEW.md`; the others are postings the old title gate rejected (`above band` / `excluded domain (title)`) or that the new gate admitted. Old rows that the new gate now rejects are not listed here; they are in the rejection counts below.

## b) JD availability, before vs after

| Reason | Before (SCAN_REVIEW.md) | After (this run) | Companies after |
|---|---|---|---|
| no URL | 4 | 0 | - |
| no readable text | 6 | 6 | PACCAR, Waymo |
| rate limited | 2 | 0 | - |
| not found | 0 | 1 | Adient |
| timeout | 0 | 0 | - |
| retry limit reached | 0 | 0 | - |
| outside retry window | 0 | 0 | - |
| skipped by cap | 0 | 0 | - |

Provider totals: fetched 20, listing 2, cached 0, unavailable 7, skipped by cap 0.

## c) Rejection counts by gate (whole run)

| Gate / reason | Count |
|---|---|
| stale | 2561 |
| non-US (listing) | 993 |
| title-not-test | 893 |
| above band | 239 |
| exclude:manager | 207 |
| exclude:intern | 110 |
| exclude:technician | 108 |
| excluded domain (title) | 82 |
| exclude:manufacturing | 69 |
| exclude:sales | 31 |
| candidate | 20 |
| exclude:director | 16 |
| exclude:architect | 13 |
| exclude:battery | 12 |
| below threshold | 8 |
| exclude:powertrain | 5 |
| exclude:ev charging | 2 |
| duplicate-job-id | 2 |
| non-US (JD) | 1 |

Total postings processed: 5372. New reasons in this phase: `above band`, `excluded domain (title)`, `JD unavailable (non-core category)` (zero this run: no supplier-category posting reached the JD stage), and the provisional candidates are counted under `candidate`.

## d) Title-gate misses (av_adas / tier1 titles with an on-target term, rejected title-not-test)

| Company | Category | Title | Age | On-target term |
|---|---|---|---|---|
| Waabi | av_adas | Platform Systems Engineer; Sensing and Perception, Maps and | 260 | perception, localization |
| Waabi | av_adas | Research Engineer, Sensor Signal Processing | 231 | sensor |
| Waabi | av_adas | Research Scientist, Simulation Agents | 262 | simulation |
| Stack AV | av_adas | Senior Software Engineer, Perception Architecture | 150 | perception |
| Bot Auto | av_adas | Software Engineer, Simulation & Reinforcement Learning | 32 | simulation |
| Avride | av_adas | Autonomous Vehicle Rideshare Driver PM Shifts Only - Contrac | 285 | autonomous |
| Avride | av_adas | Data Quality Analyst- Autonomous Vehicles | 6 | autonomous |
| Avride | av_adas | Data Scientist ? AV Metrics & Evaluation Analytics | 479 | av |
| Avride | av_adas | Software Engineer ? Simulation Backend | 479 | simulation |
| Glydways | av_adas | Localization Systems Engineer | 89 | localization |
| Wayve | av_adas | Senior Machine Learning Engineer, ADAS | 57 | adas |
| Wayve | av_adas | Senior Machine Learning Engineer, AV Core | 71 | av |
| Wayve | av_adas | ADAS Feature Engineer, App SW | 67 | adas |
| Wayve | av_adas | ADAS Feature Engineer, Application Software | 65 | adas |
| Wayve | av_adas | Product Feature Owner ADAS | 68 | adas |
| Wayve | av_adas | Senior Sensor Technology Engineer | 37 | sensor |
| Wayve | av_adas | Senior Software Engineer - Sensor Systems, Robot Software | 23 | sensor |
| Wayve | av_adas | Software Engineer, Simulation | 15 | simulation |
| Wayve | av_adas | Senior Robotics Engineer - Offline Sensor Calibration | 25 | sensor |
| Aeva | tier1 | Senior Perception Engineer | 376 | perception |
| Aeva | tier1 | Senior Perception Engineer - Bangalore, India | 61 | perception |

## e) The named postings

| Company | Title | Outcome | Details |
|---|---|---|---|
| Waymo | Systems Test Engineer | Adjacent (provisional) | JD unavailable/-, age 3, score 0, provisional |
| Rivian | Vehicle Software Quality Test Engineer | rejected: below threshold | JD fetched/json-ld, age 25, score 0 |
| Rivian | Sr. Power Electronics Software Validation Engine | Stretch | JD fetched/json-ld, age 26, score 45 |
| Applied Intuition | Sensor Validation Engineer (Sunnyvale, CA) | rejected: stale | JD -/-, age 100, score - |
| Applied Intuition | Sensor Validation Engineer | rejected: below threshold | JD listing/api, age 19, score 18 |
| General Motors | Integration and Validation engineer | rejected: non-US (JD) | JD -/-, age 5, score - |
| Stellantis | Autodrive Functional Integration Engineer | Stretch | JD fetched/json-ld, age 5, score 62 |
| PACCAR | ECU Test Engineer | Adjacent (provisional) | JD unavailable/-, age 1, score 0, provisional |

General Motors "Integration and Validation engineer" stays rejected `non-US (JD)` as required. The two postings that used to vanish (Waymo "Systems Test Engineer" and PACCAR "ECU Test Engineer") are now provisional Adjacent candidates with `no readable text`, and Stellantis "Autodrive Functional Integration Engineer" now passes the title gate and scores as Stretch.

## Acceptance (5.2)

| Check | Result | Evidence |
|---|---|---|
| (i) no `fetched` text fails jd_quality | PASS | 0 failures out of 20 fetched, 2 listing and 0 cached |
| (ii) no gap/matched term is stoplisted, cookie, navigation, location or company | FAIL | 1 offenders across 31 rows |
| (iii) unavailable JD -> provisional candidate or explicit reason | PASS | 0 silent drops |
| (iv) no candidate is above band | PASS | 20 candidates, all re-checked by title_gate |

Hard acceptance result: **FAIL** - (ii) 1 banned terms: [('Torc Robotics', 'Senior, Quality/Test Engineer', 'robotics')]

Above-band re-check on candidate titles: none.

Acceptance (ii) exact cause: Torc Robotics / Senior, Quality/Test Engineer -> 'robotics'. Part 2.2 only excludes terms equal to or containing the full company name, so a term that equals one word of the company name (a company token) can still survive; no rule was changed to hide it.
