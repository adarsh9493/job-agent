---
name: application-fill
description: Use when the per-job choice is Agent applies. Fill one company-portal form in the single visible page, review twice, and submit autonomously through the gates.
---

# Application Fill

OpenCode is the only harness; the orchestrator is the primary agent.

**Runs only when the per-job choice is `Agent applies`** (`state.apply_choices`, recorded by `apply-decision` through `data`). `Apply manually` never enters a form. The orchestrator owns the one visible browser page; `apply-decision` supplies the gate result; `data` performs every tracking write.

## Inputs

- Job folder documents from `tailoring`: `Job.md`, resume PDF, cover letter PDF.
- `data/profile/profile.json`; find saved answers with `python scripts/runtime/answers.py find "<q>"`.
- `data/vault/credentials.txt` through `portal-login` if a login is needed.

## Steps

1. **Guard first:** `python scripts/runtime/guard.py --company "<co>" --title "<title>" --job-id <id> --url <url> --folder <job-folder>`. On `ok:false`, report the reason to `data`, skip the role, continue. Exclusions and legal gates are mode-independent and fail closed.
2. Reuse the authenticated session and **navigate the same page** — never open parallel pages. Clear the consent/cookie banner with a real click on first load and re-check after every fresh navigation.
3. Fill from `profile.json` and the answers bank. Never guess a required field and never invent facts. Save every new non-legal answer immediately with `python scripts/runtime/answers.py add "<q>" "<a>"` (via `data`). Legal/eligibility unknowns: log to `data/profile/legal-blockers.json` through `data`, inform the user, skip this role, continue. Sponsorship: posting silent → apply; explicitly unavailable or proven ineligible → block. Never enter SSN, government ID, bank, or card numbers — pause for manual entry.
4. In agent flows **never press Enter/Return inside a form field** (Greenhouse react-selects can submit mid-fill); close menus with Escape.
5. Always attach the resume. Attach the cover letter whenever the portal offers a field; a missing field is not a blocker — record it. Verify the **visible attachment filename text**, not `.files.length`.
6. CAPTCHA → `reference/captcha.md` (never bypass; ask the user if Easy Apply exists for the same role). Portal quirks → `reference/portals.md`; Workday → `reference/workday.md`; file hygiene → `reference/documents.md`.
7. **Two-pass review** → `reference/review-checklist.md`. Save `<job folder>/review.json`: pass 1 truth/eligibility, pass 2 completeness/accuracy. Submit autonomously only when both passes are clean — no per-application approval.
8. **Immediately before Submit:** `python scripts/runtime/presubmit.py --company "<co>" --title "<title>" --job-id <id> --url <url> --folder <job-folder> --match <0-100>`. The orchestrator clicks the visible Submit button only if it prints `"submit":true`.
9. Save `confirmation_screenshot.png`, run `python scripts/runtime/archive.py` once, and ask `data` to update the tracker. Close the finished page when a close control exists and verify closure; otherwise reuse it and report at stop. `feedback` checks narrow portal-domain mail; its summaries go to `data`.

## Never

- Submit with an unknown legal/eligibility answer or an ineligible role.
- Store SSN, government ID, bank, or card numbers; pause for manual entry.
- Fall back to LinkedIn / Indeed / Glassdoor; company portals only.
- Press Enter/Return in a field, open parallel pages, or claim a page was closed without verifying it.
- Bypass a CAPTCHA or switch boards without approval.

## Outputs

- Submitted application, confirmation screenshot, `review.json`; answers bank and tracker updated by `data`; folder archived to `history/`.
