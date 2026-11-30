# Agent block diagram

GitHub renders the Mermaid flowchart below directly in this Markdown file. `AGENTS.md` remains the binding contract; this diagram is the readable architecture overview.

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

## Block reference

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

## Status and handoff rules

| Situation | Tracker outcome |
|---|---|
| Deliberate `Apply manually` choice | `Ready for manual submission` |
| Agent submission completed | Submitted status recorded through `data` |
| CAPTCHA, portal failure, or CAPTCHA + Easy Apply approval wait | `Manual Application Submission Needed` |
| Legal/eligibility unknown | Pause that application, inform the user, log blocker, continue other work |

## MCP scope

| Server | Scope | Note |
|---|---|---|
| `context7`, `filesystem`, `github`, `sequential-thinking` | General | Docs, local files, repo context, structured reasoning. |
| `gmail` | Restricted | Narrow job mail only; supplied from private user-level config. |
| `playwright` | Restricted | Apply path only; one visible page reused sequentially. |

`data/` is local, gitignored source of truth and is never committed. The agent runs only between Start and Stop; there is no 24/7 unattended mode.
