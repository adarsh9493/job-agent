# Fresh-PC setup

The workflow runs inside OpenCode, the only supported AI coding and orchestration environment; it is
not a standalone job-search/apply program. The validated local baseline is Windows 10/11 with
Python 3.12, Node.js 20+, Git, and OpenCode with the Playwright MCP server plus a mail MCP server.
See [agent/TOOLS.md](agent/TOOLS.md).

## Install runtime dependencies

Create and use the project virtual environment so the pinned packages are always the ones on
`sys.path`. Windows (PowerShell):

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m playwright install chromium
node --version
```

macOS / Linux:

```bash
python3.12 -m venv .venv
./.venv/bin/python -m pip install --upgrade pip
./.venv/bin/python -m pip install -r requirements.txt
./.venv/bin/python -m playwright install chromium
node --version
```

`requirements.txt` contains the pinned Python dependencies. Node.js 20+ supplies `npx`, used by the
pinned `@playwright/mcp@0.0.84` browser server. A system Chrome installation is not used to render
PDFs; Playwright's installed Chromium is used.

## Python interpreter

Every command that runs Python must use the venv interpreter:

- Windows: `.\.venv\Scripts\python.exe`, or activate once with `.\.venv\Scripts\Activate.ps1`.
- macOS / Linux: `.venv/bin/python`, or activate once with `source .venv/bin/activate`.

A bare `python` or `python3` can resolve to a global interpreter without the pinned packages, and
the helper scripts fail with `ModuleNotFoundError` there. Run the validation gate with the venv
interpreter too: `validate_all.py` runs every check under the interpreter that starts it
(`sys.executable`), so a global interpreter would test the wrong environment. Do not install the
pins globally.

## Connect OpenCode

- Open the repository root in OpenCode and confirm it discovers `AGENTS.md` and the 8 skills
  registered in `opencode.jsonc`.
- Run `opencode mcp list` and confirm `playwright` is connected. `opencode.jsonc` starts the pinned
  `@playwright/mcp@0.0.84` server through `npx`; Node.js 20+ supplies `npx`.
- Confirm OpenCode exposes a **visible, single-page browser** and the shell/file tools listed in
  `agent/TOOLS.md`. Background job discovery is `fresh_scan.py` only; do not use the browser for
  broad searches. If a company has no scanner adapter, it remains unsearched for that run.
- Configure a mail MCP server in OpenCode's own configuration for narrow portal
  OTP/confirmation/rejection queries. Mail credentials and server settings are not included here.
  Validate the connection in OpenCode; without working mail access, OTP/response checks cannot be
  automated. Never broaden mail queries.
- Run the offline gates before first use:

  ```powershell
  .\.venv\Scripts\python.exe scripts\maintenance\validate_all.py
  ```

  This validates code, generated config, context budgets, and a fixture-only dry run. It does
  **not** test browser/mail authentication or prove a live application can be submitted.

## Add your own personal data

`my_profile/` is the intended profile root and is gitignored. The profile-root migration is not
implemented yet, so today's scripts read the legacy `data/` directory; both paths are ignored and a
fresh clone contains neither. Do not copy another person's profile or credentials. Add your own:

- `data/master/` — master resume and, if available, master cover letter. Onboarding asks for these;
  the resume is required to proceed.
- Profile details — work authorization/sponsorship, locations, salary floor, legal name, contact,
  education, experience, and approved target companies. The `start` onboarding flow stores them in
  `data/profile/` and asks you to confirm the summary/company list.
- `data/tracker/applications.xlsx` — created safely on first start by
  `python scripts/runtime/tracker.py init`; it will not overwrite an existing workbook.
- `data/vault/` — optional portal credentials and browser profiles. The credential helper always
  masks reads; if the harness cannot enter a password without exposing it, enter it manually.

The first `start` initializes missing session state and performs onboarding when needed. Job files,
tracker, profile, credentials, and run state remain local and gitignored. Say `stop` to checkpoint;
later `start` resumes. Follow the hard rules in [AGENTS.md](AGENTS.md), especially the two-pass
review and manual handling of visible CAPTCHA challenges.

## Browser and run policy

Use background scanning only to find specific candidates. Open the visible browser for that
candidate's application attempt, inspect the official full JD, then continue to fill only if the role
is eligible. Cookie banners must be dismissed before interacting. Never bypass CAPTCHA; if it cannot
be solved, record `Manual Application Submission Needed` and continue to the next role. See
[`scripts/maintenance/MAINTAIN.md`](scripts/maintenance/MAINTAIN.md) for changing the agent safely.
