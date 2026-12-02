# Morning report — overnight overhaul

Branch: `overnight-overhaul` (not merged).
Baseline commit: `8512d48` (current-state checkpoint). Work commits: `8f54068` (code/tests/docs), `66c5ae5` (report), `a6cca1b` (final build marker); the latest report commit is HEAD.

## a) Status

| Part | Status | One line |
|---|---|---|
| 1. Agent apply + Tailor | Done / Torc submitted, Scout audited | Apply route/retry fixed, failures logged/visible, tailoring runs end to end; Torc dry run passed twice and was later submitted from the UI; Scout was already submitted and is audited below. |
| 2. Strict accuracy + answer bank | Done / audited | Bank is used by meaning; sensitive answers require stored sources; citizenship/employer guards block wrong answers; per-job `answers_used.md`; audit findings below. |
| 3. Keyword scan | Partly done / verdict: hybrid | Kept approved company boards as the discovery source and replaced role filtering with `config/search-profile.json` focuses/includes/second-tier/excludes and match reasons. No any-company crawler was added. |
| 4. One job one screen + batch | Done / batch partly tested | Stage field drives all screens; batch button/progress/Stop on the Jobs page; orchestration unit-tested with 2 jobs, real 2–3-job dry-run not run (safety/time). |
| 5. Email verification code | Done / real code domain fixed | The code email arrives from `greenhouse-mail.io`, not `greenhouse.io`; both Scout and Torc code emails are now found by the narrow lookup (unit-tested). Persistent Chrome profile, OTP detection, resend once and code entry remain. |
| 6. Dashboard | Done | Left sidebar; Dashboard only Agent/Manual counts and applied-jobs list. |

## b) Scan verdict and reasoning

Verdict: **do not replace the scan with an any-company search crawler; keep the approved company portals as the discovery source and move all role filtering into one keyword profile.**

Reasons:

- The existing scanner already has working adapters (Greenhouse, Lever, Ashby, Workday, SmartRecruiters, successfactors, custom APIs) with polite host waits, retries, timeouts and coverage accounting.
- “Any company” discovery would need an aggregator/search API or search-engine scraping. That adds CAPTCHA/ToS/risk, unstable result pages and a second dedupe layer, while the user’s rule still prefers company career portals.
- The unwanted roles were primarily a **filtering/config** problem, not a source problem. The new profile excludes powertrain, battery, charging, engine, transmission, chassis, body, manufacturing, mechanical, calibration-only, architect and pure development roles before showing candidates.
- Company-list scanning is cheaper and auditable per run; UI now reads the same config and shows a short match reason.

Implemented: `config/search-profile.json`, `scripts/scan/search_profile.py`, config-driven focus options, excludes, match score/reason, new Search dropdown loaded from `/api/search/profile`. Real board probes returned 0 current candidates for the tested focus options (Torc/Waymo/Aurora/Zoox/Nuro/Gatik inventory is stale or has no target titles); no powertrain/battery role appeared. Sample filter checks: ADAS validation in, HIL in, powertrain/battery excluded.

## c) Agent structure

- Orchestrator: owns Start/Stop, UI, routing, single browser page, batch progress and Stop.
- `job-search`: scanner/config filters, targeted JD fetch, automotive/software-validation scope.
- `tailoring`: resume/cover PDFs, `Job.md`, score, stage flip to tailored.
- `apply-decision`: eligibility, per-job choice, gate result.
- `data`: sole tracking writer; stage, batch progress, tracker, answers, archive.
- `feedback`: narrow portal mail; summaries to data.
- `interview-prep`: screening/technical/deep-dive packs.
- Application-fill skill: bank matching, citizenship/sensitive-answer guards, two-pass validation, OTP/persistent page, answers_used log.

## d) Audit findings

- **Scout Motors 5301121007** (already submitted, tracker row 117):
  - Question: “Do you currently work for Scout Motors?”
  - Likely submitted answer: **Yes** (pre-fix bank matching returned Yes).
  - Correct stored answer: **No** (profile employers: Ford/Actalent, Danlaw, Pi-Square).
  - Exact submitted payload is not stored; treat as unverified/wrong. Recommendation: contact Scout or withdraw/correct.
