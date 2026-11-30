# Resume structure and ATS rules

Detail behind the resume shape in `SKILL.md`. The master resume in `data/master/` is the only source of truth; the `tailoring` sub-agent never adds facts.

## Project presentation

- Every project gets a **name, one-line description of what it is, the user's role, dates, and concrete tech/outcome**. Never a bare acronym.
- Use a consistent visual pattern so a recruiter can skim: same order of fields for every project.
- Group an employer's programs under that employer; never invent a project absent from the master.
- If the master has no "Projects" section, tell the orchestrator so the user can supply real non-work projects (personal, open-source, academic). Never invent projects.

## ATS / fit

- Mirror the JD's exact vocabulary where truthful (e.g. "system-level validation", "test-bench configuration", "instrumentation and data acquisition", "dynamometer", "NI-XNET"). If the user does not have it, do not claim it — mention the closest real experience instead.
- Lead every bullet with the outcome or thing built, then the method/tool.
- Prefer concrete nouns and numbers from the master (5 vehicle programs, 14-member team, ~3,100 test cases, bench/vehicle environments, CAN/CAN-FD, QNX/Android AOS, HIL, Mx-Suite, VN-1630, ValueCAN4).
- Single column, standard fonts, no tables or graphics that break ATS parsing.
- Never state an untrue tenure: **9+ years total** (Apr 2017 → present); **Ford Feb 2021 → present (~5.5 years, contract via Actalent)**.

## Missing skills

A JD skill absent from the master is recorded in the tracker notes through `data` and answered with the closest truthful adjacent experience. **Never write a "gaps" or "I don't have this experience" paragraph** in the cover letter or resume. Partial matches still get applied — the goal is interviews. Never invent facts to raise the match score.
