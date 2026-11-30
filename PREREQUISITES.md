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

`opencode.jsonc` must declare: `context7`, `filesystem`, `github`, `gmail`, `playwright`, `sequential-thinking`.

- **Playwright** is only for the apply path.
- **Gmail** is only for narrow job verification/OTP/confirmation/rejection mail.
- **No credentials in config/UI.** OAuth tokens, passwords, API secrets, and portal credentials must stay in private local configuration/vault.

## Required capabilities

- **Visible browser:** one page only, reused sequentially, for a specific application candidate.
- **Shell/files:** run repo helper scripts and read/write allowed paths.
- **Mail:** narrow sender-domain + recent-date queries only for job mail.
- **Local UI:** localhost-only `127.0.0.1` binding; Start/Stop and per-job controls; no credentials.

## Setup check

Install dependencies as described in [SETUP.md](SETUP.md), then run:

```powershell
.\.venv\Scripts\python.exe scripts\maintenance\validate_all.py
```

```bash
./.venv/bin/python scripts/maintenance/validate_all.py
```

This is an offline gate. It does not verify Gmail MCP authentication, Playwright-authenticated portal sessions, CAPTCHA handling, or live submission.

## Gmail MCP auth check

Before a run that may need OTP/verification mail:

1. Confirm `gmail` is configured as the remote Google endpoint in `opencode.jsonc` and `opencode mcp list` reports it connected or `needs authentication`.
2. Confirm `GMAIL_MCP_CLIENT_ID` and `GMAIL_MCP_CLIENT_SECRET` are set in the user environment, then run `opencode mcp auth gmail` with the user's existing job email.
3. Run a narrow sender-domain + recent-date test query.
4. Proceed only on success. If it fails, troubleshoot per [SETUP.md](SETUP.md) and do not place credentials in repo files.
