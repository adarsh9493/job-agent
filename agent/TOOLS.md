# Tool capability map

OpenCode is the only supported environment. Canonical instructions (`AGENTS.md`, `agent/skills/`)
name **capabilities**, never a tool name; this file is the only place that maps a capability to the
concrete tool OpenCode exposes. MCP servers are declared in `agent/mcp.json` and generated into
`opencode.jsonc`.

## Capabilities

| Capability | What the agent may do | Never do |
|---|---|---|
| `browser` | One visible browser page: navigate, click, type, read the accessibility tree or a targeted locator, screenshot for confirmation, close the page | open parallel pages, read a whole-page dump when one locator answers the question |
| `shell` | Run the `scripts/` entry points and `git` in the project root | run ad-hoc scrapers, install packages mid-run, delete `my_profile/` |
| `file-read` | Read `AGENTS.md`, `agent/`, and slices returned by scripts | read `state.json`, `answers-bank.json`, `applications.xlsx`, `queue.md`, or `events.jsonl` in full |
| `file-write` | Write inside the profile root (`my_profile/`, or `JOB_AGENT_PROFILE_DIR`), plus regenerate `opencode.jsonc` via the sync script | edit `AGENTS.md`, `agent/`, or `scripts/` during a run |
| `mail` | Narrow queries: portal sender domain + `since`; read only OTPs, verification links, confirmations, rejections | open, summarise, or quote any other message |

## OpenCode mapping

Tool names come from the connected MCP servers and OpenCode's built-in tools; confirm them in the
tool list before first use.

| Capability | OpenCode |
|---|---|
| `browser` | `playwright` MCP tools (`browser_navigate`, `browser_click`, `browser_type`, `browser_snapshot`, `browser_take_screenshot`, `browser_close`) |
| `shell` | `bash` |
| `file-read` | `read` / `glob` |
| `file-write` | `write` / `edit` |
| `mail` | configured mail MCP server tools |

## Discovery paths

| Item | Where |
|---|---|
| Skills | `skills` array in `opencode.jsonc` -> `agent/skills/` |
| Instructions | `AGENTS.md` at the repository root |
| MCP servers | `opencode.jsonc` (`mcp.servers`, `type: local`, array `command`) |

## Missing capability

If OpenCode has no browser or mail MCP server connected, the run cannot submit applications. Say so
and stop; do not substitute ad-hoc HTTP scraping for the portal.
