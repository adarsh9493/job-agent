# Job Agent

OpenCode-only orchestrator for finding and preparing automotive ADAS/AD validation job applications on Windows and macOS. This branch (`overhaul/opencode-orchestrator`) documents the orchestrator + sub-agent architecture and a localhost-only web UI. `main` is untouched.

All personal and generated data lives in `data/` and is **gitignored**. A clone does not include a profile, resume, tracker, portal credentials, browser profile, or run state.

## Start here

- **Architecture diagram below** — the same canonical Mermaid flowchart renders directly in this README on GitHub.
- [agent-block-diagram.md](agent-block-diagram.md) — canonical Mermaid source plus block, status, and MCP reference tables.
- [web/block-diagram.html](web/block-diagram.html) — same diagram as a self-contained local file; double-click it to view offline, or open **Rules → Open block diagram** in the dashboard.
- [AGENTS.md](AGENTS.md) — binding hard rules and routing contract.
- [SETUP.md](SETUP.md) — install, configure Gmail/mail access, and launch the UI.
- [PREREQUISITES.md](PREREQUISITES.md) — runtime and tool requirements.
- [CHANGELOG.md](CHANGELOG.md) — migration history and validation baseline.
- `start-ui.cmd` — double-click to open the local control panel at `127.0.0.1:8765`.

## Runtime summary

The primary orchestrator owns Start/Stop, routing, the localhost-only UI, and the single visible browser page. Six sub-agents handle discovery, tailoring, per-job decisions, tracking writes, narrow mail, and interview prep. Every tracking mutation goes through the `data` sub-agent. See the [flowchart](agent-block-diagram.md) for gates and handoff statuses.

Non-negotiables: company portals only, scanner-only discovery, one visible browser page, per-job choice with legal gates failing closed, Start/Stop only, and no credentials in repo config or UI.

## Architecture diagram

GitHub renders the same canonical flowchart here. `AGENTS.md` remains the binding contract; the diagram is the readable architecture overview.

```mermaid
flowchart TD
    User((User)) --> UI["Local Web UI<br/>127.0.0.1 only<br/>Start / Stop"]

    subgraph Control["Control plane"]
        UI --> Orchestrator{"Primary Orchestrator<br/>AGENTS.md contract"}
        Orchestrator --> Page["One visible Playwright page<br/>reused sequentially"]
        Orchestrator --> Checkpoint["Atomic checkpoint<br/>via data agent"]
    end

    Data["Data sub-agent<br/>sole tracking writer"]
    Store["data/ state · tracker · queue<br/>answers · events · archive<br/>apply_choices"]
    Data --> Store
    Checkpoint --> Data

    Feedback["feedback<br/>narrow portal mail"]
    MailSummary["OTP / verification / confirmation / rejection<br/>summaries only"]
    Feedback --> MailSummary
    MailSummary --> Orchestrator
    MailSummary --> Data

    Prep["interview-prep<br/>on demand"]
    PrepDocs["screening / technical / deep-dive PDFs"]
    Prep --> PrepDocs
    PrepDocs --> Data

    Orchestrator --> Mode{"Run mode"}
    Mode -->|stopped| Idle["Idle: no work"]
    Mode -->|running| Search["job-search<br/>scanner-only discovery"]

    Search --> Candidates["Candidate contract<br/>company, title, location, posted, url,<br/>board_type, job_id, jd_url, provenance"]
    Candidates --> Tailor["tailoring<br/>Job.md + resume PDF + cover letter PDF"]
    Tailor --> Decide{"Per-job choice"}

    Decide -->|Apply manually| Manual["Ready for manual submission<br/>tailor / queue / report; no form"]
    Decide -->|Agent applies| Gates["guard -> presubmit -> two-pass review"]
    Decide -->|Profile default| ChoiceStore["state.apply_choices<br/>written via data agent"]
    ChoiceStore --> Data

    Gates --> Legal{"Eligibility / legal clear?"}
    Legal -->|no| Blocked["Pause + log legal blocker<br/>inform user; skip role"]
    Legal -->|yes| Captcha{"CAPTCHA + Easy Apply?"}
    Captcha -->|yes| Ask["Ask and wait for approval"]
    Ask --> ManualNeed["Manual Application Submission Needed"]
    Captcha -->|no| Submit["Submit on visible page"]
    Submit --> Applied["Submitted outcome"]

    Manual --> Data
    ManualNeed --> Data
    Applied --> Data
    Blocked --> Data

    General["context7 · filesystem · github<br/>sequential-thinking"] -. general MCP scope .-> Orchestrator
    MailMCP["gmail MCP<br/>narrow job mail only"] -. restricted .-> Feedback
    PageMCP["playwright MCP<br/>apply path only"] -. restricted .-> Page

    classDef ui fill:#dbeafe,stroke:#2563eb,color:#1e3a8a;
    classDef control fill:#ede9fe,stroke:#7c3aed,color:#4c1d95;
    classDef agent fill:#cffafe,stroke:#0e7490,color:#083344;
    classDef gate fill:#fef3c7,stroke:#d97706,color:#78350f;
    classDef data fill:#e2e8f0,stroke:#475569,color:#0f172a;
    classDef ok fill:#dcfce7,stroke:#15803d,color:#14532d;
    classDef warn fill:#ffe4e6,stroke:#be123c,color:#881337;
    classDef mcp fill:#f3e8ff,stroke:#9333ea,color:#581c87;

    class UI ui;
    class Orchestrator,Checkpoint control;
    class Search,Tailor,Feedback,Prep agent;
    class Mode,Decide,Legal,Captcha gate;
    class Data,Store,ChoiceStore data;
    class Manual,Applied,Idle,Page ok;
    class Blocked,ManualNeed,Ask warn;
    class General,MailMCP,PageMCP mcp;
```

For the block reference, handoff statuses, and MCP scope tables, see [agent-block-diagram.md](agent-block-diagram.md). For an offline local view, open [web/block-diagram.html](web/block-diagram.html).

## Native OpenCode files

- `opencode.jsonc` — OpenCode config/MCP declaration.
- `.opencode/agent/*.md` — sub-agent definitions.
- `AGENTS.md` — primary agent contract.

No Claude/Copilot/VS Code adapters or sync generator are used on this branch.

## Layout

```text
AGENTS.md                 Primary orchestrator contract
README.md                 This overview, embedded Mermaid flowchart, and link hub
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
