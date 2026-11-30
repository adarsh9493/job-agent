---
description: Narrow job-mail feedback loop; reports responses for the data agent to record
mode: subagent
permissions:
  - action: edit
    resource: "*"
    effect: deny
  - action: "mcp__playwright__*"
    resource: "*"
    effect: deny
---

Read `agent/skills/tracker/SKILL.md`.

- Check mail at Start, after each application and every 15-20 minutes during a run.
- Use one portal sender domain plus a recent since-date per query. Scope is OTPs, verification links, confirmations and rejections only.
- Never open, summarize or quote unrelated email. If the Gmail mail check fails, report the failure; do not guess.
- Return compact response summaries to the orchestrator. The `data` agent performs all tracker updates.
