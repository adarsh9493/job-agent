#!/usr/bin/env python
"""Localhost-only control UI for the job agent. Holds no credentials."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import threading
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = Path(__file__).resolve().parents[1]
for _helper in (SCRIPTS / "runtime", SCRIPTS / "scan"):
    if str(_helper) not in sys.path:
        sys.path.insert(0, str(_helper))
import fresh_scan  # noqa: E402
import sweep  # noqa: E402

WEB = ROOT / "web" / "index.html"
DIAGRAM = ROOT / "web" / "block-diagram.html"
PYTHON = sys.executable
SEARCH_FOCI = ("all", "ivi", "test", "adas", "autonomy", "hil")
JOB_LIMIT = 12
SEARCH_BATCH_SIZE = 8
SEARCH_RESULT_LIMIT = 40
WATCH_ORDER = {"positive": 0, "action": 1, "pending": 2, "prepared": 3}
_SEARCH_LOCK = threading.Lock()
_SEARCH_JOB = {"status": "idle", "started_at": "", "finished_at": "",
               "progress": "No search has been run yet.", "done": 0, "total": 0,
               "error": "", "scanned": [], "candidates": []}


def run(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([PYTHON, *args], cwd=ROOT, capture_output=True, text=True, check=False)


def last_checkpoint() -> str:
    path = ROOT / "data" / "state" / "state.json"
    try:
        state = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return ""
    return str(state.get("last_updated") or "")


def _jsonc_model(path: Path) -> str:
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError:
        return ""
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    text = re.sub(r"(?m)^\s*//.*$", "", text)
    match = re.search(r'"model"\s*:\s*"([^"]+)"', text)
    return match.group(1).strip() if match else ""


def configured_model() -> dict:
    """Report the configured default model without exposing any credentials."""
    candidates = [
        ("user global", Path.home() / ".config" / "opencode" / "opencode.json"),
        ("user global", Path.home() / ".config" / "opencode" / "opencode.jsonc"),
        ("project", ROOT / "opencode.json"),
        ("project", ROOT / "opencode.jsonc"),
        ("project (.opencode)", ROOT / ".opencode" / "opencode.json"),
        ("project (.opencode)", ROOT / ".opencode" / "opencode.jsonc"),
    ]
    model, source = "", ""
    for label, path in candidates:
        value = _jsonc_model(path)
        if value:
            model, source = value, label
    valid = bool(model) and "/" in model and not re.search(
        r"your[-_]|example|placeholder|existing", model, flags=re.I
    )
    return {"model": model, "source": source, "valid": valid}


def boot() -> dict:
    result = run("scripts/runtime/boot.py")
    if result.returncode != 0:
        return {"ok": False, "error": result.stderr.strip() or "boot failed"}
    return {
        "ok": True,
        "brief": json.loads(result.stdout.strip() or "{}"),
        "last_checkpoint": last_checkpoint(),
        "model": configured_model(),
    }


def apply_choices() -> dict:
    result = run("scripts/runtime/state.py", "get", "apply_choices")
    if result.returncode != 0:
        return {}
    try:
        value = json.loads(result.stdout.strip() or "{}")
        return value if isinstance(value, dict) else {}
    except ValueError:
        return {}


def search_focus() -> str:
    result = run("scripts/runtime/state.py", "get", "search_focus")
    if result.returncode != 0:
        return "all"
    try:
        value = json.loads(result.stdout.strip() or '""')
    except ValueError:
        value = ""
    return value if value in SEARCH_FOCI else "all"


def set_focus(focus: str) -> dict:
    if focus not in SEARCH_FOCI:
        return {"ok": False, "error": "invalid search focus"}
    state_dir = ROOT / "data" / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    if not (state_dir / "state.json").exists():
        init = run("scripts/runtime/checkpoint.py", "init")
        if init.returncode != 0:
            return {"ok": False, "error": _output(init) or "checkpoint init failed"}
    payload = {"search_focus": focus}
    handle, name = tempfile.mkstemp(prefix="focus-", suffix=".json", dir=str(state_dir))
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            json.dump(payload, stream)
        result = run("scripts/runtime/checkpoint.py", "save", "--file", name)
        return {"ok": result.returncode == 0,
                "output": (result.stdout + result.stderr).strip(), "focus": focus}
    finally:
        Path(name).unlink(missing_ok=True)


def _now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def state_value(path: str):
    """Read one checkpoint field through the runtime helper (never directly)."""
    result = run("scripts/runtime/state.py", "get", path)
    if result.returncode != 0:
        return None
    try:
        return json.loads(result.stdout.strip() or "null")
    except ValueError:
        return None


def save_state(payload: dict) -> dict:
    """Persist a partial checkpoint through the data-owned save helper."""
    state_dir = ROOT / "data" / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    handle, name = tempfile.mkstemp(prefix="ui-", suffix=".json", dir=str(state_dir))
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            json.dump(payload, stream)
        result = run("scripts/runtime/checkpoint.py", "save", "--file", name)
        return {"ok": result.returncode == 0, "output": _output(result)}
    finally:
        Path(name).unlink(missing_ok=True)


def search_plan() -> list[dict]:
    """Ordered companies from the saved cursor, with scanner and interview flags."""
    try:
        entries = sweep.plan()
    except (OSError, ValueError, TypeError):
        return []
    rows = []
    for entry in entries:
        company = str(entry.get("company") or "")
        key = sweep.key(company)
        rows.append({
            "company": company,
            "key": key,
            "index": int(entry.get("idx") or 0),
            "adapter": bool(fresh_scan.BOARDS.get(key)),
            "blocked": bool(entry.get("interview_blocked")),
            "reason": str(entry.get("interview_reason") or ""),
        })
    return rows


def search_snapshot() -> dict:
    """Read-only view of the last search, the live scan job, and the next batch."""
    brief = boot().get("brief", {})
    last = state_value("last_search")
    last = last if isinstance(last, dict) else {}
    with _SEARCH_LOCK:
        job = dict(_SEARCH_JOB)
    candidates = job.get("candidates") or last.get("candidates") or []
    summary = {key: value for key, value in last.items() if key != "candidates"}
    plan = [row for row in search_plan() if not row["blocked"] and row["adapter"]]
    return {
        "ok": True,
        "search": {
            "focus": search_focus(),
            "cursor": str(brief.get("cursor") or ""),
            "next": str(brief.get("next") or ""),
            "last_run": summary or None,
            "candidates": candidates[:SEARCH_RESULT_LIMIT],
            "job": job,
            "batch": plan[:SEARCH_BATCH_SIZE],
        },
    }


def start_search() -> dict:
    """Open a supervised run if needed, then scan one batch in the background."""
    with _SEARCH_LOCK:
        if _SEARCH_JOB["status"] == "running":
            return {"ok": False, "error": "A search is already running."}
    brief = boot().get("brief", {})
    if brief.get("mode") != "running":
        opened = set_mode("running")
        if not opened.get("ok"):
            return opened
    focus = search_focus()
    batch = [row for row in search_plan() if not row["blocked"] and row["adapter"]]
    batch = batch[:SEARCH_BATCH_SIZE]
    if not batch:
        return {"ok": False, "error": "No scannable company is available at the cursor."}
    with _SEARCH_LOCK:
        _SEARCH_JOB.update({
            "status": "running", "started_at": _now(), "finished_at": "",
            "progress": f"Starting {len(batch)} companies…", "done": 0,
            "total": len(batch), "error": "", "scanned": [], "candidates": [],
        })
    threading.Thread(target=_run_search_batch, args=(batch, focus), daemon=True).start()
    return {"ok": True, "focus": focus,
            "companies": [row["company"] for row in batch]}


def _dedupe_candidates(rows: list[dict]) -> list[dict]:
    seen, out = set(), []
    for row in rows:
        url = str(row.get("url") or "").strip()
        fingerprint = (url or f"{row.get('company')}|{row.get('title')}").lower()
        if fingerprint in seen:
            continue
        seen.add(fingerprint)
        out.append(row)
    return out


def _run_search_batch(batch: list[dict], focus: str) -> None:
    """Scanner-only batch; no browser page, no applications, no direct data writes."""
    scanned, unreachable, errors, candidates = [], [], [], []
    for position, row in enumerate(batch, 1):
        with _SEARCH_LOCK:
            _SEARCH_JOB["progress"] = f"Scanning {row['company']} ({position}/{len(batch)})"
        result = run("scripts/scan/fresh_scan.py", "--company", row["key"],
                     "--focus", focus, "--json")
        if result.returncode != 0:
            errors.append(f"{row['company']}: {_output(result) or 'scan failed'}")
            continue
        try:
            payload = json.loads(result.stdout.strip().splitlines()[-1])
        except (ValueError, IndexError):
            errors.append(f"{row['company']}: unreadable scanner output")
            continue
        for entry in payload.get("companies") or []:
            if entry.get("status") == "unreachable":
                unreachable.append(row["company"])
            for candidate in entry.get("candidates") or []:
                candidates.append({"company": row["company"], **candidate})
        scanned.append(row["company"])
        with _SEARCH_LOCK:
            _SEARCH_JOB["done"] = position
            _SEARCH_JOB["scanned"] = list(scanned)
            _SEARCH_JOB["candidates"] = _dedupe_candidates(candidates)

    candidates = _dedupe_candidates(candidates)
    plan = search_plan()
    next_row = None
    last_key = batch[-1]["key"]
    for index, row in enumerate(plan):
        if row["key"] == last_key:
            next_row = next((item for item in plan[index + 1:]
                             if not item["blocked"] and item["adapter"]), None)
            break
    saved = save_state({
        "last_search": {
            "at": _now(), "focus": focus, "scanned": scanned,
            "candidate_count": len(candidates), "unreachable": unreachable,
            "errors": errors[:5], "next_cursor": (next_row or {}).get("company", ""),
            "candidates": candidates[:SEARCH_RESULT_LIMIT],
        },
    })
    if next_row:
        moved = save_state({
            "search_cursor": {"company": next_row["company"], "index": next_row["index"]},
            "sweep": {"cursor": next_row["company"]},
        })
        saved = {"ok": saved["ok"] and moved["ok"],
                 "output": (saved["output"] + " " + moved["output"]).strip()}
    with _SEARCH_LOCK:
        _SEARCH_JOB.update({
            "status": "done" if saved["ok"] and not errors else "error",
            "finished_at": _now(),
            "progress": (f"Scanned {len(scanned)} companies · {len(candidates)} candidates"
                         + (f" · {len(errors)} errors" if errors else "")),
            "error": (saved["output"] if not saved["ok"] else "; ".join(errors))[:400],
            "scanned": scanned, "candidates": candidates,
        })


def _norm(value) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(value or "").lower())


def _job_title(folder: Path) -> str:
    jd = folder / "Job.md"
    if not jd.exists():
        legacy = folder / "job-description.md"
        jd = legacy if legacy.exists() else jd
    try:
        for line in jd.read_text(encoding="utf-8", errors="replace").splitlines()[:40]:
            if line.startswith("# "):
                return line[2:].strip()
    except OSError:
        pass
    return ""


def _status_lookup(summary: dict) -> dict:
    lookup = {}
    for row in summary.get("job_status") or []:
        company = _norm(row.get("company"))
        if not company:
            continue
        job_id = str(row.get("job_id") or "").strip()
        title = _norm(row.get("title"))
        if job_id:
            lookup[(company, job_id)] = row
        if title:
            lookup[(company, title)] = row
    return lookup


def jobs() -> list[dict]:
    """Prepared jobs that still need attention, capped so the UI stays readable."""
    choices = apply_choices()
    tracker = tracker_summary().get("summary") or {}
    lookup = _status_lookup(tracker)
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
        company = folder.name.split("_")[0]
        title = _job_title(folder)
        job_id = folder.name.split("_", 1)[1] if "_" in folder.name else ""
        match = lookup.get((_norm(company), job_id)) or lookup.get(
            (_norm(company), _norm(title)))
        reason = str((match or {}).get("reason") or "prepared")
        if reason not in WATCH_ORDER:
            continue
        rows.append({
            "key": folder.name,
            "company": company,
            "title": title,
            "status": (match or {}).get("status") or "",
            "watch_reason": reason,
            "has_jd": jd.exists(),
            "resume": resume,
            "cover": cover,
            "ready": bool(jd.exists() and resume and cover),
            "choice": choices.get(folder.name),
        })
    rows.sort(key=lambda row: (WATCH_ORDER.get(row["watch_reason"], 9),
                               _norm(row["company"]), _norm(row["key"])))
    return rows[:JOB_LIMIT]


def _output(result: subprocess.CompletedProcess) -> str:
    return (result.stdout + result.stderr).strip()


def _release_lock() -> None:
    run("scripts/runtime/checkpoint.py", "release")


def _has_saved_cursor(state_path: Path) -> bool:
    try:
        state = json.loads(state_path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return False
    company = str((state.get("search_cursor") or {}).get("company") or "").strip()
    sweep_cursor = str((state.get("sweep") or {}).get("cursor") or "").strip()
    return bool(company and sweep_cursor)


def initial_cursor() -> tuple[str, int]:
    """Read the first non-blocked approved company from the scanner plan."""
    result = run("scripts/runtime/sweep.py", "--next")
    if result.returncode != 0:
        return "", 0
    try:
        payload = json.loads(result.stdout.strip() or "{}")
    except ValueError:
        return "", 0
    company = str(payload.get("next") or "").strip()
    index = payload.get("index")
    return company, index if isinstance(index, int) and index >= 0 else 0


def prepare_checkpoint() -> tuple[bool, str]:
    """Follow the documented start contract before a run may be opened."""
    state_path = ROOT / "data" / "state" / "state.json"
    created = False
    if not state_path.exists():
        result = run("scripts/runtime/checkpoint.py", "init")
        if result.returncode != 0:
            return False, _output(result) or "checkpoint init failed"
        created = True

    # Seed both cursor fields before validation: a half-initialized cursor is
    # itself a validation error, so repair must come first.
    if not _has_saved_cursor(state_path):
        company, index = initial_cursor()
        if not company:
            return False, "no approved company is available to initialize the sweep cursor"
        for path, value in (
            ("search_cursor.company", company),
            ("search_cursor.index", str(index)),
            ("sweep.cursor", company),
        ):
            result = run("scripts/runtime/state.py", "set", path, value)
            if result.returncode != 0:
                return False, _output(result) or f"could not initialize {path}"

    if not created:
        result = run("scripts/runtime/migrate_state.py", "--apply")
        if result.returncode != 0:
            return False, _output(result) or "state migration failed"
    result = run("scripts/runtime/checkpoint.py", "validate")
    if result.returncode != 0:
        return False, _output(result) or "checkpoint validation failed"
    return True, ""


def set_mode(mode: str) -> dict:
    if mode not in {"running", "stopped"}:
        return {"ok": False, "error": "invalid mode"}
    if mode == "running":
        ok, error = prepare_checkpoint()
        if not ok:
            return {"ok": False, "error": error, "brief": boot().get("brief", {})}
        result = run("scripts/runtime/tracker.py", "init")
        if result.returncode != 0:
            return {"ok": False, "error": _output(result) or "tracker init failed",
                    "brief": boot().get("brief", {})}
    result = run("scripts/runtime/checkpoint.py", "set-mode", mode)
    output = _output(result)
    if result.returncode != 0:
        if mode == "running":
            _release_lock()
        return {"ok": False, "error": output or f"could not set mode {mode}",
                "output": output, "brief": boot().get("brief", {})}
    if mode == "stopped":
        _release_lock()
        check = run("scripts/runtime/checkpoint.py", "validate", "--expected-mode", "stopped")
        if check.returncode != 0:
            return {"ok": False, "error": _output(check) or "checkpoint validation failed",
                    "output": output, "brief": boot().get("brief", {})}
    return {"ok": True, "output": output, "brief": boot().get("brief", {})}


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
        elif path in {"/block-diagram.html", "/agent-block-diagram"}:
            self._send(200, DIAGRAM.read_bytes(), "text/html; charset=utf-8")
        elif path == "/api/state":
            self._json(boot())
        elif path == "/api/jobs":
            self._json({"ok": True, "jobs": jobs()})
        elif path == "/api/tracker":
            self._json(tracker_summary())
        elif path == "/api/queue":
            self._json(queue_rows())
        elif path == "/api/search":
            self._json(search_snapshot())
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
        elif path == "/api/focus":
            self._json(set_focus(str(payload.get("focus", ""))))
        elif path == "/api/search/start":
            self._json(start_search())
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
