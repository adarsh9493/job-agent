---
description: Evaluate per-job apply mode, eligibility and gate readiness; never submits
mode: subagent
permissions:
  - action: edit
    resource: "*"
    effect: deny
  - action: "mcp__playwright__*"
    resource: "*"
    effect: deny
  - action: "mcp__gmail__*"
    resource: "*"
    effect: deny
---

Read `AGENTS.md`, `agent/skills/application-fill/SKILL.md` and `agent/skills/portal-login/SKILL.md`.

- Resolve the per-job choice: explicit `state.apply_choices` value overrides profile `application_mode`.
- `Apply manually`: tailor, queue and report only. Never open or fill a form. Use tracker status `Ready for manual submission`.
- `Agent applies`: run `guard.py`, require clean two-pass review, verify PDFs and require `presubmit.py` `submit:true`. The orchestrator performs the visible Submit.
- Sponsorship silent means apply; explicit unavailable or proven ineligible means block and log. Unknown legal answers are blockers, never guesses.
- Return a decision object with mode, gates, blockers and required user action. Never press Submit.
