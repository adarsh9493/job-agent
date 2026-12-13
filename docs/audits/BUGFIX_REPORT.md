# BUGFIX_REPORT.md

Branch `jd-quality` (base `jd-quality-part-5` @ `c45ab28`). Small bug-fix pass: five items, no
refactors, no merge. Every run below used a temp copy of `data/`; nothing was applied, submitted or
written to the real profile. Real `data/` was only read for the 5.3 title check.

## Item 1: page-main chrome removal must not delete the job text

**Change.** In `scripts/scan/fetch_jd.py` the page-main parser no longer removes a chrome-matched
element together with its children unconditionally. Each matched element is buffered; at its end
tag it is dropped only when its decoded text is shorter than `scan.page_main_chrome_max_chars`
(1,500) or when it carries `role="dialog"`, `role="alertdialog"` or `aria-modal="true"`. A longer
matched element is kept: its text is written back into the parent context and its children are
processed with the same rules. The threshold is read from the config key added in item 1.2.

**Files:** `scripts/scan/fetch_jd.py`, `config/search-profile.json`,
`tests/fixtures/paccar_wrapper.html`, `cookie_sibling.html`, `modal_dialog.html`,
`tests/test_jd_extraction.py`.

**Tests (5):** long PACCAR-style wrapper keeps the job text and drops the banner/nav (and
`jd_quality` passes); a short sibling `cookie-consent` banner is still removed; a 3,150-character
`role="dialog"` modal is removed because of the role; an empty (HTTP 202) response stays
unavailable with `no readable JD text on the page`; the configured threshold is 1,500.

**1.5 real-case re-extraction** (read-only, normal fetch path, same day):

| Posting | Method | Chars | jd_quality | First 300 chars |
|---|---|---|---|---|
| PACCAR Electrical Validation Engineer | page-main | 4,960 | ok | `Requisition Summary The successful candidate will manage validation projects for vehicle electrical components and systems. The engineer will define test requirements, design and construct lab test setups, and document results. This position communicates with multiple levels of management, external ` |
| PACCAR ECU Test Engineer | page-main | 4,685 | ok | `PACCAR Electronics is seeking a motivated and experienced ECU Test Engineer. Location: Mount Vernon, WA About PACCAR PACCAR, Inc. is a Fortune 500 company established in 1905 and is recognized as a global leader in the commercial vehicle, financial, and customer service fields. PACCAR is a global te` |

Before the fix both returned `extraction suspect: page-main: shorter than min_jd_chars (80 < 400)`
because the whole `outershell cookiemanageroutershell` wrapper (text length > 1,500) was deleted.
In the re-measure the Electrical posting is `fetched/page-main`, scores 18 and is rejected
`below threshold`; the ECU posting left the PACCAR feed before the run (see acceptance (i)).

## Item 2: words from the posting company name are not skills

**Change.** `term_allowed()` in `scripts/scan/jd_score.py` now splits the posting's company name on
spaces, hyphens, slashes, parentheses and punctuation, lowercases it, ignores words shorter than
four characters, and rejects a term equal to one of those words unless the same term is in the
profile `have` list or the vocabulary (core or supporting). It applies to requirement terms,
matched terms and gaps because all three go through `term_allowed`.

**Tests (5, `tests/test_company_terms.py`):** Torc Robotics excludes `robotics` (3 terms remain,
overlap 100.0, not in matched/gaps); Acme Robotics keeps `robotics` when the vocabulary has it;
General Motors excludes `motors` and `general` while `GM` (two characters, in `have`) survives;
Applied Intuition excludes `applied` and `intuition`; the short-word rule is untouched.

**2.3 acceptance (ii) on the re-measure:** **0 offenders** across 29 rows (the previous
`robotics`/Torc case is gone).

## Item 3: Waymo "no readable text"

**3.1 diagnosis** (one page request per posting with the existing fetcher and pacing):

| Posting | HTTP | Page size | JSON-LD JobPosting | application/json description | Visible text has section markers | Pipeline reason |
|---|---|---|---|---|---|---|
| Systems Test Engineer | 202 | 0 bytes | none | none | none (0 chars) | `no readable JD text on the page` |
| Senior Software Engineer, Agentic Test Systems | 202 | 0 bytes | none | none | none (0 chars) | `no readable JD text on the page` |
| Penetration Tester | 202 | 0 bytes | none | none | none (0 chars) | `no readable JD text on the page` |

