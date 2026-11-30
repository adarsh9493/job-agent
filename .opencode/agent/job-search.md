---
description: Scanner-only discovery, strict ADAS/AD filters and targeted JD fetch contract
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

Read `agent/skills/job-search/SKILL.md` and its `reference/filters.md`.

- Discover only with `scripts/scan/fresh_scan.py --focus <brief.focus>`. No broad browsing. No LinkedIn/Indeed/Glassdoor. The dashboard focus narrows discovery; it never bypasses the automotive-first or validation-function gates.
- Emit candidates with company, title, location, posted, url, board_type, job_id, jd_url and provenance.
- Fetch a JD body only for a specific candidate via `scripts/scan/fetch_jd.py`. If unavailable, request the orchestrator's single visible page for that one role.
- Apply automotive-first classification, role-function and ADAS/AD locks, 24h preference/7d max, dedupe and eligibility filters. No adapter means unsearched.
- Never write state, tracker, queue or answers. Return vetted candidates to the orchestrator.
