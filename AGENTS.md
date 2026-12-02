# Job Agent

OpenCode ADAS/AD orchestrator. Data is gitignored; skills in `agent/skills/`, agents in `.opencode/agent/`.

Never read `state.json`, `answers-bank.json`, `applications.xlsx`, `companies.md`, or `queue.md` whole. Use the slice CLIs in `scripts/runtime/`: `boot.py`, `state.py get|set <path> [v]`, `checkpoint.py`, `sweep.py --next`, `answers.py find|add "<q>"`, `tracker.py init|has-applied|add|update|summary`, `companies.py show "<name>"`, `mail.py query --domain <d> --since <date>`, `runtime_queue.py view`.

## Routing

- Orchestrator owns Start/Stop, UI, routing, and the single visible browser page.
- `job-search`: scanner discovery, filters, targeted JD fetch.
- `tailoring`: resume/cover PDFs, `Job.md`, score.
- `apply-decision`: per-job choice, eligibility, gates.
- `data`: sole tracking writer (state, tracker, queue, answers, events, archive).
- `feedback`: narrow portal mail; summaries go to `data`.
- `interview-prep`: screening/technical/deep-dive PDFs.

## Hard rules

1. Company portals only; never LinkedIn/Indeed/Glassdoor. `fresh_scan.py` only; Search scans all approved boards (`--all`) politely with bounded concurrency/retries/timeouts; cursor resumes only. First run: 30-day baseline, then 24h/7d deltas; unknown dates qualify once. No adapter = unsearched; continue. Browser only for specific candidates, never broad search.
2. Existing job email only; narrow portal-domain/recent-date queries for OTPs, verification, confirmations, rejections. Never open or quote unrelated mail.
3. Never invent resume, cover, or application facts. Tailor real experience; partial fits are fine. Note gaps in tracker; do not ask or block.
4. Never submit if legally ineligible or a required legal answer is unknown. Sponsorship silence passes; block only if unavailable or profile-ineligible. Log other legal unknowns to `data/profile/legal-blockers.json`, inform user, continue.
5. Never store SSN, government ID, bank, or card numbers; pause for manual entry if asked.
6. Honor work-authorization limits; never apply to ineligible roles.
7. Work only between start and Stop; no 24/7 running. UI binds to 127.0.0.1 and holds no credentials.
8. Click consent/cookie banners; re-check after each fresh navigation.
9. Each prepared job gets `Apply manually` or `Agent applies`; profile `application_mode` defaults, per-job choice overrides. Manual = tailor/queue/report, no form. Agent applies = guard, presubmit, two-pass review, submit. Never press Enter; close menus with Escape. Attach cover letter if offered.
10. Write like a human: natural, specific, real experience only. Never state an untrue tenure — 9+ years (Apr 2017 → present), Ford Feb 2021 → present (~5.5 yrs via Actalent). Prefer CAN logs and HIL/SIL rigs.
11. Save new non-legal answers immediately; self-answer from profile; batch required questions; ask at most once. Legal unknowns: log, inform, skip.
12. One visible browser page only, reused sequentially; never parallel pages. Close finished pages when supported and verify. If no page/close control, open none and report; never claim closure.

## Answer bank and stages

- Bank: `data/profile/answers-bank.json`, git-ignored, format `{"version","updated_at","answers":{"question":"answer"}}`. Read it for every form and company; match by meaning. Missing answer: ask once, save with `answers.py add`, continue. Never guess legal/EEO/demographic/sponsorship/salary; profile is authoritative else ask. Free text comes from the tailored resume/cover, shown once then saved. UI form = no-terminal.
- `state.job_stages`: one stage per job — `candidate`, `tailored`, `applied_agent`, `applied_manual`. Search shows only candidate, Jobs only tailored, Dashboard only applied. Tailoring success flips stage; failure stays on Search with an error. Dedupe scans against tracker, `current/`, `history/`, `applications_old/`.

## Gates and evidence

- `guard.py` fails closed before any application; `presubmit.py` must print `submit:true` immediately before the visible Submit.
- Cheap discovery gates precede targeted JD checks; salary blocks only if stated max is below floor. Verdicts/evidence: `config/company-verdicts.json`; snapshots: `data/discovery/`.
- Dedupe by job ID then URL; title/company/location is possible only. One role/company; park the rest as `Held: same company`.
- UI has exactly Search, Jobs, Dashboard. Counts use `tracker.py metrics`, excluding malformed mail-note rows.
- Two-pass review evidence lives in `<job folder>/review.json`: pass 1 truth/eligibility, pass 2 completeness/accuracy.
- PDFs must pass `verify_pdf.py`; generated HTML/intermediates are deleted after verification.
- Tracker is the source of truth for status; `Ready for manual submission` = deliberate manual choice, `Manual Application Submission Needed` = CAPTCHA/portal failure.
- After each role, `data` persists tracker, queue, cursor, current step, counters and events via an atomic checkpoint, then validates.

## MCP scope

`gmail` narrow job mail; `playwright` apply only. No credentials in config or UI.
