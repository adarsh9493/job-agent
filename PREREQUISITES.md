# Prerequisites

The agent runs in **OpenCode** on **Windows or macOS**. Python scripts are helpers; they are not a standalone search/apply runner.

## Required software

| Component | Required baseline | Purpose |
|---|---|---|
| OS | Windows 10/11 or macOS | Supported local runtime for this branch |
| Python | 3.12 | Runtime scripts, validation, PDF/tailoring helpers |
| Python packages | Pins in `requirements.txt` | Reproducible local dependencies |
| Playwright browser | Chromium via `python -m playwright install chromium` | Apply path / PDF rendering support |
| Node.js | 20+ with `npx` | MCP servers, including Playwright MCP |
| Git | Current stable | Clone/update repo, inspect branch state |
| OpenCode | Current stable | Primary orchestrator harness |
| Gmail MCP auth | User-configured, private | Narrow OTP/verification/confirmation/rejection checks |

## Native OpenCode files

The branch expects these native files:

- `opencode.jsonc` — MCP/config declaration.
- `.opencode/agent/*.md` — sub-agent definitions.
- `AGENTS.md` — primary agent contract.

No Claude/Copilot/VS Code adapters or sync generator are required.

## MCP servers

Repo `opencode.jsonc` declares: `context7`, `filesystem`, `github`, `playwright`, `sequential-thinking`. The runtime also requires `gmail`, supplied only from your private user-level OpenCode config. Server responsibilities and routing are in the [README architecture diagram](README.md#architecture-diagram); setup details are in [SETUP.md](SETUP.md).

**No credentials in config/UI.** Mail app passwords, tokens, API secrets, and portal credentials must stay in private local configuration/vault.

## Required capabilities

- **Visible browser:** one page only, reused sequentially, for a specific application candidate.
- **Shell/files:** run repo helper scripts and read/write allowed paths.
- **Mail:** narrow sender-domain + recent-date queries only for job mail.
- **Local UI:** localhost-only `127.0.0.1` binding; exactly three tabs (Search, Jobs, Dashboard), Start/Stop, per-job choices, live tracker metrics, and fixture-only checks; no credentials. Windows uses the single double-click launcher `start-ui.cmd`.
- **Discovery:** scanner-only full-board search with bounded concurrency, retries/timeouts, first-seen snapshots, a one-time 30-day baseline, targeted JD gates, and an auditable funnel. No-adapter boards are reported as unsearched.

## Setup check

Install dependencies as described in [SETUP.md](SETUP.md), then run:

```powershell
.\.venv\Scripts\python.exe scripts\maintenance\validate_all.py
```

```bash
./.venv/bin/python scripts/maintenance/validate_all.py
```

This is an offline gate. It does not verify Gmail user-level mail access, Playwright-authenticated portal sessions, CAPTCHA handling, or live submission.

## Gmail MCP mail check

Before a run that may need OTP/verification mail:

1. Confirm the repo `opencode.jsonc` has no `gmail` entry and `opencode mcp list` reports `gmail connected` from your user-level config.
2. Confirm the user-level `mcp-mail-server` points to the existing job mailbox and its app password is available only in private config/secrets.
3. Run a narrow sender-domain + recent-date test query, or `python scripts/runtime/mail_read.py --domain <portal-domain> --since <YYYY-MM-DD>`.
4. Proceed only on success. If it fails, troubleshoot per [SETUP.md](SETUP.md) and do not place credentials in repo files.
