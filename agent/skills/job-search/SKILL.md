---
name: job-search
description: Use when searching approved company career portals for fresh ADAS/AD validation roles. Discover with the scanner, vet candidates, and hand them to the orchestrator.
---

# Job Search

OpenCode is the only harness; the orchestrator is the primary agent. This step runs in the `job-search` sub-agent. It follows `AGENTS.md` and defines no separate search policy. The orchestrator routes vetted candidates to `apply-decision`; `data` owns the queue and every tracking write.

## Inputs

- `data/profile/companies.md` — approved companies, career URLs, ATS types, industry evidence; read one with `python scripts/runtime/companies.py show "<name>"`.
- `data/profile/profile.json` — work authorization, locations, exclusions, salary floor.
- `data/tracker/applications.xlsx` — dedupe with `python scripts/runtime/tracker.py has-applied`; never read the sheet whole.
- `data/profile/prior-applications.md` — compare company + title + location.
- State and cursor via `python scripts/runtime/state.py`, `python scripts/runtime/runtime_queue.py view`, `python scripts/runtime/sweep.py --next`.
- `brief.focus` — session search focus saved by the dashboard. Pass it as `--focus` to `scripts/scan/fresh_scan.py`; default `ivi`.

Full filters (automotive-first, role function, strict ADAS/AD lock, freshness, sweep): `reference/filters.md`. Apply them exactly.

## Candidate contract

Every candidate returned to the orchestrator carries: `company`, `title`, `location`, `posted`, `url`, `board_type`, `job_id`, `jd_url`, `provenance`. Missing fields mean the candidate is not ready to prepare.

## Workflow

1. Load profile, tracker, prior applications, and state once for the sweep; reuse them between companies. Re-grade `data/applications/current/` against the strict ADAS/AD rule; remove only out-of-scope generated drafts.
2. Walk the approved company list from the saved rotating cursor. Classify mixed-business companies by business line from the company's own sources before searching; record verdict + evidence through the orchestrator into `companies.md`.
3. **Discover in the background with `scripts/scan/fresh_scan.py` only.** Pass the saved `--focus` (`ivi`, `test`, `adas`, `autonomy`, `hil`) so an occasional targeted search sees only that slice. Never browse for broad job search; company portals preferred (Workday, Greenhouse, Lever, iCIMS, Taleo, SmartRecruiters, company sites); LinkedIn/Indeed are fallback only with approval and are never auto-applied. If a company has no scanner adapter or scanning fails, mark it unsearched and continue — unsupported companies remain unsearched for this run; no substitute channel.
4. **Targeted JD fetch only:** use `scripts/scan/fetch_jd.py` for a specific scanner candidate. If unavailable, request the orchestrator's single visible browser page for that one role, clear the consent banner with a real click, and inspect the complete official JD. Never open parallel pages.
5. The primary validation target must be ADAS/AD/autonomy; a relevant title or automotive employer is not enough. Reject EV/powertrain, production quality, generic SDET/QA, and non-automotive robotics. Automotive IVI/HMI validation is allowed only when the session focus is `ivi`; generic infotainment software or audio QA stays out.
6. Prefer postings from the last **24 hours**; use up to **7 days** only when fresher results are exhausted. Never queue unknown or older dates.
7. **Before any JD review**, drop every company in `profile.json` → `exclusions.companies` or `exclusions.manual_apply_companies` (the current employer is listed — never tailor, auto-apply, or open its form). Check work authorization, sponsorship, location, salary floor, manager status, and ATS limits. Sponsorship silent = apply; explicitly unavailable or proven ineligible = block. Unknown legal answers are logged through `data`, that role is skipped, and the sweep continues. Exclusion and legal gates are mode-independent and fail closed.
8. Dedupe against tracker, prior applications, and current/history folders using company, job ID, URL, and title + location; verify possible duplicates before queueing.
9. Queue at most one role per company per round, in list order; pick the freshest eligible role, then best match. No agent-imposed cooling period or cap — only company-stated limits and active interview blocks.
10. Save the observed JD as `Job.md` in the job folder (`job-description.md` is a legacy alias only — never produce one). Ask `data` to update the queue; report candidates with the contract above.

## Rules

- Apply sequentially, never in parallel. A scanner hit is not industry, ADAS/AD, eligibility, or duplicate approval.
- `sweep.py` only supplies company order and interview blocking; it does not scan postings or enforce freshness.
- Never write state, tracker, queue, or answers directly — request `data`.

## Output

Vetted, nonduplicate candidates with the full contract, `Job.md` evidence, and a queue updated by `data`.
