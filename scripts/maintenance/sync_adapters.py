#!/usr/bin/env python
"""Generate the OpenCode configuration from the canonical `agent/` sources.

OpenCode is the only supported environment. `opencode.jsonc` is generated: the skill folder
comes from `agent/skills/` and the MCP servers from `agent/mcp.json`. The written file is
disposable; edit the canonical sources instead.

    python scripts/maintenance/sync_adapters.py            # write the config
    python scripts/maintenance/sync_adapters.py --check    # verify, exit 1 on drift
    python scripts/maintenance/sync_adapters.py --verbose  # list every generated file
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_RUNTIME_DIR = ROOT / "scripts" / "runtime"
if str(_RUNTIME_DIR) not in sys.path:
    sys.path.append(str(_RUNTIME_DIR))
import cli_privacy  # noqa: E402
CANON_MCP = ROOT / "agent" / "mcp.json"

MARKER = "GENERATED - do not edit"


def mcp_servers() -> dict:
    return json.loads(CANON_MCP.read_text(encoding="utf-8"))["servers"]


def render() -> dict[Path, str]:
    """Every generated path -> exact expected text."""
    local = {
        name: {"type": "local", "command": [server["command"], *server["args"]]}
        for name, server in mcp_servers().items()
    }
    config = {
        "$schema": "https://opencode.ai/config.json",
        "$comment": f"{MARKER}. Source: agent/mcp.json + agent/skills/",
        "skills": ["./agent/skills"],
        "mcp": {"servers": local},
    }
    return {ROOT / "opencode.jsonc": json.dumps(config, indent=2) + "\n"}


@cli_privacy.redact_io
def main(argv: list[str] | None = None) -> int:
    parser = cli_privacy.RedactingArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="verify the config, write nothing")
    parser.add_argument("--verbose", action="store_true", help="list every generated file")
    args = parser.parse_args(argv)

    expected = render()
    drift: list[str] = []
    written: list[str] = []

    for path, text in sorted(expected.items()):
        current = path.read_text(encoding="utf-8") if path.is_file() else None
        rel = str(path.relative_to(ROOT)).replace("\\", "/")
        if current == text:
            continue
        drift.append(rel)
        if not args.check:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8", newline="\n")
            written.append(rel)

    payload = {
        "ok": not drift,
        "mode": "check" if args.check else "write",
        "generated": len(expected),
        "changed": len(drift),
    }
    if args.verbose:
        payload["files"] = sorted(written or drift)
    print(json.dumps(payload, separators=(",", ":")))

    if args.check and drift:
        for rel in drift[:20]:
            print(f"drift: {rel}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(cli_privacy.run_safely(main))
