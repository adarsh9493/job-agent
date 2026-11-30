---
name: session-control
description: Use when the user says start, stop, resume, or I found a job. Control the supported job-application workflow using persisted state.
---

# Session Control

OpenCode is the only harness. The orchestrator is the primary agent: it owns Start/Stop, routing, the UI, and the single visible browser page. This skill follows `AGENTS.md`; it defines no parallel runner. `job-search`, `tailoring`, `apply-decision`, `data`, `feedback`, and `interview-prep` work as sub-agents; only `data` writes tracking data. Work happens only after start and until stop.

## start

1. Run `python scripts/runtime/boot.py` and read the briefing. If `lock` is `held:*`, another run is active — stop and report. If `data/state/state.json` is missing, run `python scripts/runtime/checkpoint.py init`; otherwise run `python scripts/runtime/migrate_state.py --apply` (idempotent; sibling backup), then `python scripts/runtime/checkpoint.py validate`; never proceed with malformed state.
2. Run `python scripts/runtime/tracker.py init` (safe, non-overwriting), read `python scripts/runtime/tracker.py summary`, pending legal blockers, the approved company list, folder evidence, and the rotating sweep cursor. Complete onboarding when needed. Reconcile conflicts and initialize both cursor fields from the approved list before setting a non-empty cursor. Then run `python scripts/runtime/checkpoint.py set-mode running`.
3. Before browser work, keep to one visible browser page; reuse it sequentially and close any finished page when controls support closure (`AGENTS.md` rule 12). Clear consent banners with a real click; re-check after each fresh navigation.
4. Have `feedback` check new application responses with narrow mail queries (portal domain + recent since-date) and send summaries to `data`.
5. Re-grade current job folders against the strict ADAS/AD validation rule; remove only out-of-scope generated drafts.
6. Run the company round-robin in `companies.md` order using `fresh_scan.py` as the only automated scanner. Verify company, targeted full JD, freshness, eligibility, and duplicates. For **every prepared job**, ask `apply-decision` for the explicit per-job choice `Apply manually` (`manual`) or `Agent applies` (`agent`): profile `application_mode` is the default, the per-job choice overrides it, and `data` persists it in `state.apply_choices`. `Apply manually` = tailor, queue, report; never enter a form or submit; status `Ready for manual submission`. `Agent applies` = guard, two-pass review, PDF checks, presubmit, then autonomous submit. Exclusion lists and legal gates are mode-independent and fail closed.
7. Continue to the next role after a legal/eligibility blocker or portal failure; `data` logs the blocker or incomplete status and the sweep resumes at the next company.
8. After each application or safely skipped role, ask `data` to persist tracker status, queue, cursor, current company/job/step, per-job choice, and session counters with one atomic `python scripts/runtime/checkpoint.py save --file <partial.json>`, then `python scripts/runtime/checkpoint.py validate --expected-mode running`. Never begin another application until the checkpoint is valid and readable.

## stop

Finish or safely abort the active form; persist its exact company/job/form step and remaining queue; archive confirmed folders; update the tracker summary and session counters. Then run `python scripts/runtime/checkpoint.py set-mode stopped` followed by `python scripts/runtime/checkpoint.py validate --expected-mode stopped`. The helper atomically updates `mode`, `last_stop_at`, and `last_updated`, releases the run lock, and appends a mode event to `data/state/events.jsonl` (recent history: `python scripts/runtime/events.py tail --limit 5`). Confirm the cursor, queue, and saved per-job choices in its output. Do not begin another application after stop is requested. Close the remaining browser page when controls support it and verify closure; otherwise leave only the reused page and report that it could not be closed. A later start resumes from that verified checkpoint.

## Job found

When the user says **"I found a job"**, stop permanently, summarize application statistics, and ask whether to keep the setup.

## Cadence

- Apply sequentially, never in parallel. No artificial delay; respect portal rate limits.
- Give a brief progress summary about every 5 applications (applied, submitted, manual, blocked, skipped, queued).
- Keep one browser page for the run and navigate it between companies and jobs (`AGENTS.md` rule 12).
