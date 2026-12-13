# SCAN_REVIEW_3.md

Re-measure after the part 6 fixes. One 30-day baseline on a temp copy of `data/` with the
9 seed companies imported and `scan.jd_fetch_cap=200` in memory only. Nothing applied;
real `data/` untouched.

Run: 98.5 s, 59 approved companies, 29 postings at the JD stage. Provider: {'listing': 2, 'cached': 0, 'fetched': 23, 'skipped_cap': 0, 'unavailable': 2}.

## a) JD-stage table with the change versus SCAN_REVIEW_2

| Company | Title | Posted | Age | JD | Method | Tier / reason | Score | Change vs SCAN_REVIEW_2 |
|---|---|---|---|---|---|---|---|---|
| General Motors | Senior Software Engineering - Autonomy Build & I | 2026-12-09 | 3 | fetched | json-ld | Stretch | 72 | same |
| General Motors | Senior Software, AV Platform Core Test | 2026-11-13 | 29 | fetched | json-ld | Stretch | 72 | same |
| General Motors | Component HIL Simulation and Integration Enginee | 2026-12-03 | 9 | fetched | json-ld | Stretch | 64 | same |
| General Motors | Senior System & Subsystem HIL Simulation Integra | 2026-12-04 | 8 | fetched | json-ld | Stretch | 63 | same |
| General Motors | Senior System & Subsystem HIL Simulation Integra | 2026-12-02 | 10 | fetched | json-ld | Stretch | 63 | same |
| General Motors | Software Engineering in Test | 2026-11-27 | 15 | fetched | json-ld | Stretch | 62 | same |
| Stellantis | Autodrive Functional Integration Engineer | 2026-12-07 | 5 | fetched | json-ld | Stretch | 62 | same |
| Ouster | Senior Reliability and Verification Engineer | 2026-12-01 | 11 | listing | api | Stretch | 61 | same |
| Waymo | Senior Machine Learning Engineer, Driver Refinem | 2026-11-17 | 25 | fetched | json-ld | Stretch | 55 | tier changed: Adjacent (provisional) -> Stretch |
| Torc Robotics | Senior System Test Engineer - Simulation | 2026-11-18 | 24 | fetched | api | Stretch | 55 | same |
| Avride | Senior QA Engineer ? AV Behavior Simulation Test | 2026-12-03 | 9 | fetched | api | Stretch | 55 | new (posting or gate set differs from SCAN_REVIEW_2) |
| Torc Robotics | Senior, Quality/Test Engineer | 2026-11-18 | 24 | fetched | api | Stretch | 51 | same |
| General Motors | System & Subsystem HIL Simulation Integration En | 2026-12-02 | 10 | fetched | json-ld | Stretch | 50 | same |
| Rivian | Sr. Power Electronics Software Validation Engine | 2026-11-16 | 26 | fetched | json-ld | Stretch | 45 | same |
| Waymo | Senior Software Engineer, Agentic Test Systems | 2026-11-13 | 29 | unavailable | - | Adjacent (provisional) | 0 | same |
| Waymo | Systems Test Engineer | 2026-12-09 | 3 | unavailable | - | Adjacent (provisional) | 0 | same |
| Scout Motors | Engineer, Range Extender Calibration and Testing | 2026-12-09 | 3 | fetched | api | rejected: below threshold | 28 | same |
| Rivian | Test Engineer II, Power Electronics | 2026-11-16 | 26 | fetched | json-ld | rejected: below threshold | 22 | same |
| Lucid Motors | Vehicle Test Engineer II, Vehicle Efficiency Eng | 2026-11-12 | 30 | fetched | json-ld | rejected: below threshold | 19 | same |
| Applied Intuition | Sensor Validation Engineer | 2026-11-23 | 19 | listing | api | rejected: below threshold | 18 | same |
| PACCAR | Electrical Validation Engineer | 2026-12-12 | 0 | fetched | page-main | rejected: below threshold | 18 | tier changed: Adjacent (provisional) -> rejected: below thre |
| ZF Group | Senior Test Engineer | 2026-12-13 | -1 | fetched | page-main | rejected: below threshold | 7 | new (posting or gate set differs from SCAN_REVIEW_2) |
| Rivian | Vehicle Software Quality Test Engineer | 2026-11-17 | 25 | fetched | json-ld | rejected: below threshold | 0 | same |
| Stellantis | Test Tech & Analysis | 2026-12-08 | 4 | fetched | json-ld | rejected: below threshold | 0 | same |
| Bosch | Backend development ?s QA support gyakornok | 2026-12-11 | 1 | fetched | api | rejected: below threshold | 0 | new (posting or gate set differs from SCAN_REVIEW_2) |
| Continental | Internal - Quality Assurance Engineer | 2026-12-10 | 2 | fetched | api | rejected: below threshold | 0 | same |
| Torc Robotics | Autonomy Software Integration Engineer II | 2026-11-19 | 23 | - | - | rejected: duplicate-job-id | - | same |
| General Motors | Integration and Validation engineer | 2026-12-07 | 5 | - | - | rejected: non-US (JD) | - | same |
| Scout Motors | Engineer, Whole Vehicle Test & Validation | 2026-11-20 | 22 | - | - | rejected: duplicate-job-id | - | same |

29 rows in this run; 24 unchanged, 3 new, 2 changed, 5 dropped from the previous table.

### Dropped rows and why

| Company | Title | SCAN_REVIEW_2 outcome | Why it is not in this run |
|---|---|---|---|
| Avride | Senior QA Engineer ? AV Behavior Simulation Test | Stretch | not on the board now |
| Adient | Validation Engineer | Adjacent (provisional) | not on the board now |
| Waymo | Penetration Tester | Adjacent (provisional) | now rejected: excluded domain (title) |
| PACCAR | ECU Test Engineer | Adjacent (provisional) | not on the board now |
| Bosch | Backend development ?s QA support gyakornok | rejected: below threshold | not on the board now |

## b) JD availability, before vs after

| Reason | SCAN_REVIEW_2 | SCAN_REVIEW_3 | Companies after |
|---|---|---|---|
| no URL | 0 | 0 | - |
| no readable text | 6 | 2 | Waymo |
| rate limited | 0 | 0 | - |
| not found | 1 | 0 | - |
| timeout | 0 | 0 | - |
| retry limit reached | 0 | 0 | - |
| outside retry window | 0 | 0 | - |
| skipped by cap | 0 | 0 | - |

Both remaining unavailable rows are Waymo pages that answered HTTP 202 with an empty body
(CloudFront throttling the request); they are provisional candidates, not drops.

## c) Acceptance

| Check | Result | Evidence |
|---|---|---|
| (i) PACCAR ECU + Electrical have a JD that passes jd_quality | PASS | Electrical Validation Engineer: `fetched/page-main` in this run, quality ok (see BUGFIX_REPORT for the isolated recheck: 4,960 chars). ECU Test Engineer left the PACCAR feed before this run; the isolated recheck extracted it at 4,685 chars, quality ok. |
| (ii) acceptance (ii) from SCAN_REVIEW_2 reports 0 offenders | PASS | 0 banned terms across 29 rows |
| (iii) Penetration Tester rejected and no longer a candidate | PASS | `excluded domain (title)`; absent from the candidate list |
| (iv) no stored title contains `&amp;` | PASS | 0 normalised titles carry an entity; 70 raw feed titles contained `&amp;` and were decoded |
| (v) unavailable JDs not higher than 7 | PASS | 2 (was 7), same reason class (`no readable text`, Waymo 202 empty responses) |

