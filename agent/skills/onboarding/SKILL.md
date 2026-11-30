---
name: onboarding
description: Use on first run or when profile gaps appear. Read the master resume, collect profile and eligibility details in small batches, and store them in data/profile.
---

# Onboarding

OpenCode is the only harness; the orchestrator is the primary agent.

**Goal:** collect once everything needed to search, filter, and fill applications. Ask follow-ups only for gaps; never re-ask something already stored in `data/profile/`. The orchestrator collects the answers; the `data` sub-agent writes `profile.json` and the answers bank through narrow CLIs.

## Inputs

- `data/master/` — master resume and master cover letter (ask the user to add them if missing).
- `data/profile/profile.json`, `data/profile/answers-bank.json` — existing answers, if any; query with `python scripts/runtime/answers.py find "<q>"`.
- Hard rules in `AGENTS.md` (work authorization, no sensitive data).

## Steps

1. **Read `data/master/` first.** If empty, ask the user to drop in the master resume (and cover letter) before continuing. Extract name, contact, education, employment history, and skills. The master resume is the only source of truth for tailoring.
2. Ask in **small batches**, waiting for answers between batches:
   - **Work authorization** — citizen / green card / visa type, expiry, sponsorship now or later. Drives eligibility: drop "no sponsorship", "citizens only", and clearance roles when ineligible.
   - **Targets** — titles, seniority, automotive companies, and the default `application_mode` (`Apply manually` or `Agent applies`). Scope stays ADAS/AD validation only; every prepared job later gets an explicit per-job choice that overrides this default.
   - **Logistics** — locations, remote / hybrid / onsite, relocation, salary floor, notice period, start date, exclusions.
   - **Application basics** — legal name, phone, job email, full address, LinkedIn/portfolio, education, employment details, references, "how did you hear" answer.
   - **EEO / demographics** — including "decline to answer" as an option.
   - **Cover letter** — tone and any words or claims to avoid.
3. Ask `data` to write structured answers to `data/profile/profile.json` and the question → answer map to `data/profile/answers-bank.json`. Never guess a legal answer; an unknown block is logged and that role is skipped, not guessed.
4. **Summarize the whole profile back for confirmation** before continuing. Fix anything wrong.

## Rules

- Never store SSN, government ID numbers, bank or card numbers (`AGENTS.md` rule 5).
- Keep batches small; one topic at a time so answers stay clean.
- If the master resume is missing, do not invent one — ask.
- Never invent experience, tools, or tenure; 9+ years total (Apr 2017 → present), Ford Feb 2021 → present (~5.5 years via Actalent).

## Outputs

- `data/profile/profile.json` and `data/profile/answers-bank.json`, populated and confirmed by the user.
