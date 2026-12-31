---
name: job-search
description: Use when searching company career portals nationwide in the US for fresh roles matching profile.json target titles. Discover, evaluate full JDs, rank tiers, and queue eligible candidates. No company whitelist.
---

# Job Search

Follow `AGENTS.md` and the exact filter definitions in `reference/filters.md`.

## Inputs

- `my_profile/secrets/preferences/companies.md` — legacy file only (never a discovery filter, no
  longer maintained or queried). There is no company whitelist and no company-notes workflow.
- `my_profile/profile.json` — confirmed profile, authorization, locations, exclusions, salary;
  check readiness with `onboarding.py status --text`.
- `my_profile/applications/tracker/applications.xlsx` — duplicate checks via
  `tracker.py has-applied`; never read the sheet whole.
- `my_profile/secrets/preferences/prior-applications.md` and `my_profile/secrets/runtime/state.json`.

## Workflow

1. Check profile readiness; load profile, tracker, prior applications, and state once. Re-grade
   current folders against the strict ADAS/AD rule; remove only out-of-scope drafts.
2. Walk board-registry companies from the saved sweep cursor (there is no approved-company list).
   Read company business sources and classify mixed-business roles by business line; company
   research notes are no longer maintained as a workflow artifact.
3. Discover roles in the background with `fresh_scan.py` only. Only titles matching
   `preferences.target_titles` in `profile.json` are in scope — no generic tester/QA fallback and
   no adjacent-title surfacing; empty target titles fail discovery loudly. Discovery is
   nationwide across the US. Do not browse for broad search; open one visible page only for a
   specific candidate as the start of an application attempt, dismiss consent first, inspect the
   complete JD, and continue only if in scope. If a company has no adapter or scanning fails,
   record it as unsearched; unsupported companies remain unsearched for this run.
4. Retrieve the complete JD from the official page whenever available; listing metadata alone is
   never a completed evaluation. Discovery saves it as `job_description.txt` (+ `job_posting.url`)
   in the minimal job folder, then use `workflow.py discover --postings postings.json` (title/
   location/exclusion/freshness/duplicate filters; analyzes, evaluates, ranks),
   `workflow.py attach-jd <key> --jd path/to/job_description.txt` for an incomplete JD, or
   `match_job.py analyze|evaluate` for one role. Missing JD is **Incomplete analysis**, never Tier
   C; never invent JD content.
5. Verify the strict domain lock from the JD: ADAS/AD/autonomy validation must be primary. Reject
   unrelated EV/powertrain, infotainment, production quality, generic SDET/QA, and non-automotive
   robotics. A different title alone is not a rejection; judge by responsibilities/evidence.
6. Freshness: prefer last 24 hours; use up to 7 days only after fresher results are exhausted.
   Never queue unknown or older dates.
7. Check work authorization, sponsorship, location, salary floor, exclusions, manager status, and
   company ATS limits. Unknown legal/eligibility answers block the application; record and
   continue. Never infer immigration/authorization/sponsorship status.
8. Deduplicate against tracker, prior applications, and current/history folders using company, job
   ID, URL, and title + location; workflow discovery and submission review check duplicates too.
9. Review ranked opportunities without hiding Tier B, Tier C, or incomplete results:
   `workflow.py review --text` shows ranked title/company/location/tier/gaps;
   `workflow.py inspect <key>` shows full analysis. Filters/omitted remain explicit
   (`--tiers`, `--min-score`, `--show-omitted`).
10. Tiers: **A — Strong match** (strong evidence, no hard constraint); **B — Potential match**
    (transferable alignment with gaps); **C — Weak match** (major gaps/hard constraint).
    Preferred gaps never force Tier C. Report missing qualifications as missing evidence, not
    proof of lack; ask the user to confirm unknown/ambiguous items.
11. Queue at most one role per company per round, in board-registry sweep order, choosing among
    fresh eligible roles by full-JD matching (Tier A > B > C, score/preferences, never title
    similarity alone). No agent cooling/cap; obey company limits and interview blocks. Use
    `workflow.py select <key>` for preparation.
12. Save the observed JD in the job folder. `match_score.py` is a post-render signal, never a gate.

## Rules

- Never use LinkedIn, Indeed, or Glassdoor as a job source.
- Do not infer automotive industry or ADAS/AD relevance from a job title alone.
- Do not queue product-development, people-manager, or ineligible roles; apply sequentially.
- Use `sweep.py` only for board-registry order and active interview blocking.

## Output

Eligible, nonduplicate candidates with complete observed JDs, ranked Tier A/B/C/Incomplete results
with explanations, and the queue updated in `my_profile/secrets/runtime/state.json`.
