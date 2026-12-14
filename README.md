# Job Agent

An autonomous job-search and application agent. OpenCode is the only supported AI coding and
orchestration environment: it supplies the shell, file access, a visible browser through the
Playwright MCP server, and mail access, while the Python scripts in `scripts/` do the deterministic
work.

This repository is a reusable template. It ships no personal profile, resume, credentials, or
application history: a clone starts empty and each user onboards their own copy.

## Privacy

Personal data belongs under `my_profile/`, which is gitignored:

```
my_profile/
  profile/       profile.json, answers-bank.json, companies.md, legal-blockers.json
  master/        master resume and master cover letter
  vault/         optional portal credentials
  state/         session state, queue, event log, run lock
  tracker/       applications.xlsx
  applications/  current/ and history/ job folders
```

The profile-root migration to `my_profile/` is not implemented yet; until it lands the scripts read
the legacy `data/` directory. Both paths are gitignored and must never be committed.

Never commit `.env*` files, credentials, private keys, vault files, or generated documents. Policy
text in `agent/` and `AGENTS.md` stays user-agnostic: profile facts belong in `my_profile/`, not in
instructions.

## Operating constraints

- Background job discovery uses `scripts/scan/fresh_scan.py` only. The visible browser is opened only
  for a specific scanner candidate as the start of an application attempt, not for broad searching.
  Companies without a scanner adapter remain unsearched for that run.
- A visible CAPTCHA must be solved by the user; the agent never bypasses it. If unresolved, the
  application is recorded as manual-needed.
- `validate_all.py` is offline validation. It does not test the user's browser/mail authentication or
  prove that a live application can be submitted.

## Requirements

See [SETUP.md](SETUP.md) for installation and [PREREQUISITES.md](PREREQUISITES.md) for version
details. Install and authenticate the required tools before the first run. Run every Python helper
with the project virtual environment — `.\.venv\Scripts\python.exe` on Windows,
`.venv/bin/python` on macOS/Linux — because a bare `python` may be a global interpreter without the
pinned packages.

## How to start

1. Install OpenCode and open the repository root as the project.
2. Run `opencode mcp list` and confirm the `playwright` server is connected, and that your mail MCP
   server is available. The 8 skills in `agent/skills/` are loaded from `opencode.jsonc`.
3. Say **`start`**.
4. On the first run the agent walks you through **onboarding** (profile, work authorization,
   target roles, locations, answers bank) and builds your target company list.
5. Approve the company list. Applications follow the eligibility rules and mandatory two-pass review
   in [AGENTS.md](AGENTS.md).

## How to stop

- Say **`stop`** — the agent finishes or safely aborts the current form, saves state, and halts.
  The next `start` resumes from the verified checkpoint.
- Say **`I found a job`** — the agent stops permanently, summarizes stats, and asks whether to
  keep the setup for later.

## What you provide (one time)

Paths below are the legacy `data/` layout used by today's scripts; the target is the same structure
under `my_profile/`.

- Your master resume and master cover letter → `data/master/`
- A user-configured mail server in OpenCode's own MCP config for narrowly scoped portal OTPs and
  application responses. Never commit mail credentials.
- Portal credentials, if needed, stay under `data/vault/`; reads are always masked. If a password
  cannot be entered safely through OpenCode, enter it manually.
- Work authorization, locations, salary, and target-company preferences during first-run onboarding.
- The tracker workbook is created on first start and stays local under `data/tracker/`.

## Layout

```
AGENTS.md         Core rules (the only policy file)
CHANGELOG.md      Test state after every maintenance phase
agent/            Canonical instructions - the only place to edit
  skills/           the 8 workflow skills (+ reference/ files loaded on demand)
  TOOLS.md          capability -> OpenCode tool map
  MODEL_POLICY.md   light vs heavy model tiers
  mcp.json          canonical MCP servers
scripts/          Executable helpers (no policy text)
  runtime/          boot, state, answers, tracker, queue, sweep, events, creds, mail, guard,
                    presubmit, checkpoint, migration, archive
  scan/             fresh_scan
  tailoring/        gen, build_all, render_pdf, verify_pdf, match_score
  maintenance/      MAINTAIN.md, sync_adapters, context_report, validate_all, dry_run
templates/        resume.html, cover-letter.html (ATS-friendly)
tests/            contract + privacy tests and fixtures (never real data)
data/             Legacy personal + generated data (gitignored)
my_profile/       Personal profile data root (gitignored; migration pending)
```

## OpenCode configuration

`opencode.jsonc` registers the `agent/skills/` folder and the pinned Playwright MCP server. It is
generated from `agent/mcp.json`; never hand-edit it. After changing canonical files under `agent/`,
regenerate it:

```powershell
python scripts/maintenance/sync_adapters.py
```

The tests fail if `opencode.jsonc` drifts from `agent/mcp.json`.

## Switch model

Choose the cheapest model that can do the current task and follow `agent/MODEL_POLICY.md` for light
vs. heavy work. Checkpoints make mid-run model changes safe; models may not override hard rules or
guess unknown eligibility answers. After a switch, run
`python scripts/maintenance/validate_all.py`. See
[`scripts/maintenance/MAINTAIN.md`](scripts/maintenance/MAINTAIN.md) before changing the agent.

## Notes

- Follow the browser-only-for-a-specific-application and scanner-only discovery rules in `AGENTS.md`.
- Portal mail authentication is external to this repository; without it, OTP and response checks
  cannot be automated.
- Use the `start` flow as the supported workflow; Python scripts are helper tools, not a
  standalone application runner.
- Search is strictly limited to eligible automotive ADAS/AD validation roles.
- Before changing workflow instructions or helpers, run
  `python scripts/maintenance/validate_all.py` (tests + config + budgets + dry run).
- The session-control skill uses `python scripts/runtime/checkpoint.py init` for first-run state,
  `validate` to check a saved checkpoint, and `set-mode running|stopped` to atomically record
  lifecycle transitions.
