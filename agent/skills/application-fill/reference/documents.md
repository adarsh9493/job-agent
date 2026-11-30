# Documents and file hygiene

## Pre-upload verification (mandatory)

Extract and verify each PDF **before** uploading with `python scripts/tailoring/verify_pdf.py <resume.pdf> <cover.pdf>`: resume ≥ 200 characters, cover letter ≥ 100 characters, both contain the profile's legal name, no `{{...}}` placeholder. A required document that fails blocks submission — regenerate it from real profile/master data, re-render, re-verify. A portal with no cover-letter field is not a blocker; record the limitation in the tracker through `data`.

After upload, verify the **visible attachment filename text** for every document (Greenhouse replaces the file input, so `.files.length` is unreliable).

## Job folder

`data/applications/current/<Company>_<Title>_<JobID>_<YYYY-MM-DD>/` keeps only generated documents:

- `<First>_<Last>_Resume.pdf`
- `<First>_<Last>_CoverLetter.pdf` (full length as needed)
- `Job.md` — `job-description.md` is a legacy migration alias only; never produce it

`tailoring.json`, `review.json`, and the confirmation screenshot are operational evidence, not generated documents, and may stay in the folder. Delete HTML, intermediate PDFs, downloads, and failed drafts after verification. Never invent content in any document.

## Archive

After a successful submit, run `python scripts/runtime/archive.py` once to move confirmed folders from `data/applications/current/` to `data/applications/history/`. A folder counts as applied when it holds `confirmation_screenshot.png`, any image file, or a filename containing `confirm` / `applied` / `success`. Run it again at stop for manually applied folders. `data` owns tracker and state writes; other agents only report outcomes.