The response is `202` from CloudFront with `Content-Length: 0` and no body, so every extraction
method has nothing to parse. A single follow-up request to the same slug URL moments earlier
returned `200` with 128,261 bytes and a redirect to
`careers.withwaymo.com/jobs/systems-test-engineer-mountain-view-california-united-states?gh_jid=8472088`;
immediately after that the host answered `202` again to every request. The board URLs themselves
are `https://careers.withwaymo.com/jobs?gh_jid=<id>`.

**3.2 why the earlier Waymo intern posting extracted.** That posting went through the same
company-site page path and returned a normal `200` page, so `json-ld` found its JobPosting. It is
not a different template or a client-rendered page: the same re-measure run extracted another
Waymo posting ("Senior Machine Learning Engineer, Driver Refinement & Validation") through
`json-ld`, and the Greenhouse public API holds all three target descriptions (2,927 / 2,831 /
3,234 characters). The three failures are intermittent throttling, not missing content.

**3.3 decision: no code change.** The description is not in the response we receive (202, zero
bytes), so item 3.3 applies: keep `unavailable`, no headless browser, and record the reason. The
Greenhouse API would have the text, but the pipeline only sees `careers.withwaymo.com/jobs?gh_jid=…`
where the board type is `company-site` and the board token is not derivable from the URL, so wiring
it would need a new code path and a company-specific token — outside this pass.

**3.4 test.** `tests/fixtures/waymo_202_empty.html` (zero-byte recorded response) plus a test that
the empty response stays unavailable with `no readable JD text on the page` and no method.

## Item 4: penetration-tester titles

`"penetration"` and `"pentest"` were added to `scan.title_negative_terms` (whole-word matching as
already implemented); nothing else changed. `tests/test_title_gate.py` now includes:
"Penetration Tester" -> `excluded domain (title)`, "Pentest Engineer" -> `excluded domain (title)`,
"Software Test Engineer" -> pass, "Systems Test Engineer" -> pass.

## Item 5: HTML entities in titles

**5.1 change.** `fresh_scan.unescape_title()` applies `html.unescape`, then a second pass when the
result still contains an entity, and `normalize_posting()` uses it for the stored title. `job_id`,
the duplicate key and every URL/id-derived key are still computed from the original `raw` values.

**5.2 tests (5, `tests/test_titles.py`):** `Senior System &amp; Subsystem HIL Simulation
Integration Engineer` -> `Senior System & Subsystem HIL Simulation Integration Engineer`;
`R&amp;D Test Engineer` -> `R&D Test Engineer`; a plain title is unchanged; `&amp;amp;` becomes
`&`; the job id and `discovery._job_key` are identical for the entity title and its decoded form.

**5.3 finding (check only).** The `"?"` in the earlier reports is an artifact of the temporary
report renderer, not stored data. The board value is
`'Senior QA Engineer – AV Behavior Simulation Testing'` (repr shows `\u2013`, bytes
`\xe2\x80\x93`; no `?`), and `SCAN_REVIEW_2.md` contains `Senior QA Engineer ? AV …` because that
renderer's `clean()` did `.encode("ascii", "replace")`. The report file itself is UTF-8; the
replacement happened before writing. Stored titles keep the real en dash.

## Regression gate

| Check | Result |
|---|---|
| Full suite | 311 tests OK (6 browser tests skipped) |
| `validate_all.py` | `{"ok": true}` |
| py_compile / node --check | 0 / 0 |
| UI inventory (fresh port, temp copy) | 0 console errors, 0 page errors; no element-set difference versus `UI_BASELINE_BUGFIX.json` |
| Intended data difference | candidate count 4 -> 3 (items 1–4 change what reaches the list); no snapshot in the inventory contained an `&amp;` title |
| Start/Stop, Refresh, Scan now, navigation | exercised by the inventory; labels `Stop` -> `Start` as before |
| Skip | POST `/api/candidates/…/skip` -> 200 |
| Proceed with tailoring, Agent apply, Mark applied manually | present and wired; batch not started (nothing applied) |
| Near-miss section | present, read-only, zero buttons |
| Provisional label | asserted on a fixture candidate: `JD unavailable - provisional` + `no readable text`, exactly one button, 0 console errors |
| Document links | Resume / Cover letter / Job.md each 200 |
| Dashboard counts | equal to `/api/metrics` before and after |

