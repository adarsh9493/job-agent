---
name: tracker
description: Use when updating or reporting application status. The data agent maintains the Excel tracker; feedback supplies narrow portal-mail response summaries.
---

# Tracker

OpenCode is the only harness; the orchestrator is the primary agent.

**Goal:** single source of truth for what was applied to, its status, and responses. The `data` sub-agent is the **only** writer of the tracker, state, queue, answers, events, and archive. `feedback` checks narrow portal-domain mail and sends summaries to `data`; no other agent writes them directly.

## File

`data/tracker/applications.xlsx` — sheets `Applications` and `Legend`. Initialize a fresh clone with `python scripts/runtime/tracker.py init` (non-overwriting). Never read the workbook whole.

## Columns (exactly these 12, in order)

| Col | Header |
| --- | --- |
| A | Date Applied |
| B | Company |
| C | Job Title |
| D | Job ID |
| E | Job URL |
| F | Location |
| G | Posted Date |
| H | Fit Score |
| I | Portal/ATS |
| J | **Status** |
| K | Notes |
| L | **Match %** |

`Fit Score` (H) is a separate profile-fit field; the tailoring score goes in `Match %` (L). No account email, resume/cover path, follow-up date, or response column — responses fold into `Status`. Notes (K): wrap text, top-align, no fixed row height, width ~60.

## Status values and colors (column J)

Fill J and set the font color; keep `Legend` in sync.

| Status | Fill | Font | Bold |
| --- | --- | --- | --- |
| Applied | `C6EFCE` | `006100` | no |
| Interview | `BDD7EE` | `1F4E78` | no |
| Offer | `92D050` | `FFFFFF` | yes |
| Rejected | `FFC7CE` | `9C0006` | no |
| Failed | `C00000` | `FFFFFF` | yes |
| Skipped | `D9D9D9` | `3F3F3F` | no |
| Ready for manual submission | `FFF2CC` | `7F6000` | no |
| Manual Application Submission Needed | `FFEB9C` | `9C6500` | no |

`Ready for manual submission` = deliberate per-job `Apply manually` choice (tailored, queued, reported; no form entered). `Manual Application Submission Needed` = CAPTCHA or portal failure in an `Agent applies` flow. Keep a list data-validation dropdown on `J2:J1000` restricted to these values.

## Steps

1. **Read before every search** via `tracker.py has-applied`; match Company + Job ID / URL / Title+Location.
2. **Update after every application** — one row per job. `data` writes the status, notes, and final score and then persists an atomic checkpoint.
3. **Feedback loop:** check narrow mail (`python scripts/runtime/mail.py query --domain <d> --since <date>`) at session start, after every application, and at least every 15–20 minutes while running. Use one portal sender domain + recent since-date; read only application responses, OTPs, verification links, and confirmations from portals in use — never open or quote any other email. If a full-INBOX search times out, use the read-only one-domain slice `python scripts/runtime/mail_read.py --domain <d> --since <date> [--uid <u> --body]`. Fold `Interview` / `Offer` / `Rejected` into `Status` immediately, add a dated `Notes` line, and report at the next check-in.
4. On every **start** and **stop** show a short summary: new responses (interviews and offers first), follow-ups due, totals applied / queued / manual / blocked / skipped. Never send email unless the user explicitly asks.

## Rules

- **Source of truth for "applied" is the job folder confirmation screenshot** (`confirmation_screenshot.png`), not the row count; reconcile against `data/applications/` at start and stop.
- Read and write only through `python scripts/runtime/tracker.py` (`has-applied`, `add`, `update`, `summary`). Never load the whole workbook into the conversation.
- **Follow-up due** = `Date Applied` + 7 days while `Status` = `Applied` (compute it, never store it).
- Pre-existing applications are normal rows with a dated `Notes` marker; they still block duplicates.
- Write the final resume-PDF match score to column L, never in place of Fit Score H.

## Outputs

- Up-to-date `applications.xlsx` in the exact schema above; start/stop summaries with folded responses.
