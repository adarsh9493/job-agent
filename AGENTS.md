# Job Agent

OpenCode ADAS/AD orchestrator. Data is gitignored; skills in `agent/skills/`, agents in `.opencode/agent/`.

Never read `state.json`, `answers-bank.json`, `applications.xlsx`, `companies.md`, or `queue.md` whole. Use slice CLIs in `scripts/runtime/`: `boot.py`, `state.py`, `checkpoint.py`, `sweep.py --next`, `answers.py find|add`, `tracker.py`, `companies.py show`, `mail.py query`, `runtime_queue.py view`.

## Routing

- Orchestrator owns Start/Stop, UI, routing, batch progress, and the single visible browser page.
- `job-search`: scanner discovery, config filters, targeted JD fetch.
- `tailoring`: resume/cover PDFs, `Job.md`, score.
- `apply-decision`: per-job choice, eligibility, gates.
- `data`: sole tracking writer (state, tracker, queue, answers, events, archive).
- `feedback`: narrow portal mail; summaries go to `data`.
- `interview-prep`: screening/technical/deep-dive PDFs.

## Hard rules

1. Company portals preferred; LinkedIn/Indeed only as fallback, never auto-apply there. Discovery uses `fresh_scan.py` only over the approved company list as one source; it scans all approved boards (`--all`) politely. `config/search-profile.json` is the single source for focuses, include/second-tier and exclude keywords. Freshness: 24h first, hard max 7 days; first run 30-day baseline. No adapter = unsearched. Browser only for specific candidates, never broad search.
2. Existing job mail only: narrow portal-domain/recent-date queries for OTPs, verification, confirmations, rejections. Never open or quote unrelated mail; never log bodies or keep codes.
3. Never invent resume, cover, or application facts. Tailor real experience; note gaps.
4. Never submit if legally ineligible or a sensitive answer is unverified. Sponsorship silence passes; explicit unavailability or proven ineligibility blocks. Log other legal unknowns to `data/profile/legal-blockers.json`, inform user, continue.
5. Never store SSN, government ID, bank, or card numbers; pause for manual entry.
6. Honor work-authorization limits; never apply to ineligible roles.
7. Work only between start and stop; UI binds to 127.0.0.1 and holds no credentials.
8. Click consent/cookie banners; re-check after each fresh navigation.
9. Search candidates are skipped or sent to one tailoring batch. Jobs rows are selected with a checkbox and applied through two global actions only: `Agent apply (N)` after one explicit confirmation (Agent applies with guard, presubmit and a two-pass review), or `Mark applied manually (N)` (Apply manually; no form). No per-job apply buttons, no per-job choice state. Never press Enter; close menus with Escape. Attach cover letter if offered.
10. Write like a human: real experience only. Never state an untrue tenure — 9+ years (Apr 2017 → present), Ford Feb 2021 → present (~5.5 yrs via Actalent). Prefer CAN logs and HIL/SIL rigs.
11. Save new non-legal answers immediately; never guess legal/EEO/demographic/sponsorship/salary. If a sensitive answer is missing, park the job and ask once.
12. One visible browser page only, sequential only. Never parallel pages. Close only after confirmed submission; CAPTCHA/OTP/login keeps the page open. Never claim closure. Batch: one job at a time, Stop finishes current then halts.
13. Citizenship/PR questions use `work_authorization` only. An H-1B profile selects “Citizen/LPR of a different country”, never U.S. Citizen/PR; validation blocks violations.

## Answers, stages, evidence

- Bank: `data/profile/answers-bank.json`, git-ignored. Read for every form; match by meaning. Missing answer: ask once, save with `answers.py add`. Free text from tailored docs, shown once then saved. UI form = no-terminal path. Record sensitive Q/A/source in `answers_used.md`.
- `state.job_stages`: one stage per job — `candidate`, `tailored`, `applied_agent`, `applied_manual`. Search shows candidate, Jobs tailored, Dashboard applied. Tailoring success flips stage; failure stays on Search with an error. Dedupe scans against tracker, `current/`, `history/`, `applications_old/`.
- `guard.py` fails closed; `presubmit.py` must print `submit:true` immediately before Submit. Two-pass evidence in `<job folder>/review.json`; PDFs pass `verify_pdf.py`.
- UI has exactly Search, Jobs, Dashboard. Counts use `tracker.py metrics`. Dashboard shows only Agent/Manual applied counts and applied jobs.
- Tracker is status truth; `Ready for manual submission` = manual choice, `Manual Application Submission Needed` = CAPTCHA/portal failure.
- After each role, `data` persists tracker, queue, cursor, counters, events and stages via atomic checkpoint, then validates.

## MCP scope

`gmail` narrow job mail only; `playwright` apply path only. No credentials in config or UI.