## Re-measure (`docs/audits/SCAN_REVIEW_3.md`)

30-day baseline on a temp copy with the 9 seed companies and `jd_fetch_cap=200` in memory only:
29 JD-stage postings (24 same as SCAN_REVIEW_2, 3 new, 2 changed, 5 dropped), 23 JDs fetched,
2 listing, 2 unavailable (both Waymo), 98.5 s.

| Acceptance | Result | Evidence |
|---|---|---|
| (i) PACCAR ECU + Electrical have a JD that passes `jd_quality` | **PASS** | Electrical: `fetched/page-main`, quality ok (4,960 chars in the isolated recheck); ECU left the feed before the run and the isolated recheck extracted it at 4,685 chars, quality ok |
| (ii) acceptance (ii) from SCAN_REVIEW_2 has 0 offenders | **PASS** | 0 banned terms across 29 rows |
| (iii) Penetration Tester rejected, not a candidate | **PASS** | `excluded domain (title)` |
| (iv) no stored title contains `&amp;` | **PASS** | 0 of 5,355 normalised titles; 70 raw feed titles had `&amp;` and were decoded |
| (v) unavailable JDs not higher than 7 | **PASS** | 2 (was 7), same `no readable text` class (Waymo 202) |

## Final UI diff

| Element | Baseline | Now | Class |
|---|---|---|---|
| Sidebar Start/Stop, Refresh | present | unchanged | kept |
| Search scan summary, Scan now | present | unchanged | kept |
| Search candidates, Skip, tier, score | present | unchanged (one fewer candidate: 4 -> 3) | kept / data change |
| Provisional label + grey reason | present | unchanged, re-asserted on a fixture candidate | kept |
| Near-miss section | read-only, no buttons | unchanged | kept |
| Scan details table | Company, Category, ATS, Found, Title, JD pass, JD method, Secs, Rejections | unchanged | kept |
| Job titles | could contain `&amp;` | decoded to `&` (data-level) | changed (item 5) |
| Jobs document links and batch buttons | present | unchanged, links 200 | kept |
| Dashboard | counts and applied list | unchanged, metrics equal | kept |
| New elements | – | none | – |

## New risks

1. The 1,500-character rule keeps a matched wrapper's own text; if a site puts the cookie sentence
   inside the same long wrapper (not a separate banner element), it can survive into the JD. The
   quality gate catches the two-marker case but not a single marker.
2. The company-word rule drops genuine skills that collide with a 4+ letter company word unless the
   profile lists them (`robotics` for Torc, `applied` for Applied Intuition).
3. Waymo-style `202` empty responses are not retried (only 429/503 are, by prior instruction), so
   each scan may spend one of the three provisional attempts on a throttled request.
4. Decoding titles slightly changes the possible-duplicate comparison for entity titles; it never
   changes a hard key and never removes a posting automatically.
5. Titles already stored in `last_search`/`first-seen.json` keep `&amp;` until the next scan
   rewrites those records.

## Problems noticed but NOT fixed

- `fetch_jd.TIMEOUT` remains 25 s (the pass explicitly says not to change it).
- `202` with an empty body has no retry path; reported above with the exact response.
- Report renderers from earlier phases printed `?` for non-ASCII text; only this report states the
  cause, no renderer code is in the repo.
- PACCAR's ECU posting left the feed between the isolated recheck and the re-measure.
- Phrase fragments such as `etc`, `signal generators` still appear in gaps; not stoplisted.

## Commit and tag

```
<next>  jd-quality part 6: extraction wrapper fix, company-name terms, title terms, entities
tag:    jd-quality-part-6
```

No existing test was deleted or weakened; `tests/test_title_gate.py` only gained three table cases.
