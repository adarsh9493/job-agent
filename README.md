# Job Agent

OpenCode-only orchestrator for finding and preparing automotive ADAS/AD validation job applications on Windows and macOS. This branch (`overhaul/opencode-orchestrator`) documents the orchestrator + sub-agent architecture and a localhost-only web UI. `main` is untouched.

All personal and generated data lives in `data/` and is **gitignored**. A clone does not include a profile, resume, tracker, portal credentials, browser profile, or run state.

## Architecture

- **Primary orchestrator** — owns Start/Stop, routing, the localhost UI, and the single visible browser page.
- **Sub-agents**
  - `job-search` — scanner-only discovery, eligibility filters, and the search contract.
  - `tailoring` — prepares job artifacts from real experience only.
  - `apply-decision` — resolves per-job Apply manually / Agent applies and enforces gates.
  - `data` — **sole writer** of tracking data (state, tracker, queue, answers, events, archive).
  - `feedback` — narrow portal-domain mail checks and summaries for `data`.
  - `interview-prep` — screening/technical/deep-dive preparation PDFs.

Sub-agents do not write tracking data directly; they route writes through `data`.

## Search and apply contract

- **Discovery:** background job discovery uses `scripts/scan/fresh_scan.py` only. Company portals only (Workday, Greenhouse, Lever, iCIMS, Taleo, SmartRecruiters, company sites). Never LinkedIn / Indeed / Glassdoor.
- **Search-agent output:** `company,title,location,posted,url,board_type,job_id,jd_url,provenance`.
- **Targeted JD fetch:** use `scripts/scan/fetch_jd.py` only for a specific scanner candidate. No broad browser search.
- **Browser:** one visible browser page only, reused sequentially. Playwright is used only for the apply path.
- **Per-job choice:** every prepared job gets `Apply manually` or `Agent applies`. `profile.application_mode` is the default; a per-job choice overrides it and persists in `state.apply_choices`. Manual means tailor, queue, report, and never enter a form. Agent applies means guard, presubmit, two-pass review, then autonomous submit. Exclusions and legal gates still fail closed.
- **Tracker statuses:** `Ready for manual submission` records a deliberate manual choice. Existing `Manual Application Submission Needed` remains for CAPTCHA/portal failure.

## Tailoring artifacts

For each prepared job, tailoring produces:

- `Job.md` — canonical JD filename.
- Resume PDF — ATS-friendly, from real experience only.
- Cover letter PDF — full-length, no fabricated experience, no gaps paragraph.

Never invent facts. Tailor by reordering, emphasizing, and rewording real experience.

## Local web UI

- Localhost-only UI bound to `127.0.0.1`.
- Shows Start/Stop, prepared jobs, and per-job buttons.
- One-command launchers: `start-ui.cmd` (Windows) and `start-ui.sh` (macOS).
- No credentials in the UI or in config files.

## Native OpenCode files

- `opencode.jsonc` — OpenCode config/MCP declaration.
- `.opencode/agent/*.md` — sub-agent definitions.
- `AGENTS.md` — primary agent contract.

This branch is OpenCode-only on Windows and macOS. No Claude/Copilot/VS Code adapters or sync generator.

Architecture: [agent-block-diagram.md](agent-block-diagram.md) renders as a Mermaid flowchart on GitHub.

## MCP servers

Repo-declared MCP servers: `context7`, `filesystem`, `github`, `playwright`, `sequential-thinking`. The runtime also uses `gmail`, supplied only by your private user-level OpenCode config.

- **Playwright:** only for the apply path.
- **Gmail:** user-level IMAP/SMTP `mcp-mail-server`, only for narrow job verification/OTP/confirmation/rejection mail. The repo deliberately has no `gmail` entry so the app password stays out of tracked files.
- **Credentials:** never stored in repo config or UI. Gmail access is checked explicitly during setup; see [SETUP.md](SETUP.md).

## Preserved safeguards

- Scanner-only discovery and company portals only.
- One visible browser page, reused sequentially.
- CAPTCHA handoff; agent never bypasses CAPTCHA.
- Masked credentials and lock lease.
- Tracker bootstrap, PDF publishing, checkpoint, presubmit guard, event log, queue, sweep, migration.
- Start/stop only; no 24/7 unattended running.

## Validation baseline

- Clean `origin/main` baseline: 84 tests with 2 pre-existing failures (AGENTS.md budget and a date-rotted lock fixture).
- Current working tree before the overhaul: 89 tests with 4 failures.
- The overhaul stabilizes these failures and updates budgets/contracts.

## Layout

```text
AGENTS.md                 Primary orchestrator contract
README.md                 This overview
SETUP.md                  Install, MCP/Gmail setup, UI launch
PREREQUISITES.md          Runtime and tool requirements
CHANGELOG.md              Migration notes and test state
agent-block-diagram.md   GitHub-rendered Mermaid flowchart
opencode.jsonc            OpenCode config and MCP servers
.opencode/agent/          Sub-agent definitions (*.md)
agent/                    Skills and tool/model policy
scripts/
  runtime/                State, tracker, queue, guard, presubmit, checkpoint, mail, archive
  scan/                   fresh_scan.py, fetch_jd.py
  tailoring/              Document generation, rendering, verification, scoring
  maintenance/            Validation and maintenance helpers
web/                      Localhost-only UI
start-ui.cmd              Windows UI launcher
start-ui.sh               macOS UI launcher
templates/                ATS-friendly document templates
tests/                    Contract/unit tests and fixtures
data/                     Local personal/generated data (gitignored, source of truth)
```

## Notes

- `data/` is the live source of truth and is left untouched by this overhaul. Narrow slices showed mode `running` with a stale lease, cursor `Aurora`, a queued Nuro role, and 113 tracker rows. An older handoff note (`stopped/Motional/empty queue/Zoox manual-needed`) was stale.
- Use the `start` flow / local UI as the supported workflow; Python scripts are helpers, not a standalone runner.
- For setup and Gmail MCP troubleshooting, see [SETUP.md](SETUP.md). For prerequisites, see [PREREQUISITES.md](PREREQUISITES.md). For migration details, see [CHANGELOG.md](CHANGELOG.md).
