---
name: tailoring
description: Use when preparing application documents for a specific job. Build a truthful ATS-friendly resume and a full-length cover letter from the master resume.
---

# Tailoring

OpenCode is the only harness; the orchestrator is the primary agent. This step runs in the `tailoring` sub-agent for every prepared job, whichever apply choice follows. The orchestrator supplies the job; `data` records the score and status. Never invent facts: reorder, emphasize, and reword real experience only.

## Inputs

- `data/master/` — master resume (**the only source of truth**) and master cover letter.
- `<job folder>/Job.md` — canonical JD filename. `job-description.md` is a legacy migration alias only: read it if present, never produce it.
- `data/profile/profile.json`, `templates/resume.html`, `templates/cover-letter.html`.
- Optional `data/profile/tailoring-base.json` + `<job folder>/tailoring.json`; `python scripts/tailoring/gen.py <job folder>` or `build_all.py`. Missing local configs never block.

## Steps

1. Extract keywords, required skills, and responsibilities from `Job.md`.
2. Build the ATS-friendly resume from the template: reorder sections, emphasize matching experience, mirror the JD's real keywords. Never add experience, skills, or tenure absent from the master.
3. Write a specific cover letter **full length as needed** (not capped at one page) in the user's chosen tone, addressed to the role and company. Real experience only; **no "gaps" or "I don't have this experience" paragraph**, and no assumptions about what the user has not done — silence in the master is not evidence of absence. Note a missing skill in the tracker through `data`, not in the letter.
4. Write HTML to a system temp path, convert to PDF, then **delete the HTML and all intermediates** after verification passes.
5. Save the PDFs in the job folder using `application-fill/reference/documents.md` naming. The **only generated documents** are the resume PDF, cover letter PDF, and `Job.md`; `tailoring.json`, `review.json`, and screenshots are operational evidence and may also exist.
6. Only tailor roles that passed the strict automotive ADAS/AD validation check in `job-search`. A match score never overrides role scope or eligibility.

## Resume shape (mandatory)

**2 pages is the target; 3 pages allowed.** Never cut real, relevant content to fit one.

1. **Header** — name, phone, email, location, LinkedIn.
2. **Professional Summary** — 4–6 lines, rewritten per JD, leading with the role's exact domain.
3. **Core Skills** — 5–7 grouped lines; put the JD's most-wanted skills first.
4. **Key Projects & Programs** — every project/program from the master, scannable at a glance.
5. **Professional Experience** — each role lists its projects as labelled sub-blocks (name + dates + own bullets); never bury project names in a run-on company line.
6. **Education** — CSU Fullerton (2017) + JNTU (2014) only; never Trine University.
7. **Additional** — only with real content; omit if empty.

Project and ATS detail: `reference/resume-structure.md`. Tenure stays truthful: 9+ years total (Apr 2017 → present), Ford Feb 2021 → present (~5.5 years via Actalent).

## Match score (no floor)

Score with `scripts/tailoring/match_score.py` **after rendering, before uploading**:

```
python scripts/tailoring/match_score.py --jd <job folder>/Job.md --resume <job folder>/<First>_<Last>_Resume.pdf
```

Target ≥70%: up to **3 passes**, using `JD terms not in the resume:` as the to-do list (only terms the master genuinely supports), reorder skills/projects, re-render, re-score. **Any score → apply anyway; no floor.** Never skip for a low score; skip only for ineligibility, manager title, duplicate, or out-of-scope company/role. Report the final score to `data` for tracker column L (`Match %`).

## Quality checks (mandatory)

- Verify both PDFs with `scripts/tailoring/verify_pdf.py` before uploading: resume ≥ 200 extracted characters, cover letter ≥ 100, both contain the legal name, no `{{...}}`.
- On failure, do not apply: regenerate from real data, re-render, re-verify. Delete HTML only after verification passes.

## Outputs

- Resume PDF, cover letter PDF, and `Job.md` in the job folder; final match score reported to `data`.
