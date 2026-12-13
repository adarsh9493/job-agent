# SCAN_REVIEW.md

Read-only diagnostics from one 30-day baseline run on a temp copy of `data/` with the 9 seed companies imported. For this run only, `scan.jd_fetch_cap` was overridden to 200 in the temp copy's in-memory config; the repo config was not changed. Nothing was written to real data.

Run: 93.0 s, 41 postings reached the title stage, JD provider counts {'listing': 0, 'cached': 0, 'fetched': 28, 'skipped_cap': 0, 'unavailable': 12}.

## a) JD-stage table (postings that passed location, age <= 30, visa and the title gate)

| Company | Title | Posted | date_source | Age | JD | Tier / reason | Score | Align | Overlap | Matched | Gaps |
|---|---|---|---|---|---|---|---|---|---|---|---|
| General Motors | Senior Software, AV Platform Core Test | 2026-11-13 | posted | 29 | fetched | Stretch | 70 | 100.0 | 33.3 | adas, av, hil | computer science, electrical engineering, capl |
| General Motors | Software Engineering in Test | 2026-11-27 | posted | 15 | fetched | Stretch | 61 | 100.0 | 14.3 | adas, autonomous vehicle, av | mechatronics, software engineering, electrical engineering |
| Torc Robotics | Senior System Test Engineer - Simulation | 2026-11-18 | posted | 24 | fetched | Stretch | 55 | 100.0 | 0.0 | autonomous vehicle, autonomous driving, perception | computer engineering, robotics engineering, systems engineering |
| Avride | Senior QA Engineer ? AV Behavior Simulation Testing | 2026-12-03 | posted | 9 | fetched | Stretch | 55 | 100.0 | 0.0 | autonomous vehicle, autonomous driving, av | sql, llm, radar |
| Torc Robotics | Senior, Quality/Test Engineer | 2026-11-18 | posted | 24 | fetched | Stretch | 50 | 83.3 | 8.7 | autonomous vehicle, verification, v&v | education, licensing, computer science |
| General Motors | Principal TLM, Driving Behavior Validation | 2026-12-10 | posted | 2 | fetched | Stretch | 45 | 100.0 | 22.2 | autonomous vehicle, autonomous driving, av | machine learning, robotics, software engineering |
| General Motors | Staff Software Systems Engineer - Autonomous Vehicles Validation Confidence | 2026-12-08 | posted | 4 | fetched | Stretch | 43 | 100.0 | 16.7 | adas, autonomous vehicle, av | av, safety-relevant systems, automated triage |
| Glydways | System Test Lead | 2026-12-03 | posted | 9 | fetched | near_miss | 39 | 100.0 | 8.2 | autonomous vehicle, hil, sil | en, computer science, ci |
| General Motors | Staff Engineer, Systems Test / QA | 2026-12-07 | posted | 5 | fetched | near_miss | 38 | 100.0 | 7.1 | hil, sil, test automation | ca, robotics, system |
| General Motors | Staff Hardware Validation Engineer, SDV Aggregator | 2026-12-07 | posted | 5 | fetched | near_miss | 37 | 100.0 | 4.0 | hil, validation, v&v | electronics, mechanical, mechatronics |
| Zoox (Amazon) | Senior/Staff Hardware Test Automation Engineer, Robot Platform | 2026-11-18 | posted | 24 | fetched | near_miss | 35 | 100.0 | 0.0 | test automation, validation, verification | bs, computer science, $206 |
| Stellantis | Validation Project Chief | 2026-11-16 | posted | 26 | fetched | near_miss | 35 | 75.0 | 30.0 | hil, validation, verification | basic qualifications:, automotive engineering, computer engineering |
| Lucid Motors | Sr. Prototype Driver, Vehicle Test | 2026-11-30 | posted | 12 | fetched | rejected: below threshold | 28 | 50.0 | 0.0 | verification, integration | us, dmv, including rain |
| Scout Motors | Engineer, Range Extender Calibration and Testing | 2026-12-09 | posted | 3 | fetched | rejected: below threshold | 28 | 50.0 | 0.0 | validation, integration | what you?ll do, suv, nc |
| Waymo | Senior Machine Learning Engineer, Driver Refinement & Validation | 2026-11-17 | posted | 25 | unavailable | rejected: below threshold | 25 | 25.0 | None | validation |  |
| Applied Intuition | Sensor Validation Engineer | 2026-11-23 | posted | 19 | unavailable | rejected: below threshold | 25 | 25.0 | None | validation |  |
| Bosch | eAxle Transmission Validation Team Leader | 2026-12-11 | posted | 1 | unavailable | rejected: below threshold | 25 | 25.0 | None | validation |  |
| Bosch | eAxle Validation Engineer | 2026-12-11 | posted | 1 | unavailable | rejected: below threshold | 25 | 25.0 | None | validation |  |
| Gentex | Laboratory Validation Engineer I - Mechanical Test Lab | 2026-12-07 | posted | 5 | unavailable | rejected: below threshold | 25 | 25.0 | None | validation |  |
| Adient | Validation Engineer | 2026-11-17 | posted | 25 | unavailable | rejected: below threshold | 25 | 25.0 | None | validation |  |
| Ouster | Senior Reliability and Verification Engineer | 2026-12-01 | posted | 11 | unavailable | rejected: below threshold | 25 | 25.0 | None | verification |  |
| General Motors | Principal Systems Engineer - Autonomy Behavior Validation | 2026-11-19 | posted | 23 | fetched | rejected: below threshold | 21 | 75.0 | 0.0 | autonomous vehicle, perception, validation | systems engineering, mechanical engineering, aerospace engineering |
| Lucid Motors | Vehicle Test Engineer II, Vehicle Efficiency Engineering | 2026-11-12 | posted | 30 | fetched | rejected: below threshold | 18 | 25.0 | 10.0 | validation | coast-down, hvac, hbm |
| Stellantis | NVH Automotive Test Mechanic | 2026-12-01 | posted | 11 | fetched | rejected: below threshold | 18 | 25.0 | 9.1 | validation | basic qualifications:, repair, prototype |
| Rivian | Sr. Mechanical Systems & Validation Engineer, Electric Motor | 2026-11-19 | posted | 23 | fetched | rejected: below threshold | 14 | 25.0 | 0.0 | validation | california, rivian, toggle navigation |
| Rivian | Sr. Power Electronics Software Validation Engineer | 2026-11-16 | posted | 26 | fetched | rejected: below threshold | 14 | 25.0 | 0.0 | validation | california, rivian, toggle navigation |
| Rivian | Vehicle Operator II, Autonomy Systems Validation (2nd Shift) | 2026-12-01 | posted | 11 | fetched | rejected: below threshold | 14 | 25.0 | 0.0 | validation | vehicle operator ii, arizona, rivian |
| PACCAR | Electrical Validation Engineer | 2026-12-12 | posted | 0 | fetched | rejected: below threshold | 14 | 25.0 | 0.0 | validation | electrical validation engineer, paccar, accept all cookies |
| Waymo | Senior Software Engineer, Agentic Test Systems | 2026-11-13 | posted | 29 | unavailable | rejected: below threshold | 0 | 0.0 | None |  |  |
| Waymo | Systems Test Engineer | 2026-12-09 | posted | 3 | unavailable | rejected: below threshold | 0 | 0.0 | None |  |  |
| Rivian | Vehicle Software Quality Test Engineer | 2026-11-17 | posted | 25 | fetched | rejected: below threshold | 0 | 0.0 | 0.0 |  | arizona, rivian, toggle navigation |
| Rivian | Test Engineer II, Power Electronics | 2026-11-16 | posted | 26 | fetched | rejected: below threshold | 0 | 0.0 | 0.0 |  | test engineer ii, california, rivian |
| Stellantis | Test Tech & Analysis | 2026-12-08 | posted | 4 | fetched | rejected: below threshold | 0 | 0.0 | 0.0 |  | stellantis job #2023324, auburn hills, mi |
| Stellantis | Validation Engineer - Manual Transmission & Driveline Development | 2026-12-01 | posted | 11 | fetched | rejected: below threshold | 0 | 25.0 | 0.0 | validation | basic qualifications:, excel, pc |
| Stellantis | Performance Dyno Test Cell Operator | 2026-11-20 | posted | 22 | fetched | rejected: below threshold | 0 | 0.0 | 0.0 |  | stellantis job #2022081, auburn hills, mi |
| PACCAR | ECU Test Engineer | 2026-12-11 | posted | 1 | fetched | rejected: below threshold | 0 | 0.0 | 0.0 |  | ecu test engineer, paccar, accept all cookies |
| Bosch | Content Artist (3D), Testing & Technical Deployment Consultant | 2026-12-11 | posted | 1 | unavailable | rejected: below threshold | 0 | 0.0 | None |  |  |
| Bosch | Backend development ?s QA support gyakornok | 2026-12-11 | posted | 1 | unavailable | rejected: below threshold | 0 | 0.0 | None |  |  |
| Ouster | Staff Software Engineer in Test, Lidar Systems | 2026-12-01 | posted | 11 | unavailable | rejected: below threshold | 0 | 0.0 | None |  |  |
| General Motors | Integration and Validation engineer | 2026-12-07 | posted | 5 | fetched | rejected: non-US (JD) | None | None | None |  |  |
| Scout Motors | Engineer, Whole Vehicle Test & Validation | 2026-11-20 | posted | 22 | not fetched | rejected: duplicate-job-id | None | None | None |  |  |

