# Job Agent

OpenCode-only orchestrator for finding and preparing automotive ADAS/AD validation job applications on Windows and macOS. This branch (`overhaul/opencode-orchestrator`) documents the orchestrator + sub-agent architecture and a localhost-only web UI. `main` is untouched.

All personal and generated data lives in `data/` and is **gitignored**. A clone does not include a profile, resume, tracker, portal credentials, browser profile, or run state.

## Start here

- **Architecture diagram below** — the canonical Mermaid flowchart and reference tables render directly in this README on GitHub.
- [AGENTS.md](AGENTS.md) — binding hard rules and routing contract.
- [SETUP.md](SETUP.md) — install, configure Gmail/mail access, and launch the UI.
- [PREREQUISITES.md](PREREQUISITES.md) — runtime and tool requirements.
- [CHANGELOG.md](CHANGELOG.md) — migration history and validation baseline.
- `start-ui.cmd` — double-click to open the local control panel at `127.0.0.1:8765`.

## Runtime summary

The primary orchestrator owns Start/Stop, routing, the localhost-only UI, and the single visible browser page. Six sub-agents handle discovery, tailoring, per-job decisions, tracking writes, narrow mail, and interview prep. Every tracking mutation goes through the `data` sub-agent. The flowchart and tables below show gates and handoff statuses.

Non-negotiables: company portals only, scanner-only discovery, one visible browser page, per-job choice with legal gates failing closed, Start/Stop only, and no credentials in repo config or UI. A search click scans every approved board; it does not apply to a role.

Career profile: `python scripts/profile/build_career_profile.py` (reads `data/master/`, writes `data/profile/career-profile.json`).

Calibration: `python scripts/scan/calibrate.py` (read-only counts from skip and tailoring decisions).

Company seed: `python scripts/profile/import_companies.py` (merges `config/companies.seed.automotive.json`, idempotent, backs up `data/profile/companies.json`).

## Architecture diagram

This README is the single architecture overview: GitHub renders the Mermaid flowchart below, and the raw Mermaid source stays readable in any text editor. `AGENTS.md` remains the binding contract.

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

### Block reference

| Block | Role | Key rule |
|---|---|---|
| Local Web UI | Control surface for Start/Stop, prepared jobs, and per-job choices | Binds to `127.0.0.1` only; never stores credentials. |
| Primary Orchestrator | Owns routing, hard rules, the UI, and the single visible browser page | Reads `AGENTS.md`, `opencode.jsonc`, `.opencode/agent/*.md`. |
| `job-search` | Scanner-only discovery and targeted JD fetch for one candidate | Company portals only; no LinkedIn/Indeed/Glassdoor. |
| `tailoring` | Produces `Job.md`, resume PDF, and full-length cover letter PDF | Real experience only; no fabricated facts or gaps paragraph. |
| `apply-decision` | Resolves `Apply manually` or `Agent applies` per job | Profile default; per-job override persists in `state.apply_choices`. |
| Gates | Guard, presubmit, and two-pass review before any autonomous submit | Legal/eligibility unknowns fail closed. |
| `feedback` | Narrow portal-domain mail for OTP/verification/confirmation/rejection | Recent date window; no unrelated mail opened or quoted. |
| `interview-prep` | On-demand screening/technical/deep-dive PDFs | Reads job artifacts; writes tracking data only through `data`. |
| Data sub-agent | Sole writer for state, tracker, queue, answers, events, archive, and choices | Atomic checkpoint and validation after each role. |

### Status and handoff rules

| Situation | Tracker outcome |
|---|---|
| Deliberate `Apply manually` choice | `Ready for manual submission` |
| Agent submission completed | Submitted status recorded through `data` |
| CAPTCHA, portal failure, or CAPTCHA + Easy Apply approval wait | `Manual Application Submission Needed` |
| Legal/eligibility unknown | Pause that application, inform the user, log blocker, continue other work |

### MCP scope

| Server | Scope | Note |
|---|---|---|
| `context7`, `filesystem`, `github`, `sequential-thinking` | General | Docs, local files, repo context, structured reasoning. |
| `gmail` | Restricted | Narrow job mail only; supplied from private user-level config. |
| `playwright` | Restricted | Apply path only; one visible page reused sequentially. |

`data/` is the local, gitignored source of truth and is never committed. The agent runs only between Start and Stop; there is no 24/7 unattended mode.

## Discovery and control center

The local UI has exactly three top-level tabs:

- **Search**: one `Scan now` action, config-driven keyword focus selector (including “All keyword focuses”), concise run status, candidate list with match reason, skip-reason selector, and a collapsed Scan details drawer with per-company funnel counts, rejection reasons, coverage, held roles, and ranked unscanned boards.
- **Jobs**: tailored roles with live status, match score, resume / cover-letter / `Job.md` links, and the official posting. Ready cards expose exactly `AGENT APPLY` and `APPLIED MANUALLY`; `Agent apply to remaining jobs` runs the batch one job at a time with Stop. Either apply action leaves Ready and updates the tracker.
- **Dashboard**: Agent and Manual application counts plus the applied-jobs list (company, title, date applied, how applied, job link, match/status). Counts come from `tracker.py metrics`, not the workbook's raw row count. Navigation is a left sidebar.

Search scans the full approved board list with bounded concurrency, timeouts, retries, and per-host politeness. The saved cursor is only for resuming an interrupted scan. When no first-seen snapshot exists, the initial full scan is a one-time 30-day baseline; later scans are deltas. Prefer postings from the last 24 hours, then 7 days; an unknown date qualifies once via its first-seen snapshot.

Company verdict evidence is tracked in `config/company-verdicts.json`; first-seen snapshots and the append-only funnel live under gitignored `data/discovery/`. Candidate identity is job ID, then URL. Title/company/location only marks a possible duplicate. Ambiguous titles at on-road AV and OEM/Tier-1 companies get a targeted JD responsibility check. Cheap gates precede JD fetch; the JD then determines scope, sponsorship, clearance, salary, and ATS contract gates. Sponsorship silence passes, and salary blocks only when a stated maximum is below the profile floor. One role per company is selected per round; additional qualifying roles are parked as `Held: same company`.

The funnel records found/title/fresh/eligible/not-duplicate/JD-pass counts and rejection reasons. `I would have taken this` creates a review proposal only; it never edits filtering rules. Proposed companies remain proposals until the user approves them.

## Native OpenCode files

- `opencode.jsonc` — OpenCode config/MCP declaration.
- `.opencode/agent/*.md` — sub-agent definitions.
- `AGENTS.md` — primary agent contract.

No Claude/Copilot/VS Code adapters or sync generator are used on this branch.

## Layout

```text
AGENTS.md                 Primary orchestrator contract
README.md                 This overview, Mermaid flowchart, reference tables, and link hub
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
