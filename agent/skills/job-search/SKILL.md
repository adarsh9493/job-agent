---
name: job-search
description: Use when searching approved company career portals for fresh ADAS/AD validation roles. Verify eligibility and duplicates, then queue eligible candidates.
---

# Job Search

Find fresh ADAS/AD validation roles on approved company career portals. This skill follows the
current policy in `AGENTS.md`; it does not define a separate search policy.

## Inputs

- `my_profile/career/preferences/companies.md` — approved companies, career URLs, ATS types, and
  industry evidence. Query it with `python scripts/runtime/companies.py show "<name>"` (cached
  verdict + stale flag).
- `my_profile/profile.json` — work authorization, locations, exclusions, and salary floor.
- `my_profile/applications/tracker/applications.xlsx` — check duplicates with
  `python scripts/runtime/tracker.py has-applied`; never read the sheet whole.
- `my_profile/career/preferences/prior-applications.md` — pre-existing applications; compare company
  + title + location.
- `my_profile/runtime/state.json` — current queue and rotating sweep cursor; read it through
  `python scripts/runtime/state.py` / `sweep.py --next`.

**Full filter definitions (automotive-first, role function, strict ADAS/AD lock, freshness, sweep):
`reference/filters.md`.** Apply them exactly; this skill does not redefine them.

## Workflow

1. Load profile, tracker, prior applications, and state once for the sweep; reuse those loaded facts
   between companies and re-read only when a source changes. Re-grade folders in
   `my_profile/applications/history/current/` against the strict ADAS/AD rule in `AGENTS.md`.
   Leave in-scope work intact; remove only out-of-scope generated drafts.
2. Walk the approved company list in order from the saved rotating cursor. Read the company’s own
   business sources and classify mixed-business roles by business line before searching. Record the
   verdict and evidence in `companies.md`.
3. Discover roles in the background with `scripts/scan/fresh_scan.py` only. Do not use a browser for
   broad job search. Open the visible browser only for a specific scanner candidate as the start of
   an application attempt; dismiss consent first, inspect its complete official-portal JD, and
   continue filling only if it is in scope. If the company has no scanner adapter or scanning fails,
   record it as unsearched and continue; do not substitute another search channel.
4. Inspect the complete job description. The primary validation target must be ADAS/AD/autonomy;
   a relevant title or a general automotive employer is not enough. Reject unrelated roles including
   EV/powertrain, infotainment, production quality, generic SDET/QA, and non-automotive robotics.
   Use `match_job.py evaluate --jd <path> --title "<t>" --company "<co>"` (or `--job-folder`) for
   Tier A/B/C results; `fresh_scan.py --include-adjacent` surfaces related titles. Title alone never
   rejects.
5. Apply the freshness rule: prefer postings from the last 24 hours; use up to 7 days only after
   fresher results are exhausted. Never queue unknown or older dates.
6. Check work authorization, sponsorship, location, salary floor, exclusions, manager status, and
   company ATS limits. An unknown legal/eligibility answer blocks this application; record it and
   continue to the next role.
7. Deduplicate against the tracker, prior applications, and current/history folders using company,
   job ID, URL, and title + location. Verify possible duplicates before queueing.
8. A scanner hit is not an industry, ADAS/AD, eligibility, or duplicate approval. Verify those from
   the official job page only after opening a specific candidate as an application attempt. No scan
   results do not mean no jobs exist; unsupported companies remain unsearched for this run.
9. Queue at most one role per company in each round, in company-list order. Choose the freshest
   eligible role, then the best match. Continue round-robin from the next company after each round.
   There is no agent-imposed cooling period or queue cap; obey only company-stated application limits
   and active interview blocks.
10. Save the observed JD in the job folder. Prioritize with the full-JD matcher (Tier A > B > C,
    then score/preferences); missing JD is incomplete, not weak. Score the exact tailored resume PDF
    after rendering; `Match %` is a tailoring signal, never an eligibility gate.

## Rules

- Never use LinkedIn, Indeed, or Glassdoor as a job source.
- Do not infer automotive industry or ADAS/AD relevance from a job title alone.
- Do not queue product-development roles, people-manager roles, or roles the user is ineligible for.
- Use `scripts/runtime/sweep.py` only for approved-company order and active interview
  blocking. It does not scan postings or enforce the freshness rule. There is no agent-imposed
  cooling period.
- Apply sequentially, not in parallel.

## Output

Eligible, nonduplicate ADAS/AD validation candidates with observed job descriptions and the queue
updated in `my_profile/runtime/state.json`.
