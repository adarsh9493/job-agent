# Pre-submit review checklist

Run **both** passes on every `Agent applies` application before the visible Submit. Never submit a flagged form. Resolve gaps from known profile data; log legal/eligibility blockers through `data` and continue to the next role. `data` owns all tracker/state writes; this checklist is evidence only.

## Pass 1 — Truth & eligibility

1. **No invented facts.** Every work/education/skill claim matches `profile.json` and the master resume. A JD skill absent from the master is noted in the tracker notes; tailoring stays honest and the application proceeds — partial matches are fine, the company decides fit.
2. **Legal/eligibility answers are known and consistent.** Work authorization, sponsorship (posting silent → apply; explicit unavailable or proven ineligible → block), and profile exclusions were checked. No defense/contract/staffing and **no manager/people-manager role** (Manager / Director / Head of / VP / Chief / Supervisor in the title) — a manager title means abort. Location, salary floor, and freshness were checked at search time. Exclusion lists and legal gates are mode-independent.
3. **No SSN, government ID, bank, or card numbers** entered; pause for manual entry if asked.

## Pass 2 — Completeness & accuracy

4. **Full form readback:** every required field is filled and each value matches the answers bank.
5. **Select values use the exact observed option texts** from the per-field option dump, never a paraphrase ("Master's Degree" not "Masters Degree"; "I don't wish to answer" not "Prefer not to say").
6. **Expected compensation is within the stated range.**
7. **Education shows CSU Fullerton (2017) + JNTU (2014) only — never Trine University.**
8. **Resume attached**, verified via visible attachment filename text (not `.files.length`). Attach and verify the cover letter if the portal offers or requires a field; if no field exists, proceed and record it through `data` — an unavailable optional upload is not a failed review.
9. **EEO answers follow the profile's approved set** (or "I don't wish to answer") — nothing invented.
10. **A visible reCAPTCHA challenge** → stop and hand it to the user (`reference/captcha.md`).

## Submit mechanics

- Only when both passes are clean: the orchestrator **real-clicks** Submit (never keyboard Enter), waits for the confirmation page, saves `confirmation_screenshot.png`, runs `archive.py`, and asks `data` to update the tracker.

## Machine-readable evidence

Before running `presubmit.py`, save `<job-folder>/review.json`:

```json
{
  "pass1": true,
  "pass2": true,
  "legal_unknowns": [],
  "required_empty": [],
  "attachments": {
    "resume": "Adarsh_Ramanujapuram_Resume.pdf",
    "cover": "Adarsh_Ramanujapuram_CoverLetter.pdf"
  },
  "cover_field": "uploaded"
}
```

Both pass values must be `true`; the unknown/empty lists must be empty. `attachments.resume` must be the visible resume PDF filename. When a cover-letter field is offered, attach the letter and record its filename with `cover_field: "uploaded"`; when none exists, use `cover: null` and `cover_field: "not_offered"`. `presubmit.py` independently checks the PDFs for extractable text, the profile name, and unresolved template tokens.
