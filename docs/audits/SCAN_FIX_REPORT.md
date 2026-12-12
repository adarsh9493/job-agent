# SCAN_FIX_REPORT.md

Branch scan-fix (from phase1a-cleanup). Parts A and B are tagged scan-fix-part-a / -b.

## Part C - JD-driven scan (pipeline only; scan logic and UI still unchanged)

New files: scripts/scan/jd_score.py (gates, JD provider, scoring, tiers) and
scripts/scan/replay_scan.py (replay harness). config/search-profile.json gains the scan
and scoring blocks exactly as specified. etch_jd.py and the live scan path are untouched,
so nothing the UI runs has changed yet.

C2 note: etch_jd.py has **no cache** (verified). Per your decision, caching is added
*around* it in jd_score.JdProvider under data/discovery/jd-cache/<sha1(url)>.json;
etch_jd.py is byte-identical. Cold replay: 13 fetched, 0 cached. Warm rerun against the
same copy: **0 fetched, 13 cached**, identical results - cached JDs do not count against the cap.

Findings from the replay:

1. **Acceptance FAIL (shown as required): Waymo "Systems Test Engineer" is rejected at
   duplicate-url, not decided on its JD.** Root cause is pre-existing and outside the Part C
   edit list: discovery._url_key() strips the query string, so every Waymo URL of the form
   careers.withwaymo.com/jobs?gh_jid=... collapses to careerswithwaymocomjobs. The tracker
   already holds "Staff Field Quality Engineer" (Applied) with that same key, so the new job is
   treated as a duplicate. The other two named rows **are** decided on their JD (both below
   threshold), and every candidate is within 7 days with no powertrain/battery/architect/
   pure-integration title.
2. The GM listing for "Integration and Validation engineer" carries location "United States"
   in the listing but its JD places the role in Herzliya, Israel. The location gate therefore
   cannot see it; the JD is what costs it points. Pre-existing adapter data problem.
3. Principal/staff/lead titles are penalised (-20) rather than gated, because C4 defines the
   seniority penalty and C7 requires the GM "Driving Behavior Validation" row to be decided on
   its JD. Consequence: GM "Principal TLM, Driving Behavior Validation" reaches Adjacent (45).
   If you want such titles gone entirely, adding principal, staff and lead to
   want.excluded_roles in the career profile is enough - say the word and I will do it in D.
4. Calibration: GM validation roles sit at 35-45 because JD requirement extraction from prose
   yields noun phrases, so overlap stays low even when alignment is 100. The thresholds are
   applied exactly as configured; this is a tuning observation, not a code defect.
5. 5 of the 18 JD fetches were unavailable (remote page errors/short text); they were scored
   provisionally from the title and capped at Adjacent, per C3.

No scan was run against the new pipeline beyond this replay, and no UI file changed.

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
| 6. duplicate | 1 | 18 |
| scored, below threshold | 15 | 3 |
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

JD acquisition: fetched **13**, cached 0, skipped by cap 0, unavailable 5, from listing text 0. Only postings that reached the JD stage were fetched; the cap was not reached.

### Candidates

| Company | Title | Posted | Tier | Score | Align | Overlap | Matched | Gaps | JD |
|---|---|---|---|---|---|---|---|---|---|
| Lucid Motors | Sr. Test Engineer, DU | 2026-12-11 | Adjacent | 41 | 75.0 | 0.0 | validation, verification, integration | mechatronics, traction-motor, eol | fetched |
| General Motors | Principal TLM, Driving Behavior Validation | 2026-12-10 | Adjacent | 45 | 100.0 | 22.2 | autonomous vehicle, autonomous driving, av | machine learning, robotics, software engineering | fetched |
| General Motors | Staff Software Systems Engineer - Autonomous Vehicles Validation Confidence | 2026-12-08 | Adjacent | 43 | 100.0 | 16.7 | adas, autonomous vehicle, av | av, safety-relevant systems, automated triage | fetched |

### Scored but below threshold

| Company | Title | Score | Align | Overlap | JD |
|---|---|---|---|---|---|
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
| Waymo | Systems Test Engineer | rejected: duplicate-url |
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

- FAIL: Waymo / Systems Test Engineer was not decided on its JD (duplicate-url)
<!-- replay:end -->
