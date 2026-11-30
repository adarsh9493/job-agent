---
name: company-research
description: Use when researching or updating the approved company list. Verify automotive business fit, ADAS/AD validation relevance, and official career portals.
---

# Company Research

OpenCode is the only harness; the orchestrator is the primary agent.

**Goal:** maintain a focused, approved list of automotive companies likely to hire for ADAS/AD validation, with verified career-portal URLs and ATS types. The orchestrator owns this step; `job-search` consumes the list. This file writes profile data (`companies.md`), not tracking data.

## Inputs

- `data/profile/profile.json` — work authorization, locations, application constraints.
- `data/profile/companies.md` — existing list; read a company with `python scripts/runtime/companies.py show "<name>"` (cached verdict + stale flag). Never read the file whole.

## Steps

1. Include only automotive OEMs, Tier-1/Tier-2 suppliers, automotive software companies, and on-road autonomous-vehicle companies plausible for ADAS/AD validation. Do not expand into unrelated stretch domains to hit a target count.
2. Tier relevant companies as **dream** / **strong fit** / **backup**; do not keep irrelevant companies just to fill a tier.
3. For each company record: name, tier, automotive business line, **careers URL**, **ATS type** (Workday / Greenhouse / Lever / iCIMS / Taleo / SmartRecruiters / company site), and notes.
4. **Industry classification — mandatory read** (*"always read about a company before you decide if that company follows my automotive-first rule"*, user rule 2026-10-14). Read the company's own About/product pages, customer & partner list, recent news, and a neutral profile (Wikipedia / funding data). Record verdict **+ evidence** in `data/profile/companies.md` → *Industry classification*. Never classify from a JD's wording or a job title. Automotive = OEMs, Tier-1/Tier-2, automotive software, and **on-road** AV; robotics/autonomy counts only when the product is an automotive vehicle. For mixed businesses, judge the business line the role sits in (Redwood Materials: Critical Materials IN, Redwood Energy OUT).
5. Save the tiered table with industry evidence. `companies.md` is the approved search list: present new candidates for approval before adding them, but during `start` use the existing approved list without pausing.

## Rules

- Company career portals only; never LinkedIn / Indeed / Glassdoor.
- Every company gets a classification from a company read (own business + neutral profile), with verdict and evidence recorded — never from a JD or title.
- Verify each careers URL points at a real portal (or the company's own careers site) and note its ATS.
- A company being automotive does not make every role in scope: apply only when the full JD confirms ADAS/AD validation as the primary target.
- No scanner adapter means unsearched; never substitute a broad browser search for a missing adapter.

## Outputs

- `data/profile/companies.md` — approved, tiered, continuously growing list with industry evidence.
