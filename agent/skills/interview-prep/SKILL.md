---
name: interview-prep
description: Use when the user says they have an interview, screening, phone screen, or recruiter call. Build per-job prep PDFs and optional deep-dive guides.
---

# Interview Prep

OpenCode is the only harness; the orchestrator is the primary agent. This step runs in the `interview-prep` sub-agent when the orchestrator routes an interview request. This is preparation, not applying: no portal, no form, no submission. `data` owns the tracker write.

## Trigger phrases

"I have an interview", "initial screening", "recruiter screening", "phone screen", "call with a recruiter", "panel on Thursday", "I got an interview". "Make a detailed guide", "explain the job responsibilities", "help me learn the terminology", or "create similar documentation" during interview prep requests a companion deep-dive PDF.

## Steps

1. **Find the job.** Match company/title to `data/applications/**/<Company>_<Title>_<JobID>_<date>/` (history included). Work from that folder: `Job.md` (legacy `job-description.md` is a migration alias), submitted `*_Resume.pdf`, `*_CoverLetter.pdf`. Read the tracker row via `python scripts/runtime/tracker.py summary` for status, notes, prior prep.
2. **Read the PDFs as text** with `pypdf` in the project virtualenv; never guess what was submitted. The pack must agree with the resume and letter.
3. **Check the invite narrowly.** If a screening is announced, ask `feedback` for one portal-domain + ~10-day mail query to pick up date, time, recruiter, or format. If nothing is found, infer the stage from what the user said; do not block.
4. **Recover real material** from `data/master/` plus the profile — never invented. Present missing skills as the closest real adjacent experience, never as a claim.
5. **Choose stage and outputs.** Screening / recruiter call: 2-page introduction-led pack. Technical, panel, onsite: 3–4-page pack with technical drill-down and STAR depth. Unsure: cover both, introduction first. When a deep dive is requested, make it a **separate** companion PDF; do not bloat the quick-use pack. Full structure and depth rules: `reference/pack-template.md`.
6. **Build the pack** in the user's spoken voice (short sentences, concrete tools and numbers, no resume-speak), following the template's page order.
7. **Render** HTML to a temp path with `scripts/tailoring/render_pdf.py` (project virtualenv), then delete the temp HTML. Save `<Folder>/<First>_<Last>_<Stage>_Prep_<Company>.pdf`; companion as `<First>_<Last>_Interview_DeepDive_<Company>.pdf`.
8. **Verify** extracted text: intended page count, no orphaned heading, no clipped section, every number matches the resume, every STAR story uses explicit **Situation / Task / Action / Result** labels in the companion.
9. **Record through `data`:** tracker status `Interview` if not already, plus a dated note naming stage and every prep file path. Reply with file locations and the one line to land in the introduction.

## Content rules

- **Introduction is the centrepiece:** 60–90 seconds (~180–220 words), one arc from earliest relevant work to now, ending on the strongest overlap with this JD; mark one line to pause on. It must read aloud naturally.
- **Honest fit map:** for each JD requirement, real evidence with numbers or the closest true adjacent experience. Never coach an unbackable claim.
- **Traceable numbers only:** 9+ years total, Ford Feb 2021 → present, 5 Ford/Lincoln programs, ~3,100 test cases, 14-member team, GM Global A/B HIL.
- **No visa, salary, or relocation content in the spoken introduction**; keep one-line answers in a prepared-answers block.
- Never include or quote any email other than the invite itself.
- If the call already happened, offer the next-stage pack instead of the same one.

## Outputs

- `<job folder>/<First>_<Last>_<Stage>_Prep_<Company>.pdf`
- When requested: `<job folder>/<First>_<Last>_Interview_DeepDive_<Company>.pdf`
- Tracker status `Interview` + dated note, both written by `data`; one short reply with locations and the landing line.
