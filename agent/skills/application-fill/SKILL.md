---
name: application-fill
description: Use when the per-job choice is Agent applies. Fill one company-portal form in the single visible page, review twice, and submit autonomously through the gates.
---

# Application Fill

OpenCode is the only harness; the orchestrator is the primary agent.

**Runs only when the per-job choice is `Agent applies`** (`state.apply_choices`, recorded by `apply-decision` through `data`). `Apply manually` never enters a form. The orchestrator owns the one visible browser page; `apply-decision` supplies the gate result; `data` performs every tracking write.

## Inputs

- Job folder documents from `tailoring`: `Job.md`, resume PDF, cover letter PDF.
- `data/profile/profile.json`; the existing git-ignored answer bank at `data/profile/answers-bank.json` (`{"version","updated_at","answers":{"question":"answer"}}`). Never rebuild it. Find saved answers with `python scripts/runtime/answers.py find "<q>"`; the UI applies the same meaning-based lookup.
- `data/vault/credentials.txt` through `portal-login` if a login is needed.

## Steps

1. **Guard first:** `python scripts/runtime/guard.py --company "<co>" --title "<title>" --job-id <id> --url <url> --folder <job-folder>`. On `ok:false`, report the reason to `data`, skip the role, continue. Exclusions and legal gates are mode-independent and fail closed.
2. Reuse the authenticated session and **navigate the same page** — never open parallel pages. Clear the consent/cookie banner with a real click on first load and re-check after every fresh navigation.
3. Fill from `profile.json` and the existing answers bank for **every** company and position. Match questions by meaning, including long portal labels that contain a shorter bank question; never require exact wording. Citizenship/PR questions use `work_authorization` only: an H-1B profile must select “Citizen/LPR of a different country” and never “U.S. Citizen or Legal Permanent Resident”; validation blocks the latter. Never guess a required field and never invent facts. If a question has no bank/profile answer, ask the user once, then save it immediately with `python scripts/runtime/answers.py add "<q>" "<a>"` (via `data`). Never guess legal, EEO, demographic, sponsorship, or salary answers; profile values are authoritative, otherwise ask. Free-text answers must come from the tailored resume/cover letter, be shown once for approval, and then be reused as the saved bank answer. The UI needs-attention form is the no-terminal path: it saves the answer and retries. Legal/eligibility unknowns: log to `data/profile/legal-blockers.json` through `data`, inform the user, skip this role, continue. Sponsorship: posting silent → apply; explicitly unavailable or proven ineligible → block. Never enter SSN, government ID, bank, or card numbers — pause for manual entry.
4. In agent flows **never press Enter/Return inside a form field** (Greenhouse react-selects can submit mid-fill); close menus with Escape.
5. Always attach the resume. Attach the cover letter whenever the portal offers a field; a missing field is not a blocker — record it. Verify the **visible attachment filename text**, not `.files.length`.
6. CAPTCHA → `reference/captcha.md` (never bypass; ask the user if Easy Apply exists for the same role). Portal quirks → `reference/portals.md`; Workday → `reference/workday.md`; file hygiene → `reference/documents.md`.
7. **Two-pass review** → `reference/review-checklist.md`. Verify every filled field against the answer bank/profile, every required field is non-empty, attachments match the tailored resume/cover, and no portal errors remain. Save `<job folder>/review.json`: pass 1 truth/eligibility, pass 2 completeness/accuracy. Re-check twice; fix and re-check. Submit automatically only when both passes are clean — no per-application approval. If unfixable, stop and report instead of submitting.
8. **Immediately before Submit:** `python scripts/runtime/presubmit.py --company "<co>" --title "<title>" --job-id <id> --url <url> --folder <job-folder> --match <0-100>`. The orchestrator clicks the visible Submit button only if it prints `"submit":true`.
9. Save `confirmation_screenshot.png`, run `python scripts/runtime/archive.py` once, and ask `data` to update the tracker. The job stage moves from `tailored` to `applied_agent`; it leaves Jobs and appears on the Dashboard. Close the finished page when a close control exists and verify closure; otherwise reuse it and report at stop. `feedback` checks narrow portal-domain mail; its summaries go to `data`.

## Never

- Submit with an unknown legal/eligibility answer or an ineligible role.
- Store SSN, government ID, bank, or card numbers; pause for manual entry.
- Fall back to LinkedIn / Indeed / Glassdoor; company portals only.
- Press Enter/Return in a field, open parallel pages, or claim a page was closed without verifying it.
- Bypass a CAPTCHA or switch boards without approval.

## Outputs

- Submitted application, confirmation screenshot, `review.json`; answers bank and tracker updated by `data`; folder archived to `history/`.
