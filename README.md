# Job Agent

OpenCode-only orchestrator for finding and preparing automotive ADAS/AD validation job applications on Windows and macOS. This branch (`overhaul/opencode-orchestrator`) documents the orchestrator + sub-agent architecture and a localhost-only web UI. `main` is untouched.

All personal and generated data lives in `data/` and is **gitignored**. A clone does not include a profile, resume, tracker, portal credentials, browser profile, or run state.

## Start here

- [agent-block-diagram.md](agent-block-diagram.md) — canonical Mermaid flowchart: orchestrator, sub-agents, gates, statuses, data ownership, and MCP scope.
- [web/block-diagram.html](web/block-diagram.html) — same diagram as a self-contained local file; double-click it to view offline, or open **Rules → Open block diagram** in the dashboard.
- [AGENTS.md](AGENTS.md) — binding hard rules and routing contract.
- [SETUP.md](SETUP.md) — install, configure Gmail/mail access, and launch the UI.
- [PREREQUISITES.md](PREREQUISITES.md) — runtime and tool requirements.
- [CHANGELOG.md](CHANGELOG.md) — migration history and validation baseline.
- `start-ui.cmd` — double-click to open the local control panel at `127.0.0.1:8765`.

## Runtime summary

The primary orchestrator owns Start/Stop, routing, the localhost-only UI, and the single visible browser page. Six sub-agents handle discovery, tailoring, per-job decisions, tracking writes, narrow mail, and interview prep. Every tracking mutation goes through the `data` sub-agent. See the [flowchart](agent-block-diagram.md) for gates and handoff statuses.

Non-negotiables: company portals only, scanner-only discovery, one visible browser page, per-job choice with legal gates failing closed, Start/Stop only, and no credentials in repo config or UI.

## Native OpenCode files

- `opencode.jsonc` — OpenCode config/MCP declaration.
- `.opencode/agent/*.md` — sub-agent definitions.
- `AGENTS.md` — primary agent contract.

No Claude/Copilot/VS Code adapters or sync generator are used on this branch.

## Layout

```text
AGENTS.md                 Primary orchestrator contract
README.md                 This overview and link hub
agent-block-diagram.md    GitHub-rendered Mermaid flowchart
web/block-diagram.html    Local offline viewer for the same flowchart
SETUP.md                  Install, MCP/Gmail setup, UI launch
PREREQUISITES.md          Runtime and tool requirements
CHANGELOG.md              Migration notes and test state
opencode.jsonc            OpenCode config and MCP servers
.opencode/agent/          Sub-agent definitions (*.md)
agent/                    Canonical skills and instructions
scripts/
  runtime/                State, tracker, queue, guard, presubmit, checkpoint, mail, archive
  scan/                   fresh_scan.py, fetch_jd.py
  tailoring/              Document generation, rendering, verification, scoring
  maintenance/            Validation and maintenance helpers
web/index.html            UI page served at 127.0.0.1:8765 by scripts/ui/server.py
start-ui.cmd              Double-click launcher: starts the hidden server and opens the UI
templates/                ATS-friendly document templates
tests/                    Contract/unit tests and fixtures
data/                     Local personal/generated data (gitignored, source of truth)
```

## Notes

- `data/` is the live source of truth and is left untouched by this overhaul.
- Use the `start` flow / local UI as the supported workflow; Python scripts are helpers, not a standalone runner.
- For setup and Gmail MCP troubleshooting, see [SETUP.md](SETUP.md). For prerequisites, see [PREREQUISITES.md](PREREQUISITES.md). For migration details, see [CHANGELOG.md](CHANGELOG.md).
