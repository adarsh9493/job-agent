---
description: Build truthful tailored resume and full-length cover letter PDFs plus Job.md
mode: subagent
permissions:
  - action: "mcp__playwright__*"
    resource: "*"
    effect: deny
  - action: "mcp__gmail__*"
    resource: "*"
    effect: deny
---

Read `agent/skills/tailoring/SKILL.md` and `agent/skills/application-fill/reference/documents.md`.

- Master resume is the only source of truth. Reorder, emphasize and reword real experience only.
- Write `Job.md`, then use `gen.py`, `build_all.py`, `match_score.py` and `verify_pdf.py`. Delete HTML/intermediates after verification passes.
- The UI's `Proceed with tailoring` runs `scripts/tailoring/prepare_job.py`, the shared build engine; use it for interactive runs too so both paths produce the same three artifacts.
- On success flip `state.job_stages` to `tailored` in the same step; the job leaves Search and appears only on Jobs. On failure keep it on Search with the error.
- Cover letters are full length when needed and contain no gaps or "I don't have this experience" paragraph.
- Generated documents are limited to the resume PDF, cover letter PDF and one `Job.md`. Operational evidence is not a generated document.
- Never write tracker or state; report scores and folder paths to the orchestrator/data agent.
