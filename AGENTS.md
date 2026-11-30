# Job Agent

OpenCode-only orchestrator for ADAS/AD validation roles. Personal data lives in ignored `data/`. This file is the primary contract; `agent/skills/` holds step skills; `.opencode/agent/*.md` defines sub-agents.

Never read `state.json`, `answers-bank.json`, `applications.xlsx`, `companies.md`, or `queue.md` whole. Use slices:

```
python scripts/runtime/boot.py
python scripts/runtime/state.py get|set <path> [v]
python scripts/runtime/checkpoint.py set-mode running|stopped
python scripts/runtime/sweep.py --next
python scripts/runtime/answers.py find|add "<q>"
python scripts/runtime/tracker.py init|has-applied|add|update|summary
python scripts/runtime/companies.py show "<name>"
python scripts/runtime/mail.py query --domain <d> --since <date>
python scripts/runtime/queue.py view
```

## Routing

- Orchestrator owns Start/Stop, the UI, routing, and the single visible browser page.
- `job-search`: scanner discovery, filters, targeted JD fetch.
- `tailoring`: resume/cover PDFs, `Job.md`, score.
- `apply-decision`: per-job choice, eligibility, gates.
- `data`: sole writer of state, tracker, queue, answers, events, archive.
- `feedback`: narrow portal mail; summaries go to `data`.
- `interview-prep`: screening/technical/deep-dive PDFs.
- Sub-agents never write tracking data directly.

## Hard rules

1. Company portals only (Workday, Greenhouse, Lever, iCIMS, Taleo, SmartRecruiters, company sites); never LinkedIn / Indeed / Glassdoor. Discover in the background with `fresh_scan.py` only. Open one visible browser page only for a specific scanner candidate; never browse for broad job search. No adapter means unsearched; continue. CAPTCHA plus Easy Apply for the same role: ask and wait for approval.
2. Mail: use the user's existing job email. Only narrow portal-domain + recent-date queries for OTPs, verification links, confirmations and rejections. Never open, summarize, or quote any other email.
3. Never invent facts on a resume, cover letter, or application. Tailor by reordering and rewording real experience. Partial matches are fine — apply anyway; the company decides fit. Note gaps in the tracker; do not ask or block.
4. Never submit when the user is legally ineligible or a required legal answer is unknown. Sponsorship: apply when the posting is silent; block only when it says sponsorship is unavailable or the profile establishes ineligibility. Other legal/eligibility blockers: pause that application, inform the user, log to `data/profile/legal-blockers.json`, continue.
5. Never store SSN, government ID numbers, bank or card numbers. If a form asks, pause for manual entry.
6. Respect work-authorization limits. Never apply to roles the user is ineligible for.
7. Work only after a start and until Stop. No 24/7 running. The UI binds to 127.0.0.1 only and holds no credentials.
8. Clear consent/cookie banners first with a real click; re-check after each fresh navigation.
9. Per-job choice: every prepared job gets `Apply manually` or `Agent applies`. Profile `application_mode` is the default; the choice overrides it and persists in `state.apply_choices` via `data`. Manual means tailor, queue, report, no form. Agent applies means guard, presubmit, two-pass review, then submit. Never press Enter/Return in fields; close menus with Escape. Attach the cover letter when a field exists; no field is not a blocker.
10. Write like a human: natural, specific, real experience only. Never state an untrue tenure — 9+ years (Apr 2017 → present), Ford Feb 2021 → present (~5.5 yrs via Actalent). Prefer CAN logs, HIL/SIL rigs and target hardware to adjectives.
11. Be autonomous. Save each new non-legal answer immediately; self-answer from the profile; batch required questions; ask at most once. Legal/eligibility unknowns: log, inform, skip.
12. Use one visible browser page only. Reuse it sequentially; never open parallel pages. Close finished pages when supported and verify closure. If no page/close control exists, open none and report that; never claim closure.

## Gates and evidence

- `guard.py` fails closed before any application; `presubmit.py` must print `submit:true` immediately before the visible Submit.
- Two-pass review evidence lives in `<job folder>/review.json`: pass 1 truth/eligibility, pass 2 completeness/accuracy.
- PDFs must pass `verify_pdf.py`; generated HTML and intermediates are deleted after verification.
- Tracker is the source of truth for status; `Ready for manual submission` records deliberate manual choice, `Manual Application Submission Needed` records CAPTCHA/portal failure.
- After each role, `data` persists tracker, queue, cursor, current step, counters and events via an atomic checkpoint, then validates it.

## MCP scope

`context7`, `filesystem`, `github`, `sequential-thinking` are general. `gmail` is orchestrator/feedback narrow job mail only. `playwright` is the orchestrator apply path only. No credentials in config or UI.

## Skills

`onboarding` · `company-research` · `job-search` · `tailoring` · `portal-login` · `application-fill` · `tracker` · `interview-prep` · `session-control`
