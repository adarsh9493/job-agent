# Model policy

Use the cheapest model that clears the tier. Every phase is checkpointed and idempotent, so switching models mid-job is safe.

## Light tier

Script does the work; model reads one-line JSON: `boot.py`, `fresh_scan.py`, `fetch_jd.py`, `sweep.py`, `tracker.py`, `state.py`, `answers.py`, `match_score.py`, `verify_pdf.py`, `archive.py`, `checkpoint.py`, `events.py`, `mail.py`, `mail_read.py`, `guard.py`, `presubmit.py`. The `data` and `feedback` agents normally stay here.

## Heavy tier

Use a stronger model for: classifying a new company's industry; ambiguous role scope; tailoring resume/cover text; novel form questions; anything touching eligibility, sponsorship or legal answers. Never guess a legal answer: if it is not in `data/profile/`, the `data` agent logs a blocker and that job is skipped.

## Rules

- Free/light tier first.
- Hard rules are enforced by code (`guard.py`, `presubmit.py`, `verify_pdf.py`), never delegated to model judgment.
- Log the tier used for heavy decisions in the job folder notes.
- `boot.py` reports the current phase after any model switch.