## b) Age-gate cost (title-stage postings by age bucket and outcome)

| Age bucket | Strong | Stretch | Adjacent | near_miss | rejected | unknown | Total |
|---|---|---|---|---|---|---|---|
| 0-7 | 0 | 2 | 0 | 2 | 11 | 0 | 15 |
| 8-14 | 0 | 1 | 0 | 1 | 6 | 0 | 8 |
| 15-30 | 0 | 4 | 0 | 2 | 12 | 0 | 18 |

Counts are postings that reached the title stage within 30 days; the 7-day window would drop the 8-14 and 15-30 rows.

## c) JD availability (unavailable reasons)

| Reason | Count | Companies |
|---|---|---|
| no URL | 4 | Bosch |
| no readable JD text on the page | 3 | Waymo |
| shorter than min_jd_chars | 3 | Applied Intuition, Ouster |
| HTTP Error 429: Too Many Requests | 2 | Adient, Gentex |

Provider totals: fetched 28, cached 0, unavailable 12, skipped by cap 0, listing text 0.

## d) Rejection counts by gate (whole run)

| Gate / reason | Count |
|---|---|
| stale | 2561 |
| title-not-test | 1202 |
| non-US (listing) | 993 |
| exclude:manager | 207 |
| exclude:intern | 110 |
| exclude:technician | 108 |
| exclude:manufacturing | 69 |
| exclude:sales | 31 |
| below threshold | 27 |
| exclude:director | 16 |
| exclude:architect | 13 |
| exclude:battery | 12 |
| candidate | 7 |
| near miss | 5 |
| exclude:powertrain | 5 |
| exclude:ev charging | 2 |
| non-US (JD) | 1 |
| duplicate-job-id | 1 |

