# Setup

This branch targets **OpenCode only** on **Windows and macOS**. The supported workflow runs through OpenCode and a localhost-only UI; Python scripts are helpers, not a standalone job-search/apply runner.

## 1. Install runtime dependencies

### Windows (PowerShell)

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m playwright install chromium
node --version
```

### macOS (bash/zsh)

```bash
python3.12 -m venv .venv
./.venv/bin/python -m pip install --upgrade pip
./.venv/bin/python -m pip install -r requirements.txt
./.venv/bin/python -m playwright install chromium
node --version
```

Requirements: Python 3.12, Node.js 20+ (`npx` for MCP servers), Git, and OpenCode. Playwright's installed Chromium is used for rendering/PDF flows; do not rely on system Chrome.

## 2. OpenCode native files

This branch uses native OpenCode files only:

- `opencode.jsonc` — OpenCode config and MCP server declarations.
- `.opencode/agent/*.md` — sub-agent definitions (`job-search`, `tailoring`, `apply-decision`, `data`, `feedback`, `interview-prep`).
- `AGENTS.md` — primary orchestrator contract.

No Claude/Copilot/VS Code adapters or sync generator are used on this branch.

## 3. MCP servers and scope

Configured MCP servers: `context7`, `filesystem`, `github`, `gmail`, `playwright`, `sequential-thinking`.

| Server | Scope | Notes |
|---|---|---|
| `context7` | General docs lookup | Use for library/API/tool docs. |
| `filesystem` | Local file access | Respect repo/data boundaries. |
| `github` | GitHub issues/PRs/repo data | Use through OpenCode MCP config. |
| `gmail` | Narrow job mail only | Verification links, OTPs, confirmations, rejections only. |
| `playwright` | Apply path only | One visible browser page; no broad browser search. |
| `sequential-thinking` | Structured reasoning | Optional helper for complex decisions. |

**No credentials in config or UI.** Do not put mail passwords, OAuth secrets, tokens, or portal credentials in `opencode.jsonc`, launcher scripts, or the web UI.

## 4. Explicit Gmail MCP auth check and troubleshooting

Gmail MCP is required only for narrow portal verification/OTP/confirmation/rejection checks. Configure it in your private OpenCode/MCP environment, not in repo files.

### Auth check (before first run)

1. Confirm `gmail` is configured in `opencode.jsonc` and enabled in OpenCode.
2. In OpenCode, run a narrow Gmail MCP test query scoped to a known portal sender domain and recent date, for example: "find messages from `greenhousemail.io` since the last 7 days with subject containing application or verification".
3. Confirm the result returns only metadata/snippets needed for job mail handling. If auth fails, do not start autonomous apply runs that depend on OTP/mail verification.
4. Record the check as passed only when the MCP call succeeds without exposing credentials in logs or UI.

### Troubleshooting

- **`OAuth keys file not found. Please place gcp-oauth.keys.json in current directory or ~/.gmail-mcp`:** The server binary starts but has no Google OAuth client keys. Put your own `gcp-oauth.keys.json` in `C:\Users\<you>\.gmail-mcp` (Windows) or `~/.gmail-mcp` (macOS), then complete the one-time OAuth flow outside the repo. This is an environment setup issue, not a script failure.
- **Auth failed / unauthorized:** Re-authenticate the Gmail MCP server in your private environment. Confirm the account is the user's existing job email. Do not paste tokens or passwords into repo files.
- **No results but mail exists:** Check narrow query scope (sender domain, recent `since` date, subject). Broaden only within job-mail boundaries; never open/summarize unrelated mail.
- **MCP server unavailable:** Verify Node/Python/runtime dependencies for the Gmail MCP server, then restart OpenCode. Confirm `opencode.jsonc` still declares `gmail`.
- **Wrong mailbox:** Disconnect and re-auth with the intended job-search mailbox.
- **Rate limit / transient error:** Retry with a narrow query after a short wait; keep Start/Stop workflow paused if OTP/confirmation is required.
- **Security rule:** If a query would require broad mailbox access, stop and narrow it. Never store Gmail credentials in `data/`, config, or UI.

## 5. Start the localhost UI

The web UI is localhost-only (`127.0.0.1`) and provides Start/Stop, prepared jobs, and per-job buttons.

### Windows

```cmd
start-ui.cmd
```

### macOS

```bash
./start-ui.sh
```

The launcher should start the local UI on `127.0.0.1` only. If the UI port is occupied, stop the conflicting local process or set the documented local port variable before launch. Do not bind to `0.0.0.0`.

## 6. First-run checks

1. Confirm OpenCode discovers `AGENTS.md`, `opencode.jsonc`, and `.opencode/agent/*.md`.
2. Confirm MCP servers are available, especially Gmail (narrow auth check) and Playwright (apply path).
3. Run offline validation before first use:

```powershell
.\.venv\Scripts\python.exe scripts\maintenance\validate_all.py
```

```bash
./.venv/bin/python scripts/maintenance/validate_all.py
```

`validate_all.py` is offline validation. It does **not** prove Gmail/Playwright authentication, live portal behavior, or successful live submission.

## 7. Personal data

`data/` is gitignored and local source of truth. Add your own:

- `data/master/` — master resume and optional master cover letter.
- `data/profile/` — profile, `application_mode` default, answers bank, companies, blockers.
- `data/vault/` — optional portal credentials/browser profiles; reads are masked.
- `data/tracker/applications.xlsx` — created safely by `python scripts/runtime/tracker.py init`.

Do not copy another person's profile or credentials.

## 8. Operating rules

- Background discovery uses `scripts/scan/fresh_scan.py` only.
- Targeted JD fetch uses `scripts/scan/fetch_jd.py` only for a specific scanner candidate.
- Open one visible browser page only for a specific application candidate; never broad browser search.
- Clear cookie banners before interaction; re-check after fresh navigation.
- Never bypass CAPTCHA. Visible CAPTCHA becomes manual handoff: `Manual Application Submission Needed`.
- Per-job choice overrides profile default and persists in `state.apply_choices`: `Apply manually` = tailor/queue/report, no form; `Agent applies` = guard/presubmit/two-pass review then autonomous submit.
- Work only between Start and Stop. No 24/7 unattended running.
