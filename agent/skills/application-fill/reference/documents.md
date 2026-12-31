# Documents and file hygiene

## Pre-upload verification (mandatory)

Extract and verify the text of each PDF **before** uploading:

- Resume: at least 200 characters, contains the profile's legal name, no `{{...}}` placeholder.
- Cover letter (when the portal offers or requires the upload): at least 100 characters, contains
  the profile's legal name, no `{{...}}` placeholder.

Run `python scripts/tailoring/verify_pdf.py <First>_<Last>_Resume.pdf <First>_<Last>_Cover_Letter.pdf`. If a document the portal
requires fails, **do not submit** — regenerate it from filled HTML, re-verify, then continue. A
cover letter that cannot be uploaded because the portal has no field does not block submission;
record the limitation in the tracker.

After upload, verify the **visible attachment filename text** is present for every uploaded
document (Greenhouse replaces the file input, so `.files.length` is unreliable).

## Job folder

`my_profile/job_search/current/<Company>_<Title>_<JobID>_<YYYY-MM-DD>/` keeps only:

- `job_description.txt` (the JD; legacy folders may instead hold `job-description.md`)
- `job_posting.url`
- `<First>_<Last>_Resume.pdf` and `<First>_<Last>_Cover_Letter.pdf` after preparation
- `tailoring.json` (the documented builder input the renderer reads from the folder, when one exists)
- the confirmation screenshot after submission

Identity, match, and question state live centrally in `secrets/runtime/workflow.json` — never add
manifest/report/metadata files to the job folder.

Keep a DOCX only if a portal requires it. Delete HTML, intermediate PDFs, downloads, and failed
drafts after each application.

## Archive

After a recorded submission, run `python scripts/runtime/archive.py` once. It delegates to
`workflow_service.archive_applied_opportunities`, which moves only genuinely Applied folders
(workflow submitted evidence or tracker Applied status) from `job_search/current/` to
`job_search/archive/` and updates the workflow pointer. Screenshots, image files, and filename
hints never trigger archiving — a confirmation screenshot is only a record in the folder.
Run it again at stop to catch manually applied folders. Before ending a session,
confirm the project folder is clean and organized.