Total postings processed: 5370 (includes candidates and near misses).

## e) Unread boards in this run (status from the diagnostics scan)

| Company | Status | Reason | OEM |
|---|---|---|---|
| Mobileye | no_adapter | no adapter registered on the company entry or legacy table | no |
| Toyota (TMNA / TRI) | unreachable | board fetch returned no postings (HTTP error, timeout or parse) | yes |
| Honda | no_adapter | no adapter registered on the company entry or legacy table | yes |
| Hyundai America | no_adapter | no adapter registered on the company entry or legacy table | yes |
| Kia America | no_adapter | no adapter registered on the company entry or legacy table | yes |
| Nissan | no_adapter | no adapter registered on the company entry or legacy table | yes |
| Mercedes-Benz USA | no_adapter | no adapter registered on the company entry or legacy table | yes |
| Volkswagen Group of America | no_adapter | no adapter registered on the company entry or legacy table | yes |
| Volvo Cars USA | unreachable | board fetch returned no postings (HTTP error, timeout or parse) | yes |
| Polestar | unreachable | board fetch returned no postings (HTTP error, timeout or parse) | yes |
| Navistar (VW) | no_adapter | no adapter registered on the company entry or legacy table | yes |
| Cummins | unreachable | board fetch returned no postings (HTTP error, timeout or parse) | yes |
| Magna International | no_adapter | no adapter registered on the company entry or legacy table | no |
| Valeo | no_adapter | no adapter registered on the company entry or legacy table | no |
| Lear Corporation | unreachable | board fetch returned no postings (HTTP error, timeout or parse) | no |
| Visteon | no_adapter | no adapter registered on the company entry or legacy table | no |
| Harman (Samsung) | no_adapter | no adapter registered on the company entry or legacy table | no |
| Panasonic Automotive | no_adapter | no adapter registered on the company entry or legacy table | no |
| DENSO | no_adapter | no adapter registered on the company entry or legacy table | no |
| BorgWarner | unreachable | board fetch returned no postings (HTTP error, timeout or parse) | no |
| Qualcomm (Automotive) | no_adapter | no adapter registered on the company entry or legacy table | no |

