---
description: Supervised Job Agent flow on the real profile — discover, prepare, fill/verify, submit only on explicit request
---

# Job Application Flow

Run the supervised end-to-end Job Agent workflow against the real `my_profile/`, orchestrating the
existing skills and production Python CLIs. This command adds no new workflow logic; it sequences
what already exists and stops at every genuine user decision or approval.

Optional scope hint: $ARGUMENTS

## Authority and instructions

- Treat `AGENTS.md` as the highest-priority project instruction; its hard rules override this file.
- Preconditions are owned by the `session-preconditions` subagent (skill:
  `agent/skills/session-preconditions/SKILL.md`) — invoke it before anything else; proceed
  only on PASS. It is the only Step-0 gate: profile initialization, resume discovery/review,
  preference collection/approval, and persistence to `user_preferences.md`. No boot ceremony.
- Load and follow these skills, in this order (read each `SKILL.md` before acting on its stage):
  1. `agent/skills/job-search/SKILL.md`
  2. `agent/skills/tailoring/SKILL.md`
  3. `agent/skills/application-fill/SKILL.md`
  4. `agent/skills/tracker/SKILL.md`
- Load `agent/skills/session-control/SKILL.md` only for the stop/resume lifecycle at the end, and
  `agent/skills/onboarding/SKILL.md` / `agent/skills/portal-login/SKILL.md` only when needed
  (profile gaps, portal accounts/OTP).
- Consult `agent/MODEL_POLICY.md` and `agent/TOOLS.md` when relevant.
- Follow the detailed instructions in the skills rather than restating or replacing them here.

## Arguments

`$ARGUMENTS` is an optional scope hint, never permission to bypass approval or safety gates:

- *(empty)* — supervised end-to-end workflow (all stages below).
- `discover` — discovery and opportunity review only; stop after presenting ranked opportunities.
- `apply <key>` — prepare and process the specified opportunity (stages 3–11 for that key).
- `reconcile` — tracker email reconciliation, only because the user explicitly requested it here.

## Preconditions (Step 0 — profile onboarding gate)

Before stage 1 — including `apply <key>` — invoke the `session-preconditions` subagent with
whether discovery was requested and any resume-replacement intent. It alone owns profile
initialization and onboarding: `my_profile/resume/` (original resume, exact filename
preserved, never renamed) and `my_profile/user_preferences/user_preferences.md` (single
source of truth for approved preferences; its `## Target Job Titles` section is authoritative
for discovery). Proceed only on PASS:

- BLOCKED (resume missing/ambiguous/unreadable, or approvals pending): stop, relay exactly
  what the user must do (e.g. place the resume in `my_profile/resume/` and confirm so), then
  re-invoke the subagent. Never proceed to discovery while BLOCKED.
- PASS (resume reviewed, preferences saved): resume from persisted state — never repeat
  completed onboarding. On resume replacement, the subagent re-reviews and reassesses
  preferences with approval before anything downstream changes.

## Main workflow

Run these stages in order, using the production commands named in the skills. There is no
all-boards discovery CLI verb — use the `job-search` skill's production paths (scanning service /
`fresh_scan.py` board adapters / `workflow.py discover`) and never invent commands.

1. **Discover** genuine automotive opportunities nationwide (US) using exactly the 12 approved
   titles in `preferences.target_titles` from the real profile. No whitelist, no generic fallback.
2. **Review, rank, and select** opportunities with the user (`workflow.py review/inspect/select`);
   retrieve or attach complete job descriptions where postings are metadata-only (`attach-jd`).
3. **Prepare** genuinely tailored resumes and cover letters from verified profile evidence only
   (`prepare-resume`); stop for the user's resume review and approval (`review-resume --approve`).
4. **Review questions and Answer Bank answers** (`review-question`, `answer-question`,
   `confirm-question --approve`); request approval for new or changed reusable answers.
5. **Run `submission-review`** and evaluate both mandatory checks:
   Check 1 completeness (every required field/document complete, uploads settled) and
   Check 2 accuracy (entered values match approved profile/Answer Bank answers; employer and
   position identity match the intended posting).
6. **Fill and verify** the form in one visible browser page
   (`auto_apply.py run --key <key>` without `--submit`): approved answers only, read-back
   verification, upload settlement/filename checks, identity checks, final re-read.
7. **Submit only when the user explicitly requests submission** (standing authorization or
   per-application `approve-submission --approve`) **and both mandatory checks pass** on the
   live form (`auto_apply.py run --key <key> --submit`). Never submit merely because a form
   was filled, and never when either check fails or verification is inconclusive.
8. **Verify, record, archive:** record only employer-confirmed submissions
   (`record-submission --confirm`, tracker Applied) and archive only confirmed Applied
   opportunities (`workflow.py archive` / `archive.py`).
9. **Summarize:** concise tracker/session summary (discovered, prepared, filled, submitted,
   blocked/paused with reasons), then the session-control stop sequence if ending.

## Critical safeguards

- Never invent profile facts or application answers; tailor only real experience.
- Never reuse unapproved, restricted-without-confirmation, or semantically inappropriate answers.
- Never bypass resume, answer, legal, identity, or submission approval gates.
- If either mandatory check fails or is inconclusive, stop without submitting.
- Gmail reconciliation occurs only on the user's explicit request (e.g. “Update the Excel sheet”
  or the `reconcile` argument above) — never automatically, never continuously.
- CAPTCHA, OTP/MFA, legal ambiguity, login walls, payments, and unsupported form controls
  pause safely and hand off to the user; OTP entry is always manual.
- Preserve existing application records and historical folders; archive only confirmed Applied.
- Never stage, commit, push, reset, or discard Git changes without explicit permission.

## Operating style

- Work incrementally and interactively; report meaningful progress after each stage and each job.
- Ask only when a genuine user decision or approval is required.
- Save checkpoints via the existing session-control process after every job; be resumable and
  idempotent rather than restarting stages.
- Fix genuine implementation issues as they arise with narrow changes; avoid endless audits
  and unrelated refactoring.
