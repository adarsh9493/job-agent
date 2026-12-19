# Prerequisites

The agent runs inside OpenCode, the only supported AI coding and orchestration environment; the
Python scripts are helpers, not a standalone search/apply runner. The documented and tested local
baseline is Windows 10/11, Python 3.12, Node.js 20+, and OpenCode with the browser and mail MCP
servers listed in `agent/TOOLS.md`.

## Required software

| Component | Required baseline |
|---|---|
| OS | Windows 10/11 (other OSes require a local validation pass) |
| Python | 3.12 in the project virtual environment `.venv` |
| Python packages | Exact pins in `requirements.txt`, installed into `.venv` |
| Playwright browser | Chromium installed into `.venv` with `python -m playwright install chromium` |
| Node.js | 20+ and `npx` for the pinned `@playwright/mcp@0.0.84` server |
| Git | Required to clone and update the repository |
| OpenCode | Current release with browser and mail MCP servers |
| Mail access | User-configured mail MCP server for narrow portal OTP/response queries |

OpenCode is the only supported environment. The repository ships no adapters for other tools;
configure the Playwright and mail MCP servers inside OpenCode.

Install from the repository root with the project virtual environment. Windows (PowerShell):

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m playwright install chromium
```

macOS / Linux:

```bash
python3.12 -m venv .venv
./.venv/bin/python -m pip install --upgrade pip
./.venv/bin/python -m pip install -r requirements.txt
./.venv/bin/python -m playwright install chromium
```

Run every helper script with that interpreter (`.venv\Scripts\python.exe` on Windows,
`.venv/bin/python` on macOS/Linux) or after activating the venv. A bare `python`/`python3` may be
a global interpreter without the pinned packages; do not install them globally.

## Required OpenCode capabilities

- **Browser:** one visible page for a specific candidate's application attempt; no broad browser
  searches. Background discovery uses `fresh_scan.py` only.
- **Shell / files:** run repository helper scripts and read/write under the allowed paths.
- **Mail:** query only portal sender domains and recent dates for OTPs, confirmations, and rejections.
  No mail server or credentials are bundled with the repository.

Confirm the skills are discovered and the browser/mail MCP servers are connected. Then run:

```powershell
.\.venv\Scripts\python.exe scripts\maintenance\validate_all.py
```

This gate is offline and fixture-only; it cannot verify browser/mail authentication or a
successful live submission. See [SETUP.md](SETUP.md) for onboarding and [AGENTS.md](AGENTS.md) for
the authoritative safety rules.