- **Citizenship:** stored profile is H-1B, India citizen, requires sponsorship. No U.S.-citizen claim is stored. Scout’s form has no citizenship question. Torc’s citizenship group is dry-run filled with “Citizen/LPR of a different country”, U.S. box unchecked, country India; Torc was not submitted.
- **Conflicting/outdated bank entries:** scanned all sensitive bank entries (work authorization, sponsorship, citizenship, salary, relocation). No positive U.S.-citizen/green-card entry exists. Authorization=Yes, sponsorship=Yes, India citizen by birth, salary $120,000, relocation Yes are consistent with profile. No edit was made.
- Other historical submissions have no stored form snapshots; they cannot be re-audited without the portal application data.

## e) Removed / changed

- Removed old Search focus options (IVI, Test, ADAS, Autonomous driving, HIL) from the UI; options now come from `config/search-profile.json`.
- Removed Dashboard filters/search/sort/ready/skipped tiles and extra drawers; left sidebar replaces top nav.
- Renamed `scripts/runtime/queue.py` → `runtime_queue.py` to stop shadowing Python’s stdlib `queue` (fixed screenshot failures).
- Did **not** delete old scan code or company list; they remain the source while the new filter config is verified.
- Added dry-run artifacts (`dry_run.md`, `dry_run_screenshot.png`, `answers_used.md`) inside the job folder; these are operational evidence, not generated documents.

## f) Dry-run evidence

- Torc Robotics dry run:
  - `data/applications/history/TorcRobotics_8945038002/dry_run.md`
  - `data/applications/history/TorcRobotics_8945038002/dry_run_screenshot.png`
  - `data/applications/history/TorcRobotics_8945038002/answers_used.md`
  - Result: form filled, two validation passes, presubmit `submit:true`, final Submit not clicked.
- Fake-portal end-to-end submit/OTP tests:
  - `tests/test_ui_playwright.py` (UI click, cards, dashboard)
  - temporary fake portal tests run during development: submit confirmation and OTP entry passed.
- Unit/integration: `182` tests pass, including stage transitions, batch orchestration, answer matching, citizenship/employer guards, and Playwright UI tests.
- Real Scout form validation after fix: `Do you currently work for Scout Motors? => No`; no missing fields. Scout was not re-submitted.

## g) NEEDS_MY_INPUT

See `NEEDS_MY_INPUT.md`. Summary:

1. Scout submitted with likely “currently work at Scout = Yes” — recommend contacting Scout/withdrawing.
2. Torc was submitted from the UI after the report was written (tracker row 118); its `answers_used.md` shows non-US citizenship and the correct authorization/sponsorship answers. Review the confirmation screenshot if desired.
3. If a U.S.-citizen claim appeared on another portal, provide the company/page so that specific form can be audited.

## h) Known issues

- Real post-submit OTP: the missing `greenhouse-mail.io` sender domain was found and fixed; `_code_from_mail` now finds the Scout and Torc security emails. The Torc submission before this fix was completed after the code screen was handled in the browser.
- Batch was unit-tested with two jobs; a real 2–3-job dry-run was not run because it would create multiple portal sessions and needs review time.
- Any-company keyword discovery is not implemented; the approved company list remains the source.
- Historical application forms have no stored snapshots, so the audit is limited to Scout/Torc evidence and the answer bank.

## i) Run / rollback / first tests

Run: double-click `start-ui.cmd` (or `.venv\Scripts\python.exe scripts/ui/server.py`), open `http://127.0.0.1:8765/`.

Rollback: `git checkout overnight-overhaul`; baseline `8512d48`, then the work commits at the end of `git log --oneline`. Main branch untouched.

Test first:

1. Search: confirm the six config focuses and batch button; run one scan and check match reasons/exclusions.
2. Torc: press `AGENT APPLY` with a dry-run environment or review the existing dry-run screenshot before allowing a real submit.
3. Jobs/Dashboard: confirm a tailored job leaves Search, a submitted job leaves Jobs, and Dashboard Agent/Manual counts and list update.
