# Pack template

Layout for the `interview-prep` sub-agent. Keep the order — the user reads top-down under time pressure, sometimes on a phone five minutes before the call. Drop or expand sections by stage.

## Page 1 — what they say out loud

1. **Header band** — name, contact line, then role / company / req id / location / date. It must look prepared for this one call, not a generic handout.
2. **The introduction** (~75 s) — the script in a bordered block, landing line in bold, timing in a small tag. Short paragraphs written for the mouth: contractions, plain verbs, "I" statements.
3. **A 30-second version** — for "just give me a quick summary". Same facts, one paragraph.

## Page 2 — what they need to remember

4. **Facts at hand** — label/value list, scannable, no prose: dates and employers, programs, headline numbers, languages and tooling, protocols, platforms, education, commute/notice. Put what this JD makes relevant first.
5. **Delivery notes** — 5–6 bullets: pacing, numbers to slow down on, the one line to pause after, the temptation to recite the resume, what to do when interrupted, two or three JD phrases worth mirroring.
6. **Prepared answers** — one short spoken answer each for why this company, why leave the current role, how much of the core domain the user has really done, work authorization, salary, and start date. Boxed so they are findable mid-call.
7. **Closing line** — the question that hands the call back and surfaces objections early.

## Page 3–4 — deeper rounds only

8. **Technical drill-down** — 8–12 topics this team will probe, each with a 2–4 line answer sketch from real work, and a marker where it is thin. For simulation/tooling roles: test-framework design, regression scale and triage, HIL build-up and plant models, CI signal and flakiness, data formats and post-processing, scenario parameterisation, Python structure and APIs, requirements traceability, and where the user's domain stops.
9. **STAR stories** — 5–6, each titled by the JD requirement it serves, with Situation / Action / Result in speech-length sentences and a number in the result only if documented. Master resume only.
10. **Questions to ask** — 4–5 that only someone who has done the work would ask: how failures are triaged today, what the regression suite costs in wall-clock time, who owns the harness, what "done" means for a scenario, where the team is still manual.
11. **Company context** — two or three verified specifics (product, program, team location, recent public news) and the detail that makes "why here" credible. Leave out anything unverified.
12. **Study plan** — same day: introduction plus three topics; next day: drill-down and STAR set. Never suggest cramming.

## Craft rules

- Spoken voice, short sentences; no bullet fragments mixed into scripts.
- Bold only numbers and the landing line; one accent colour, thin rules, generous margins; prints cleanly in black and white.
- Quick-use pack: 2 pages for a screening, no more than 4 for a deeper round.
- Every claim traceable to the master resume. Where the JD wants something absent, say so plainly and give the adjacent experience — never invent a number, tool, or story.
- No visa, salary, or relocation in the spoken introduction; keep those as short prepared answers.

## Detailed companion guide — only when requested

Save as `<job folder>/<First>_<Last>_Interview_DeepDive_<Company>.pdf`, separate from the quick-use pack. A useful order:

1. The job in plain language and what success may look like day to day.
2. Each key responsibility: intent (what the team is trying to achieve), likely work (what the engineer builds or does), a clearly **illustrative** example, and the candidate's closest real experience.
3. A focused glossary and concept guide in plain language, grouped by topic. Explain distinctions interviewers may probe — SIL vs HIL, scenario vs test case, flake vs product failure. Mark unfamiliar tools or standards as concepts to learn, never as experience the user already has. Keep examples illustrative, never implied personal history.
4. Likely technical and behavioural questions, answer outlines, and an honest gap map built from adjacent real experience. No "I don't have this experience" paragraph and no invented tenure.
5. **Five to eight job-specific experience stories.** Label every story explicitly with full headings — **Situation**, **Task**, **Action**, **Result** (never just S/T/A/R initials). Keep Situation and Task concise; make Action specific to what the user actually did; use a Result number only when the master resume documents one, otherwise state a defensible outcome without fabricating a metric. End each story with the JD competency it demonstrates.
6. Tailor story selection to the actual JD. Reuse a real experience for a different angle only when the framing stays truthful. Never turn a hypothetical example or a skill gap into a STAR story.
7. Useful questions for the team and a realistic study plan.

Write in natural, spoken language: specific, calm, direct, easy to say aloud. Avoid generic AI-sounding filler, resume-speak, and unsupported company or role details. A longer guide is fine when its detail stays useful; remove repetition rather than shrinking the text until it is hard to read.

Render with `scripts/tailoring/render_pdf.py`, delete the temp HTML, then extract and verify the PDF text: explicit STAR labels, headings, page count, pagination, and every factual claim. Avoid orphaned headings and clipped sections. If the guide is requested after the quick-use pack, create only the companion guide unless the user also asks to revise the pack.