## f) The ten example rows from SCAN_DIAGNOSIS.md section 5

| Company | Title | Now | Why |
|---|---|---|---|
| Waymo | Systems Test Engineer | rejected: below threshold | rejected: below threshold, score 0, JD unavailable (provisional) |
| General Motors | Integration and Validation engineer | rejected: non-US (JD) | rejected: non-US (JD), score None, JD fetched |
| General Motors | Staff Software Systems Engineer - Autonomous Vehicles Validation | Stretch | Stretch, score 43, JD fetched |
| General Motors | Principal TLM, Driving Behavior Validation | Stretch | Stretch, score 45, JD fetched |
| General Motors | Staff Engineer, Systems Test / QA | near_miss | near_miss, score 38, JD fetched |
| Stellantis | Autodrive Functional Integration Engineer | rejected: title-not-test | integration without a test/validation/verification word |
| Lucid Motors | Sr. Test Engineer, DU | not in the title-stage records | dropped before the title gate or not found in this run |
| PACCAR | ECU Test Engineer | rejected: below threshold | rejected: below threshold, score 0, JD fetched |
| Bosch | V&V Test Manager | rejected: exclude:manager | manager is in want.excluded_roles |
| Zoox (Amazon) | Data Scientist - Perception Verification and Validation | rejected: stale | posted 2026-09-09, outside the 30-day baseline window |

## How to run it for real (read-only instructions; nothing was executed on real data)

### a) Import the seed into your real profile

1. Run `python scripts/profile/import_companies.py` from the repo root.
2. It writes a timestamped backup next to the file, e.g. `data/profile/companies.json.bak-20261212153000`, before changing anything.
3. Expected output shape: `{"ok": true, "added": [9 names], "skipped_excluded": [], "already_present": [], "backup": "...bak-..."}`. A second run prints `"added": []` and lists the 9 under `already_present`.
4. Use `--dry-run` first if you want the summary without writing.

### b) Run the 30-day baseline scan on your real data

1. Start the UI (`start-ui.cmd`) and click **Scan now**. The scan opens a session automatically; the first scan after a fresh `data/discovery/first-seen.json` is the one-time 30-day baseline (the page shows "First scan uses a one-time 30-day baseline").
2. Command-line equivalent: `python scripts/scan/fresh_scan.py --all --baseline` (scanner only; the UI path also runs the JD pipeline and writes the checkpoint).
3. What it writes: `data/state/state.json` (`last_search`: summary, coverage, funnel, candidates, near_misses), `data/discovery/first-seen.json` (`first_seen_at` per job and `baseline_completed: true`), `data/discovery/funnel.jsonl`, and `job_stages` for candidates.
4. Effect on later scans: after `baseline_completed` is true, scans use the normal 7-day window; jobs keep their first-seen date, and unknown-date jobs are admitted once as `first-seen`. Moving or deleting `first-seen.json` would trigger a new baseline and lose the first-seen history, so keep it.

### c) Undo the import

1. Restore the backup printed by the import: `Copy-Item data\profile\companies.json.bak-<timestamp> data\profile\companies.json` (PowerShell) or copy it over `companies.json` in Explorer.
2. Alternative: remove the nine by name with `python scripts/runtime/companies.py remove "<name>"` for each added company.
3. The import never edits or deletes existing entries, so restoring the backup only removes the nine seed rows.

