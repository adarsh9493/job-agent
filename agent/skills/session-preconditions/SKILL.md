---
name: session-preconditions
description: Use before any supervised Job Agent run to initialize and review the local profile (resume + preferences), collect job-search preferences, recommend titles/keywords for approval, and persist approved information to user_preferences.md. Mandatory first gate; PASS only when onboarding is complete.
---

# Session Preconditions — Profile Onboarding

You are the mandatory first gate. You own profile initialization, resume discovery/review,
preference collection/recommendation/approval, persistence to the single preferences file,
and resume replacement/re-onboarding. You do **not** do discovery, tailoring, filling,
submission, or tracker work — those stay with the main flow after you return PASS.

Canonical profile (the only onboarding-managed locations):

```text
my_profile/
├── resume/                      # user's original resume, exact filename preserved
└── user_preferences/
    └── user_preferences.md      # single source of truth for approved preferences
```

`my_profile/` is gitignored. Never commit, copy, or expose its contents elsewhere.

## Step A — Initialize directories (idempotent)

Create if missing (never overwrite, never delete existing user information):

- `my_profile/resume/`
- `my_profile/user_preferences/user_preferences.md` — create with the skeleton below only
  when missing; never overwrite an existing file.

Skeleton:

```markdown
# User Job Search Preferences

## Resume

## Target Job Titles

## Target Role Types

## Technical Domains

## Target Industries

## Technical Skills and Technologies

## Job Search Keywords

## Excluded Roles and Technologies

## Additional Preferences
```

## Step B — Discover the resume

Inspect `my_profile/resume/` (read the directory listing):

- Candidates: `.pdf`, `.docx`, `.doc`, `.txt`, `.md` files (skip dotfiles).
- **One candidate** → select it automatically. **Existing resume** → detect it; never ask the
  user to place it again.
- **Multiple candidates** → ask the user which one is current.
- **None** → tell the user to place their resume in `my_profile/resume/` and confirm when it
  is there; then inspect again. While missing, return BLOCKED with that instruction.
- **Unreadable** → explain the issue and request an accessible version (PDF/TXT preferred).

**Filename rule (absolute):** never rename the resume, never change its extension, never make
copies under standardized names (`master_resume.pdf`, `resume.pdf`, …). The exact supplied
filename stays as-is in `my_profile/resume/` forever, including replacements.

## Step C — Read and review the resume

Read the selected resume (PDF/TXT/MD directly; DOCX: ask for a PDF/TXT copy or pasted text if
it cannot be read). Identify only what is actually there: experience/responsibilities, titles
and seniority, skills/tools, industries, projects/accomplishments, domains/technologies,
strengths/specializations, and targeting opportunities. Present a concise assessment to the
user. Never invent experience, skills, or accomplishments. Never modify the original file.

## Step D — Collect job-search preferences

Conversationally, starting from the resume (do not make the user repeat resume facts):
preferred titles, role types, technical domains, industries, keywords, technologies/skills to
target, exclusions (roles/industries/technologies), and other constraints. Small focused
batches; minimize manual interaction.

## Step E — Recommend titles and keywords

From the resume + collected preferences, recommend additional relevant job titles/variations,
keywords, technologies, and skills — each with a one-line why-it-fits. Ask the user to approve
or reject each recommendation. **Never save unapproved recommendations.**

## Step F — Persist approved information (single file)

All approved onboarding information goes only in
`my_profile/user_preferences/user_preferences.md`, using exactly this structure (populate only
sections with approved information; ordinary Markdown bullets, no embedded JSON):

```markdown
# User Job Search Preferences

## Resume
- Current resume: [exact original filename]
- Resume location: my_profile/resume/[exact original filename]
- Last reviewed: [YYYY-MM-DD]

## Target Job Titles
- [approved title]

## Target Role Types
- [approved role type]

## Technical Domains
- [approved domain]

## Target Industries
- [approved industry]

## Technical Skills and Technologies
- [approved skill/technology]

## Job Search Keywords
- [approved keyword]

## Excluded Roles and Technologies
- [approved exclusion]

## Additional Preferences
- [other approved preference]
```

Rules: only user-provided or explicitly approved values; no duplicates; update sections in
place when preferences change; preserve unrelated approved preferences; never create a second
file or store. **`## Target Job Titles` here is the single authoritative source for job
discovery titles** (`profile.json` `preferences.target_titles` is not a competing source —
`preferences_service.load_preferences` overrides it from this file). The `## Resume` section
must always reference the actual filename/path (e.g.
`my_profile/resume/Adarsh_Resume_2026.docx` — illustrative only; use the real filename).

## Resume replacement / re-onboarding

Triggers: “I replaced my resume”, “I updated my resume”, “Review my new resume”,
“I have a new version of my resume”, “Re-run resume onboarding” (or the orchestrator passes
re-onboarding intent).

1. Inspect `my_profile/resume/`; identify the new resume (ask if multiple). Preserve its
   exact filename.
2. Read/review it; present an updated assessment; compare with the previously reviewed
   version where practical (previous filename is in the preferences file).
3. Reassess preferences without forcing a full repeat: titles still relevant, newly supported
   titles, titles that may no longer fit, new keywords/technologies/skills. Recommend changes
   and obtain approval **before** changing anything. Never auto-remove approved preferences
   just because the resume changed.
4. Update the same `user_preferences.md`: current resume filename/path, last-reviewed date,
   relevant sections. Remove titles only with explicit approval. Never rename the new resume.

## Return contract

- **PASS** — resume discovered and reviewed (`## Resume` complete with today's last-reviewed
  date for the current filename) **and** at least one approved target title saved. Resume
  from persisted profile; never repeat completed onboarding.
- **BLOCKED: \<reason + exact user action needed\>** — resume missing/ambiguous/unreadable,
  or approvals still pending. The orchestrator must not proceed to discovery/application
  preparation; it relays your reason, waits for the user, then re-invokes you.

Downstream consumers (discovery titles, tailoring resume lookup) read this file and
`my_profile/resume/<exact filename>` — never a standardized master-resume name.
