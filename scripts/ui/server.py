#!/usr/bin/env python
"""Localhost-only control UI for the job agent. Holds no credentials."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

ROOT = Path(__file__).resolve().parents[2]
WEB = ROOT / "web" / "index.html"
PYTHON = sys.executable


def run(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([PYTHON, *args], cwd=ROOT, capture_output=True, text=True, check=False)


def boot() -> dict:
    result = run("scripts/runtime/boot.py")
    if result.returncode != 0:
        return {"ok": False, "error": result.stderr.strip() or "boot failed"}
    return {"ok": True, "brief": json.loads(result.stdout.strip() or "{}")}


def apply_choices() -> dict:
    result = run("scripts/runtime/state.py", "get", "apply_choices")
    if result.returncode != 0:
        return {}
    try:
        value = json.loads(result.stdout.strip() or "{}")
        return value if isinstance(value, dict) else {}
    except ValueError:
        return {}


def jobs() -> list[dict]:
    choices = apply_choices()
    current = ROOT / "data" / "applications" / "current"
    rows = []
    if not current.is_dir():
        return rows
    for folder in sorted(p for p in current.iterdir() if p.is_dir()):
        jd = folder / "Job.md"
        if not jd.exists():
            legacy = folder / "job-description.md"
            jd = legacy if legacy.exists() else jd
        pdfs = sorted(folder.glob("*_Resume.pdf"))
        covers = sorted(folder.glob("*_CoverLetter.pdf"))
        resume = pdfs[0].name if pdfs else None
        cover = covers[0].name if covers else None
        rows.append({
            "key": folder.name,
            "company": folder.name.split("_")[0],
            "has_jd": jd.exists(),
            "resume": resume,
            "cover": cover,
            "ready": bool(jd.exists() and resume and cover),
            "choice": choices.get(folder.name),
        })
    return rows


def set_mode(mode: str) -> dict:
    if mode not in {"running", "stopped"}:
        return {"ok": False, "error": "invalid mode"}
    if mode == "running":
        init = run("scripts/runtime/tracker.py", "init")
        if init.returncode != 0:
            return {"ok": False, "error": init.stdout.strip() or init.stderr.strip() or "tracker init failed"}
    result = run("scripts/runtime/checkpoint.py", "set-mode", mode)
    return {
        "ok": result.returncode == 0,
        "output": (result.stdout + result.stderr).strip(),
        "brief": boot().get("brief", {}),
    }


def set_choice(key: str, choice: str) -> dict:
    if choice not in {"manual", "agent"} or not key or "/" in key or "\\" in key:
        return {"ok": False, "error": "invalid job key or choice"}
    choices = apply_choices()
    choices[key] = choice
    payload = {"apply_choices": choices}
    handle, name = tempfile.mkstemp(prefix="choice-", suffix=".json", dir=str(ROOT / "data" / "state"))
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            json.dump(payload, stream)
        result = run("scripts/runtime/checkpoint.py", "save", "--file", name)
        return {"ok": result.returncode == 0, "output": (result.stdout + result.stderr).strip(), "choice": choice}
    finally:
        Path(name).unlink(missing_ok=True)


def tracker_summary() -> dict:
    result = run("scripts/runtime/tracker.py", "summary")
    if result.returncode != 0:
        return {"ok": False, "summary": {"total": 0, "by_status": {},
                                         "responses": [], "followups_due": []}}
    try:
        payload = json.loads(result.stdout.strip() or "{}")
    except ValueError:
        payload = {}
    return {"ok": True, "summary": payload}


def queue_rows() -> dict:
    result = run("scripts/runtime/state.py", "get", "queue")
    if result.returncode != 0:
        return {"ok": True, "queue": []}
    try:
        value = json.loads(result.stdout.strip() or "[]")
    except ValueError:
        value = []
    return {"ok": True, "queue": value if isinstance(value, list) else []}


def maintenance(kind: str) -> dict:
    if kind == "validate":
        command = ("scripts/maintenance/validate_all.py", "--verbose")
    elif kind == "dry-run":
        command = ("scripts/maintenance/dry_run.py", "--verbose")
    else:
        return {"ok": False, "output": "unknown check"}
    result = run(*command)
    output = (result.stdout + result.stderr).strip()
    return {"ok": result.returncode == 0, "output": output[-4000:]}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        return

    def _send(self, status: int, body: bytes, content_type: str):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, payload: dict, status: int = 200):
        self._send(status, json.dumps(payload, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def do_GET(self):
        path = urlparse(self.path).path
        if path in {"/", "/index.html"}:
            self._send(200, WEB.read_bytes(), "text/html; charset=utf-8")
        elif path == "/api/state":
            self._json(boot())
        elif path == "/api/jobs":
            self._json({"ok": True, "jobs": jobs()})
        elif path == "/api/tracker":
            self._json(tracker_summary())
        elif path == "/api/queue":
            self._json(queue_rows())
        else:
            self._json({"ok": False, "error": "not found"}, 404)

    def do_POST(self):
        path = urlparse(self.path).path
        length = int(self.headers.get("Content-Length", "0") or 0)
        raw = self.rfile.read(length) if length else b"{}"
        try:
            payload = json.loads(raw.decode("utf-8") or "{}")
        except ValueError:
            self._json({"ok": False, "error": "invalid JSON"}, 400)
            return
        if path == "/api/start":
            self._json(set_mode("running"))
        elif path == "/api/stop":
            self._json(set_mode("stopped"))
        elif path.startswith("/api/jobs/"):
            key = unquote(path.removeprefix("/api/jobs/")).strip("/")
            self._json(set_choice(key, str(payload.get("choice", ""))))
        elif path == "/api/validate":
            self._json(maintenance("validate"))
        elif path == "/api/dry-run":
            self._json(maintenance("dry-run"))
        else:
            self._json({"ok": False, "error": "not found"}, 404)


def main() -> int:
    port = int(os.environ.get("JOB_AGENT_UI_PORT", "8765"))
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"job-agent UI: http://127.0.0.1:{port}/")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
