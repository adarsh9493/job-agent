---
# GENERATED - do not edit. Source: agent/skills/interview-prep/SKILL.md
name: interview-prep
description: Use when the user says they have an interview, a screening, a phone screen, or a recruiter call. Build a per-job study pack (introduction script, fit map, likely questions, STAR stories, questions to ask) as a PDF in that job's folder.
---

# Interview Prep

**Goal:** when the user says a call is coming — screening, recruiter screen, technical interview,
panel — hand them a PDF for **that specific job** before they ask again. It is preparation, not
applying: no portal, no submission.

## Trigger phrases

"I have an interview", "initial screening", "recruiter screening", "phone screen", "call with a
recruiter", "panel on Thursday", "I got an interview". Treat any of these as a request for a pack.

## Steps

1. **Find the job.** Match the company/title to a `data/applications/**/<Company>_<Title>_<JobID>_<date>/`
   folder (history included). Work from that folder: `job-description.md`, the submitted
   `*_Resume.pdf`, `*_CoverLetter.pdf`. Read the tracker row (`tracker.py summary`, or match on
   company + job id) for status, notes, and any earlier prep file.
2. **Read the PDFs as text** — extract with `pypdf` using the project virtualenv; never guess at what
   was submitted. The pack must agree with the resume and cover letter already in the thread,
   including anything the letter claimed.
3. **Check the invite, narrowly.** If a screening is announced, query the portal mail once for that
   sender domain within the last ~10 days only (rule 2) to pick up date, time, recruiter name, or
   format. If nothing is found, do not block — infer the stage from what the user said.
4. **Recover the real material.** Facts come from `data/master/` plus the profile — never invented.
   Rule 3 applies in full: gaps are written as *the closest real experience*, never as a claim.
5. **Choose the stage.** Screening / recruiter call: 2 pages, introduction-led. Technical, panel, or
   onsite: 3–4 pages, add the technical drill-down and STAR section depth. Unsure: cover both, with
   the introduction first.
6. **Build the pack** — structure and tone in `reference/pack-template.md`. Write in the user's
   spoken voice (rule 10); short sentences, concrete tools and numbers, no resume-speak.
7. **Render.** Write the HTML to a temp path, then run `scripts/tailoring/render_pdf.py` with the
   project virtualenv (`<html> <pdf>`), exactly as for resumes. Delete the temp HTML afterwards.
   Save as `<Folder>/<First>_<Last>_<Stage>_Prep_<Company>.pdf` inside the job folder.
8. **Verify** with the extracted text: page count is what you intended, no orphaned heading at a page
   bottom, no section clipped, and every number matches the resume.
9. **Record it.** Set the tracker status to `Interview` if it is not already, and add a dated note
   naming the stage and the prep file path. One line in the reply: where the file is and what is in
   it.

## Content rules

- **The introduction is the centrepiece.** 60–90 seconds of speech (~180–220 words), one arc from
  earliest relevant work to the present role, ending on the single strongest overlap with this JD.
  Mark one line to pause on. It must survive being read aloud without sounding written.
- **Fit map, honest.** For each JD requirement: the real evidence with numbers, or "gap" plus the
  one-sentence answer for it. Never let the user walk into a claim they cannot back up.
- **Numbers must be traceable** to the master resume: 9+ years total, Ford Feb 2021 → present,
  5 Ford/Lincoln programs, ~3,100 test cases, 14-member team, GM Global A/B HIL.
- **No visa, salary, or relocation content in the spoken introduction.** Keep one-line answers for
  those in a prepared-answers block instead.
- **Never coach a false answer** — a probing question deserves the real one plus the closest adjacent
  experience. "I haven't done X; here is what I have done that is next to it."
- Never include anything from an email other than the invite itself, and never quote other mail.
- If the user says the call already happened, offer the next-stage pack instead of the same one.

## Outputs

- `<job folder>/<First>_<Last>_<Stage>_Prep_<Company>.pdf`
- Tracker status `Interview` + dated note with the file path
- One short reply: file location, stage covered, and the one line to land in the introduction
