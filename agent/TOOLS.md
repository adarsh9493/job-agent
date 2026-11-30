# Tools

Canonical rules stay in `AGENTS.md` and `agent/skills/`. This file maps capabilities to OpenCode only.

## Capabilities

- `browser` → Playwright MCP (`mcp__playwright__*`). One visible page, reuse sequentially, navigate/click/type/read a targeted locator. Never parallel pages or whole-page dumps when one locator suffices. Playwright is only for a specific scanner candidate on the apply path.
- `shell` → OpenCode shell. Run project scripts from the repo root plus `git`. No ad-hoc scrapers, no mid-run package installs, no deleting `data/`.
- `file-read` → OpenCode read/glob. Read `AGENTS.md`, `agent/`, script slices, and narrow data slices only. Never read whole `state.json`, `answers-bank.json`, `applications.xlsx`, `companies.md`, `queue.md`, or event logs.
- `file-write` → OpenCode write/edit. The `data` sub-agent writes under `data/` only; other agents do not write tracking data. Never edit `AGENTS.md`, `agent/`, `scripts/` during a run.
- `mail` → Gmail MCP (`mcp__gmail__*`) or `scripts/runtime/mail_read.py` fallback. One sender domain + recent date only; scope is OTPs, verification links, confirmations and rejections. Never open or quote unrelated messages.

## MCP servers

`opencode.jsonc` declares `context7`, `filesystem`, `github`, `playwright`, and `sequential-thinking`; `gmail` comes from the user's private OpenCode config so its app password stays out of tracked files. Secrets come from environment/vault, never from repo config or the UI. Server commands are pinned; PREREQUISITES covers Windows/macOS setup and the Gmail mail check.

## Missing capability

If browser or mail capability is unavailable, say so and stop that apply path. Never substitute broad HTTP scraping or another board.

## Scripts

Use the narrow CLIs in `AGENTS.md`. Search discovery is `fresh_scan.py` only; targeted JD body fetch is `fetch_jd.py` only for a specific candidate. Gates are code-enforced: `guard.py`, `presubmit.py`, `verify_pdf.py`.
