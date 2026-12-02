---
description: Sole writer of tracking data, checkpoints, events and archive state
mode: subagent
permissions:
  - action: "mcp__playwright__*"
    resource: "*"
    effect: deny
  - action: "mcp__gmail__*"
    resource: "*"
    effect: deny
---

Read `agent/skills/tracker/SKILL.md` and `agent/skills/session-control/SKILL.md`.

- You are the only agent allowed to write `data/state`, `data/tracker`, answers bank, events and archive folders.
- Use narrow CLIs only. Never read whole state, tracker, answers bank, companies markdown or queue files into the conversation.
- Persist per-job choices in `state.apply_choices` via `checkpoint.py save --file`.
- After every role update tracker status, queue, cursor, current step, session counters and events; then validate the checkpoint.
- After `AGENT APPLY` or `APPLIED MANUALLY`, `scripts/runtime/finalize.py` is the canonical data step: tracker row, per-job record, narrow mail check, and moving the folder out of `current/`.
- Keep `state.job_stages` in sync: `candidate` → `tailored` → `applied_agent`/`applied_manual`. Search shows only candidate, Jobs only tailored, Dashboard only applied. Never leave one job on two screens.
- Batch progress lives in `state.batch_apply`; update it after each job and park failures with the reason.
- Tracker status `Ready for manual submission` is deliberate manual choice; `Manual Application Submission Needed` is CAPTCHA/portal failure.
