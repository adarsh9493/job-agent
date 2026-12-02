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

Repo-declared MCP servers: `context7`, `filesystem`, `github`, `playwright`, `sequential-thinking`. The runtime also requires `gmail`, supplied only by your private user-level OpenCode config. Server responsibilities and routing are in the [README architecture diagram](README.md#architecture-diagram); Gmail setup is in the next section.

**No credentials in config or UI.** Do not put mail passwords, OAuth secrets, tokens, or portal credentials in `opencode.jsonc`, launcher scripts, or the web UI. The repo deliberately does not declare `gmail`; it inherits your private user-level server.

## 4. Explicit Gmail MCP setup, check, and troubleshooting

Gmail MCP is required only for narrow portal verification/OTP/confirmation/rejection checks. The supported setup is a user-level `mcp-mail-server` connected to the user's existing job mailbox over IMAP/SMTP with an app password. The offline fallback `scripts/runtime/mail_read.py` reads the same app password from `EMAIL_PASS` or `~/.config/opencode/secrets/email_pass.txt` (`mail_pass.txt` is also accepted). Nothing mail-related is stored in this repo.

### One-time user-level mail server setup

1. Enable IMAP/SMTP on the job mailbox and create an app password.
2. Install the mail MCP package outside the repo: `npm install -g mcp-mail-server`.
3. Add a `gmail` server to your user OpenCode config (`~/.config/opencode/opencode.jsonc` or platform equivalent). Keep the real app password only there or in the private secrets file, never in this repo:

```jsonc
{
  "$schema": "https://opencode.ai/config.json",
  "mcp": {
    "servers": {
      "gmail": {
        "type": "local",
        "command": ["npx", "-y", "mcp-mail-server"],
        "environment": {
          "IMAP_HOST": "imap.gmail.com",
          "IMAP_PORT": "993",
          "IMAP_SECURE": "true",
          "SMTP_HOST": "smtp.gmail.com",
          "SMTP_PORT": "465",
          "SMTP_SECURE": "true",
          "EMAIL_USER": "your-job-mailbox@example.com",
          "EMAIL_ADDRESS": "your-job-mailbox@example.com",
          "EMAIL_PASS": "{env:JOB_MAIL_APP_PASSWORD}",
          "MAIL_MAX_SEARCH_CANDIDATES": "50"
        }
      }
    }
  }
}
```

4. Restart OpenCode so the user-level config is loaded. `opencode mcp list` should show `gmail connected`.

### Mail check (before first run)

1. Confirm `gmail` appears in `opencode mcp list` and that the repo config still has no `gmail` entry.
2. In OpenCode, run one narrow query scoped to a portal sender domain and recent date, for example: `from=myworkday.com`, `since=2026-11-22`, `before=2026-11-30`, subject limited to verification/application/rejection.
3. Or use the offline fallback: `python scripts/runtime/mail_read.py --domain myworkday.com --since 2026-11-22`.
4. Confirm the result returns only metadata/snippets needed for job mail handling. If auth fails, do not start autonomous apply runs that depend on OTP/mail verification.
5. Record the check as passed only when the MCP call succeeds without exposing credentials in logs or UI.

### Troubleshooting

- **`gmail` missing or disconnected:** The user-level config was not loaded or `mcp-mail-server` is missing. Check `opencode mcp list`, install the package, and restart OpenCode.
- **`Unauthorized` / `401` / `Incompatible auth server` / `OAuth keys file not found`:** These come from the unused Google remote OAuth server. Confirm the repo config has no `gmail` entry and that your user-level IMAP/SMTP server is active.
- **`no mailbox password` / `no mailbox user`:** Set the app password in the private user config or `~/.config/opencode/secrets/email_pass.txt`, and set `EMAIL_USER`/`EMAIL_ADDRESS` to the intended job mailbox.
- **Wrong mailbox:** Update `EMAIL_USER` and `EMAIL_ADDRESS` in the user-level config, then restart OpenCode.
- **No results but mail exists:** Check one sender domain, a recent `since`/`before` window, and subject scope. Broaden only within job-mail boundaries; never open/summarize unrelated mail.
- **Rate limit / transient error:** Retry with a narrow query after a short wait; keep Start/Stop workflow paused if OTP/confirmation is required.
- **Security rule:** If a query would require broad mailbox access, stop and narrow it. Never store mail credentials in `data/`, repo config, or UI.

## 5. Start the localhost UI

Double-click `start-ui.cmd` from Windows Explorer. It starts the local server in the background and opens `http://127.0.0.1:8765/` automatically. There is one launcher file by design.

The control center has a left sidebar with **Search jobs**, **Jobs**, and **Dashboard**, plus the Running/Stopped indicator and Start/Stop/Refresh controls. Search and Jobs keep their live status; the Dashboard is limited to Agent/Manual application counts and the applied-jobs list.

Search focus controls the role filter: IVI validation (default), Test & validation, ADAS, Autonomous driving, or HIL / SIL / MIL. Every option narrows the same ADAS/AD validation gate; it does not widen discovery to unrelated engineering roles. The Model detail shows the configured OpenCode default model without credentials and does not replace the OpenCode session — the orchestrator still performs the supervised work.

The **Search** tab is the one-click entry point. Choose a focus and click **Scan now**; the UI opens a supervised run if needed, then scans **every approved board** with bounded concurrency, per-host polite waits, timeouts, and retries. The cursor only resumes boards left unfinished by an interrupted scan. The page shows concise progress, candidates, a targeted full-JD side panel with `Prepare application` and a skip-reason dropdown, and a collapsed Scan details drawer with funnel, coverage, held roles, and rejection reasons. One click never applies to a role; candidates still go through the OpenCode job-search → tailoring → apply-decision flow.

The first full scan with no snapshots is labeled the one-time 30-day baseline. Later scans are deltas, preferring 24-hour postings and then postings up to 7 days. Unknown dates qualify once through a first-seen snapshot; they do not get treated as newly posted on every scan. Job ID is the primary duplicate key, URL is secondary, and title/company/location is only a possible duplicate. Ambiguous titles at on-road AV and OEM/Tier-1 companies go through targeted JD responsibility checks. One qualifying role per company is selected per round; the rest appear under `Held: same company`.

The **Jobs** tab lists tailored jobs with live status, match score, document links and the official posting, plus exactly the `AGENT APPLY` and `APPLIED MANUALLY` actions. The **Dashboard** shows only Agent and Manual application counts and the applied-jobs list; counts use the canonical metrics helper, not raw spreadsheet row totals.

On macOS, start the same server manually with `python3 scripts/ui/server.py`; no second launcher file is included. If the port is occupied, stop the conflicting local process or set `JOB_AGENT_UI_PORT` before launch. Do not bind to `0.0.0.0`.

The architecture diagram lives in [README.md](README.md#architecture-diagram). GitHub renders the Mermaid flowchart there, with the block reference, handoff statuses, and MCP scope in the same section.

**Start / Stop behavior:** Start opens a supervised run; it does not launch an autonomous worker. The OpenCode session reads the briefing and performs the work while the run is active. On first use, Start creates the checkpoint and seeds the sweep cursor from the approved company list. Stop saves state and releases the run lock. If Start fails, the dashboard shows the runtime error in a toast; fix that cause and retry. After editing `scripts/ui/server.py` or `web/index.html`, close the running local server and double-click `start-ui.cmd` again so the new code is loaded, then hard-refresh the browser with `Ctrl+F5`.

**Changing the model:** The UI reports the default model found in your OpenCode config, but an active session can override it. In OpenCode, use `/models` to choose a model for the current session. To switch to paid OpenCode Go, run `/connect`, choose OpenCode Go, paste your API key, then use `/models`. To make it the permanent default, set `"model": "opencode-go/<model-id>"` in `~/.config/opencode/opencode.jsonc`. If a free-model limit is reached, either use another available free model or subscribe to Go/Go Plus and select a Go model. API keys are never shown or stored by this UI.

## 6. First-run checks

1. Confirm OpenCode discovers `AGENTS.md`, `opencode.jsonc`, and `.opencode/agent/*.md`.
2. Confirm MCP servers are available, especially Gmail (narrow mail check from user-level config) and Playwright (apply path).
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

The binding rules are in `AGENTS.md`; the runtime flow, gates, and data ownership are in the [README architecture diagram](README.md#architecture-diagram). During setup and operation: work only between Start and Stop, use one visible browser page for a specific candidate, keep discovery scanner-only, and never put credentials in the repo or UI.
