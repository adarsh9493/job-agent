#!/usr/bin/env python
"""Validate the native OpenCode-only configuration and agent contracts."""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MCP_REQUIRED = {"context7", "filesystem", "github", "gmail", "playwright", "sequential-thinking"}
AGENTS = {
    "orchestrator": "primary",
    "job-search": "subagent",
    "tailoring": "subagent",
    "apply-decision": "subagent",
    "data": "subagent",
    "feedback": "subagent",
    "interview-prep": "subagent",
}
SKILLS = {
    "application-fill", "company-research", "interview-prep", "job-search", "onboarding",
    "portal-login", "session-control", "tailoring", "tracker",
}
LEGACY = [
    "CLAUDE.md", ".mcp.json", "agent/mcp.json", "scripts/maintenance/sync_adapters.py",
    ".claude", ".github/skills", ".github/copilot-instructions.md", ".vscode/mcp.json",
]


def config():
    text = (ROOT / "opencode.jsonc").read_text(encoding="utf-8")
    text = re.sub(r"(?m)^\s*//.*$", "", text)
    return json.loads(text)


def check() -> list[str]:
    errors = []
    cfg = config()
    servers = cfg.get("mcp", {}).get("servers", {})
    if set(servers) != MCP_REQUIRED:
        errors.append(f"mcp servers must be {sorted(MCP_REQUIRED)}, got {sorted(servers)}")
    playwright = servers.get("playwright", {}).get("command", [])
    if not any(arg.startswith("@playwright/mcp@") for arg in playwright):
        errors.append("playwright MCP must be pinned")
    if any("@latest" in arg for arg in playwright):
        errors.append("playwright MCP must not use @latest")
    gmail = servers.get("gmail", {})
    if gmail.get("type") != "remote" or gmail.get("url") != "https://gmailmcp.googleapis.com/mcp/v1":
        errors.append("gmail MCP must be the official remote endpoint")
    gauth = gmail.get("oauth", {})
    if gauth.get("client_id") != "{env:GMAIL_MCP_CLIENT_ID}":
        errors.append("gmail OAuth client_id must come from GMAIL_MCP_CLIENT_ID env")
    if gauth.get("client_secret") != "{env:GMAIL_MCP_CLIENT_SECRET}":
        errors.append("gmail OAuth client_secret must come from GMAIL_MCP_CLIENT_SECRET env")
    if "gmail.readonly" not in gauth.get("scope", ""):
        errors.append("gmail OAuth scope must include gmail.readonly")
    if cfg.get("skills") != ["./agent/skills"]:
        errors.append("skills must point to ./agent/skills")

    for name, mode in AGENTS.items():
        path = ROOT / ".opencode" / "agent" / f"{name}.md"
        if not path.is_file():
            errors.append(f"missing agent file: {name}")
            continue
        text = path.read_text(encoding="utf-8")
        if not re.search(rf"^description:\s*\S.*$", text, re.MULTILINE):
            errors.append(f"{name} has no description")
        if not re.search(rf"^mode:\s*{mode}\s*$", text, re.MULTILINE):
            errors.append(f"{name} must have mode {mode}")

    folders = {p.name for p in (ROOT / "agent" / "skills").iterdir() if p.is_dir()}
    if folders != SKILLS:
        errors.append(f"skill folders mismatch: {folders ^ SKILLS}")

    for rel in LEGACY:
        if (ROOT / rel).exists():
            errors.append(f"legacy adapter still present: {rel}")

    rules = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
    for phrase in ("Apply manually", "Agent applies", "data", "MCP scope", "start", "Stop"):
        if phrase not in rules:
            errors.append(f"AGENTS.md missing routing phrase: {phrase}")

    forbidden = re.compile(r"claude|copilot|vs code|vscode|codex|gemini|chatgpt", re.IGNORECASE)
    for path in [ROOT / "AGENTS.md", *sorted((ROOT / "agent" / "skills").rglob("*.md"))]:
        hits = forbidden.findall(path.read_text(encoding="utf-8"))
        if hits:
            errors.append(f"{path.relative_to(ROOT)} names a legacy harness: {hits}")
    return errors


def main() -> int:
    errors = check()
    print(json.dumps({"ok": not errors, "errors": errors}, separators=(",", ":")))
    return 0 if not errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
