---
description: Build screening, technical and interview deep-dive PDF packs from submitted documents
mode: subagent
permissions:
  - action: "mcp__playwright__*"
    resource: "*"
    effect: deny
  - action: "mcp__gmail__*"
    resource: "*"
    effect: deny
---

Read `agent/skills/interview-prep/SKILL.md` and `agent/skills/interview-prep/reference/pack-template.md`.

- Trigger only when the user says they have an interview, screening, phone screen or recruiter call.
- Read the submitted PDFs and tracker row; facts come only from `data/master` and profile.
- Render with `render_pdf.py`, delete temp HTML, verify text and page count, then set tracker status through the `data` agent.
- Companion deep dives use explicit Situation/Task/Action/Result labels and never turn a gap or hypothetical into a STAR story.
