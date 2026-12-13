#!/usr/bin/env python
"""Localhost-only control UI for the job agent. Holds no credentials."""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = Path(__file__).resolve().parents[1]
for _helper in (SCRIPTS / "runtime", SCRIPTS / "scan", SCRIPTS / "tailoring"):
    if str(_helper) not in sys.path:
        sys.path.append(str(_helper))
from paths import DATA  # noqa: E402
import checkpoint  # noqa: E402
import company_policy  # noqa: E402
import discovery  # noqa: E402
import fetch_jd  # noqa: E402
import fresh_scan  # noqa: E402
import jd_gates  # noqa: E402
import jd_scan  # noqa: E402
import jd_score  # noqa: E402
import prepare_job  # noqa: E402
import sweep  # noqa: E402

WEB = ROOT / "web" / "index.html"
PYTHON = sys.executable
SERVER_BUILD = "2026-12-01-ui15"
SEARCH_FOCI = fresh_scan.ROLE_FOCI
DEFAULT_FOCUS = fresh_scan.DEFAULT_FOCUS
JOB_LIMIT = 50
SEARCH_RESULT_LIMIT = 80
SEARCH_SCAN_VERSION = 2
TIER_RANK = {"Strong": 0, "Stretch": 1, "Adjacent": 2}
SCORED_FIELDS = ("tier", "score", "alignment", "overlap", "matched", "gaps", "evidence",
                 "jd_status", "jd_method", "jd_attempts", "jd_reason", "provisional",
                 "limited_evidence",
                 "penalties", "themes", "date_source", "location_unknown", "multi_location")
WATCH_ORDER = {"positive": 0, "action": 1, "pending": 2, "prepared": 3}
TAILOR_ORDER = {"ready": 0, "tailoring": 1, "queued": 2, "needs_attention": 3, "error": 4}
_SEARCH_LOCK = threading.Lock()
_TAILOR_LOCK = threading.RLock()
_TAILOR_BATCH = {"running": False, "index": 0, "total": 0, "current": ""}
_TAILOR_BATCH_LOCK = threading.Lock()
_APPLY_BATCH = {"running": False, "index": 0, "total": 0, "current": "",
                "stop_requested": False}
_APPLY_BATCH_LOCK = threading.Lock()
_APPLY_ANSWER = {"event": threading.Event(), "job": "", "questions": []}
_APPLY_LOCK = threading.Lock()
_SEARCH_JOB = {"status": "idle", "started_at": "", "finished_at": "",
               "progress": "No search has been run yet.", "done": 0, "total": 0,
               "error": "", "run_id": "", "baseline": False, "scanned": [],
               "remaining": [], "candidates": [], "held": [], "funnel": []}


def run(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([PYTHON, *args], cwd=ROOT, capture_output=True, text=True, check=False)


_STATE_CACHE = {"key": None, "payload": {}}
_PROFILE_CACHE = {"key": None, "payload": {}}


def _read_state() -> dict:
    """One read-and-close of state.json, cached until the file changes.

    Readers never keep the file open, so an atomic replace can always complete.
    """
    path = DATA / "state" / "state.json"
    try:
        stat = path.stat()
    except OSError:
        return {}
    key = (stat.st_mtime_ns, stat.st_size)
    if _STATE_CACHE["key"] != key:
        try:
            payload = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            return {}
        _STATE_CACHE["payload"] = payload if isinstance(payload, dict) else {}
        _STATE_CACHE["key"] = key
    return _STATE_CACHE["payload"]


def _state_get(path: str, default=None):
    node = _read_state()
    for part in [p for p in str(path).split(".") if p]:
        if isinstance(node, dict):
            if part not in node:
                return default
            node = node[part]
        elif isinstance(node, list):
            try:
                node = node[int(part)]
            except (ValueError, IndexError):
                return default
        else:
            return default
    return default if node is None else node


def _profile_payload() -> dict:
    """Read profile.json once per change; never held open."""
    path = DATA / "profile" / "profile.json"
    try:
        stat = path.stat()
    except OSError:
        return {}
    key = (stat.st_mtime_ns, stat.st_size)
    if _PROFILE_CACHE["key"] != key:
        try:
            payload = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            return {}
        _PROFILE_CACHE["payload"] = payload if isinstance(payload, dict) else {}
        _PROFILE_CACHE["key"] = key
    return _PROFILE_CACHE["payload"]


def last_checkpoint() -> str:
    return str(_read_state().get("last_updated") or "")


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


_REAP_AT = [0.0]


def _reap_stale_lock() -> dict:
    """Release a lease whose PID is dead; at most once every five seconds."""
    now = time.monotonic()
    if now - _REAP_AT[0] < 5:
        return {"reaped": False, "reason": "checked recently"}
    _REAP_AT[0] = now
    try:
        result = checkpoint.reap_stale_lock()
    except Exception as error:  # never let lock housekeeping break a request
        return {"reaped": False, "error": str(error)}
    if result.get("reaped"):
        _ui_log("stale_lock_reaped", pid=result.get("pid"), mode=result.get("mode"))
    return result


def boot() -> dict:
    _reap_stale_lock()
    result = run("scripts/runtime/boot.py")
    if result.returncode != 0:
        return {"ok": False, "error": result.stderr.strip() or "boot failed"}
    return {
        "ok": True,
        "brief": json.loads(result.stdout.strip() or "{}"),
        "last_checkpoint": last_checkpoint(),
        "model": configured_model(),
    }


def search_focus() -> str:
    value = _state_get("search_focus", "")
    return value if value in SEARCH_FOCI else DEFAULT_FOCUS


def set_focus(focus: str) -> dict:
    if focus not in SEARCH_FOCI:
        return {"ok": False, "error": "invalid search focus"}
    state_dir = DATA / "state"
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


def state_value(path: str, default=None):
    """Read one cached checkpoint field (never holds the file open)."""
    return _state_get(path, default)


def save_state(payload: dict) -> dict:
    """Persist a partial checkpoint through the data-owned save helper."""
    state_dir = DATA / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    handle, name = tempfile.mkstemp(prefix="ui-", suffix=".json", dir=str(state_dir))
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            json.dump(payload, stream)
        result = run("scripts/runtime/checkpoint.py", "save", "--file", name)
        return {"ok": result.returncode == 0, "output": _output(result)}
    finally:
        Path(name).unlink(missing_ok=True)


def runtime_payload(script: str, command: str, payload: dict) -> dict:
    """Send a small JSON slice to a data-owned runtime helper."""
    state_dir = DATA / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    handle, name = tempfile.mkstemp(prefix=f"{command}-", suffix=".json", dir=str(state_dir))
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            json.dump(payload, stream, ensure_ascii=False)
        result = run(f"scripts/runtime/{script}.py", command, "--file", name)
        try:
            return json.loads(result.stdout.strip().splitlines()[-1] or "{}")
        except (ValueError, IndexError):
            return {"ok": result.returncode == 0, "output": _output(result)}
    finally:
        Path(name).unlink(missing_ok=True)


def search_plan() -> list[dict]:
    """Every approved company, with adapter and interview-block information."""
    brief = boot().get("brief", {})
    blocked = {}
    for name in brief.get("blocked") or []:
        blocked[sweep.key(str(name))] = str(name)
    rows = []
    for company in fresh_scan.approved_companies():
        key = str(company.get("key") or "")
        name = str(company.get("name") or key)
        specs = fresh_scan.BOARDS.get(key, []) + fresh_scan.BOARD_FIXES.get(key, [])
        rows.append({
            "company": name, "key": key, "index": int(company.get("index") or 0),
            "adapter": bool(specs), "blocked": key in blocked,
            "reason": blocked.get(key, ""),
            "importance": company_policy.importance(name),
            "business_line": company_policy.business_line(name),
            "verdict": str(company_policy.verdict_for(name).get("verdict") or "unverified"),
            "role_check": company_policy.requires_role_check(name),
        })
    return rows


def search_profile_payload() -> dict:
    profile = fresh_scan.search_profile
    return {"ok": True, "default": profile.DEFAULT,
            "options": [{"key": row.get("key"), "label": row.get("label")}
                        for row in profile.FOCUSES],
            "include_keywords": profile.INCLUDES,
            "exclude_keywords": profile.EXCLUDES}


def search_snapshot() -> dict:
    """Read-only view of the last full scan, the live job, and the coverage report."""
    brief = boot().get("brief", {})
    last = state_value("last_search")
    last = last if isinstance(last, dict) else {}
    with _SEARCH_LOCK:
        job = dict(_SEARCH_JOB)
    candidates = job.get("candidates") or last.get("candidates") or []
    skipped = state_value("skipped_candidates", {})
    skipped = skipped if isinstance(skipped, dict) else {}
    visible = []
    for row in candidates:
        key = str(row.get("key") or "")
        if key in skipped:
            continue
        stage = _best_stage(key, str(row.get("url") or ""))
        if stage.get("stage") in {"tailored", "applied_agent", "applied_manual"}:
            continue
        visible.append({**row, "stage": stage.get("stage") or "candidate",
                        "stage_error": stage.get("error") or ""})
    candidates = visible
    candidates.sort(key=lambda row: (TIER_RANK.get(str(row.get("tier") or ""), 3),
                                     1 if row.get("provisional") else 0,
                                     -(row.get("score") if isinstance(row.get("score"), (int, float))
                                       else 0)))
    near_misses = last.get("near_misses") or []
    near_misses = sorted(near_misses,
                         key=lambda row: -(row.get("score") if isinstance(row.get("score"), (int, float))
                                           else 0))
    if job.get("status") == "idle" and last.get("status") == "running":
        job["status"] = "interrupted"
        job["progress"] = (
            "Previous scan interrupted; Scan now resumes unfinished boards."
            if last.get("scan_version") == SEARCH_SCAN_VERSION
            else "Previous scan interrupted; Scan now restarts the full board scan."
        )
    held = state_value("held_roles", [])
    run_id = str(last.get("run_id") or "")
    funnel = [row for row in discovery.funnel_summary(limit=200).get("events", [])
              if not run_id or str(row.get("run_id") or "") == run_id][-120:]
    summary = {key: value for key, value in last.items() if key not in ("candidates", "funnel")}
    scan_summary = dict(last.get("summary") or {})
    if scan_summary:
        scan_summary["candidates"] = len(candidates)
    plan = search_plan()
    profile = jd_score.load_profile()
    themes = [str(theme.get("name") or "")
              for theme in (profile.get("vocabulary") or {}).get("themes") or []
              if theme.get("name")]
    profile_view = {
        "ready": bool(profile),
        "themes": themes,
        "band": str(profile.get("seniority_band") or ""),
        "target_terms": [str(row.get("term") or "")
                         for row in (profile.get("want") or {}).get("target_terms") or []
                         if str(row.get("source") or "") == "user" and row.get("term")],
    }
    return {
        "ok": True,
        "search": {
            "mode": "all-boards", "focus": search_focus(), "baseline": discovery.needs_baseline(),
            "cursor": str(brief.get("cursor") or ""),
            "next": str(brief.get("next") or ""),
            "last_run": summary or None,
            "candidates": candidates[:SEARCH_RESULT_LIMIT],
            "job": job,
            "plan": plan,
            "batch": plan[:SEARCH_RESULT_LIMIT],
            "coverage": last.get("coverage") or {},
            "scan_summary": scan_summary,
            "failed": last.get("failed") or [],
            "rejection_counts": last.get("rejection_counts") or {},
            "near_misses": near_misses[:60],
            "profile": profile_view,
            "funnel": funnel[-120:],
            "held": held if isinstance(held, list) else [],
            "proposals": company_policy.proposals(),
            "tailoring": tailoring_state(),
            "tailoring_batch": dict(_TAILOR_BATCH),
            "apply_batch": dict(_APPLY_BATCH),
        },
    }


def start_search(keys=None) -> dict:
    """Open a supervised run if needed, then scan every approved board in the background.

    `keys` retries only the boards that failed in the last run; anything else is a full scan.
    """
    with _SEARCH_LOCK:
        if _SEARCH_JOB["status"] == "running":
            return {"ok": False, "error": "A search is already running."}
    plan = search_plan()
    retry_keys = None
    if keys is not None:
        wanted = [str(key).strip() for key in keys if str(key).strip()]
        if not wanted:
            return {"ok": False, "error": "empty board list", "_status": 400}
        known = {row["key"] for row in plan}
        if any(key not in known for key in wanted):
            return {"ok": False, "error": "unknown board", "_status": 400}
        health = (state_value("last_search") or {}).get("board_health") or {}
        if any(health.get(key) != "unreachable" for key in wanted):
            return {"ok": False, "error": "board is not currently failed", "_status": 400}
        retry_keys = wanted
    brief = boot().get("brief", {})
    if brief.get("mode") != "running":
        opened = set_mode("running")
        if not opened.get("ok"):
            return opened
    focus = search_focus()
    if not plan:
        return {"ok": False, "error": "No approved companies are available to scan."}
    last = state_value("last_search")
    last = last if isinstance(last, dict) else {}
    resume_from = []
    if retry_keys is not None:
        resume_from = retry_keys
    elif (str(last.get("status") or "") in {"running", "interrupted"}
            and last.get("scan_version") == SEARCH_SCAN_VERSION):
        resume_from = [str(value) for value in last.get("resume_from") or [] if str(value)]
    baseline = discovery.needs_baseline()
    run_id = _now().replace(":", "-")
    selected = [row for row in plan if not resume_from or row["key"] in resume_from]
    blocked_map = {row["key"]: row["reason"] for row in plan if row["blocked"]}
    with _SEARCH_LOCK:
        _SEARCH_JOB.update({
            "status": "running", "started_at": _now(), "finished_at": "",
            "progress": ("One-time 30-day baseline…" if baseline else "Full board scan…"),
            "done": 0, "total": len(selected), "error": "", "run_id": run_id,
            "baseline": baseline, "scanned": [], "remaining": [r["key"] for r in selected],
            "candidates": [], "held": [], "funnel": [],
        })
    save_state({"last_search": {
        "at": _now(), "status": "running", "run_id": run_id, "focus": focus,
        "baseline": baseline, "resume_from": [r["key"] for r in selected],
        "done": 0, "total": len(selected), "scan_version": SEARCH_SCAN_VERSION,
    }})
    threading.Thread(target=_run_full_scan,
                     args=(run_id, focus, baseline, resume_from, blocked_map), daemon=True).start()
    return {"ok": True, "run_id": run_id, "focus": focus, "baseline": baseline,
            "companies": [row["company"] for row in selected]}


def _run_full_scan(run_id: str, focus: str, baseline: bool, resume_from: list[str],
                   blocked_map: dict[str, str]) -> None:
    """Scanner-only full scan; all data writes go through the discovery helper."""
    max_days = 30 if baseline else 7
    plan = fresh_scan.approved_companies()
    # Board health survives a retry run: read it before the run overwrites last_search.
    previous_health = (state_value("last_search") or {}).get("board_health") or {}
    previous_health = previous_health if isinstance(previous_health, dict) else {}
    completed: list[dict] = []
    candidates: list[dict] = []
    near_misses: list[dict] = []
    held: list[dict] = []
    funnel: list[dict] = []
    rejection_totals: dict[str, int] = {}
    recorded_ok = True

    def progress(done: int, total: int, remaining: list[str], entry: dict) -> None:
        nonlocal recorded_ok
        record = runtime_payload("discovery", "record-scan", {
            "run_id": run_id, "focus": focus, "baseline": baseline,
            "baseline_complete": baseline and not remaining,
            "interview_blocked": blocked_map, "companies": [entry],
        })
        if not record.get("ok"):
            recorded_ok = False
            raise RuntimeError(record.get("state_output") or "discovery record failed")
        completed.append(entry)
        scored = {str(row.get("key") or ""): row for row in entry.get("scored") or []}

        def merge(rows):
            out = []
            for row in rows or []:
                extra = scored.get(str(row.get("key") or ""))
                if extra:
                    row = {**row, **{field: extra[field] for field in SCORED_FIELDS
                                     if field in extra}}
                out.append(row)
            return out

        candidates.extend(merge(record.get("candidates")))
        held.extend(merge(record.get("held")))
        near_misses.extend(entry.get("near_misses") or [])
        for row in record.get("funnel") or []:
            row["category"] = entry.get("category", "")
            row["ats"] = (entry.get("adapter") or {}).get("type") or entry.get("ats", "")
            row["duration_s"] = entry.get("duration_s")
            row["jd_methods"] = (entry.get("counts") or {}).get("jd_methods") or {}
        funnel.extend(record.get("funnel") or [])
        for reason, count in (entry.get("rejection_counts") or {}).items():
            rejection_totals[str(reason)] = rejection_totals.get(str(reason), 0) + int(count or 0)
        scanned = [row.get("company") or row.get("key")
                   for row in completed if row.get("status") == "ok"]
        status = "running" if remaining else "done"
        with _SEARCH_LOCK:
            _SEARCH_JOB["done"] = done
            _SEARCH_JOB["total"] = total
            _SEARCH_JOB["progress"] = (f"Scanning approved boards ({done}/{total})"
                                       + (" · baseline" if baseline else ""))
            _SEARCH_JOB["remaining"] = remaining
            _SEARCH_JOB["scanned"] = scanned
            _SEARCH_JOB["candidates"] = candidates[-SEARCH_RESULT_LIMIT:]
            _SEARCH_JOB["held"] = held
            _SEARCH_JOB["funnel"] = funnel[-120:]
        saved = save_state({"last_search": {
            "at": _now(), "status": status, "run_id": run_id, "focus": focus,
            "baseline": baseline, "resume_from": remaining, "done": done, "total": total,
            "scan_version": SEARCH_SCAN_VERSION, "scanned": scanned,
            "candidate_count": len(candidates), "candidates": candidates[-SEARCH_RESULT_LIMIT:],
            "held": held, "funnel": funnel[-120:], "rejection_counts": rejection_totals,
            "near_misses": near_misses[-80:],
        }})
        if not saved.get("ok"):
            raise RuntimeError(saved.get("output") or "checkpoint progress save failed")

    try:
        report = jd_scan.scan_all(focus, max_days, baseline, resume_from, progress=progress)
        if not recorded_ok:
            raise RuntimeError("discovery record failed")
        scanned = [row.get("company") or row.get("key")
                   for row in report.get("companies") or [] if row.get("status") == "ok"]
        unreachable = [row.get("company") or row.get("key")
                       for row in report.get("companies") or []
                       if row.get("status") in {"no_adapter", "unreachable"}]
        health = {str(row.get("key") or ""): str(row.get("status") or "")
                  for row in report.get("companies") or []}
        health = {**previous_health, **health}
        names = {str(row.get("key") or ""): str(row.get("name") or row.get("key") or "")
                 for row in plan}
        failed = [{"key": key, "company": names.get(key, key)}
                  for key, status in health.items() if status == "unreachable"]
        coverage = report.get("coverage") or {}
        summary = dict(report.get("summary") or {})
        summary.update({
            "read": sum(1 for status in health.values() if status == "ok"),
            "total": len(plan),
            "no_adapter": sum(1 for status in health.values() if status == "no_adapter"),
            "failed": sum(1 for status in health.values() if status == "unreachable"),
            "candidates": len(candidates),
        })
        stages = job_stages()
        for candidate in candidates:
            key = str(candidate.get("key") or "")
            url = str(candidate.get("url") or "")
            current = _best_stage(key, url)
            if key and _stage_rank(current.get("stage")) < _stage_rank("tailored"):
                stages[key] = {
                    "stage": "candidate", "company": candidate.get("company"),
                    "title": candidate.get("title"), "url": url,
                    "updated_at": _now(),
                }
        saved = save_state({"last_search": {
            "at": _now(), "status": "done" if recorded_ok else "error",
            "run_id": run_id, "focus": focus, "baseline": baseline, "scanned": scanned,
            "candidate_count": len(candidates), "unreachable": unreachable,
            "errors": [] if recorded_ok else ["record failed"],
            "resume_from": [], "coverage": coverage,
            "candidates": candidates[:SEARCH_RESULT_LIMIT], "funnel": funnel[-120:],
            "held": held, "scan_version": SEARCH_SCAN_VERSION,
            "summary": summary, "failed": failed,
            "failed_keys": [row["key"] for row in failed],
            "board_health": health, "rejection_counts": rejection_totals,
            "near_misses": near_misses[-80:],
        }, "job_stages": stages})
        with _SEARCH_LOCK:
            _SEARCH_JOB.update({
                "status": "done" if saved["ok"] and recorded_ok else "error",
                "finished_at": _now(),
                "progress": (f"Scanned {len(scanned)} companies · {len(candidates)} candidates "
                             f"· {len(held)} held"
                             + (" · baseline" if baseline else "")),
                 "error": saved.get("output", "")[:400] if not saved["ok"] else "",
                "scanned": scanned, "remaining": [], "candidates": candidates,
                "held": held, "funnel": funnel[-120:], "summary": summary,
                "failed": failed,
            })
    except Exception as error:  # keep the checkpoint resumable
        save_state({"last_search": {"at": _now(), "status": "interrupted", "run_id": run_id,
                                    "focus": focus, "baseline": baseline,
                                    "scan_version": SEARCH_SCAN_VERSION, "error": str(error)}})
        with _SEARCH_LOCK:
            _SEARCH_JOB.update({"status": "error", "finished_at": _now(),
                                "progress": "Scan interrupted; the next click resumes remaining boards.",
                                "error": str(error)[:400]})


def prepare_candidate(payload: dict) -> dict:
    """Fetch one specific JD, then apply JD-only gates. No browsing or submit."""
    url = str(payload.get("url") or "")
    if not url:
        return {"ok": False, "error": "candidate has no posting URL"}
    jd = fetch_jd.fetch(url, payload.get("adapter") or None)
    if not jd.get("ok"):
        return {"ok": False, "error": jd.get("error", "JD fetch failed"), "jd": jd}
    gates = jd_gates.evaluate(jd.get("text", ""),
                              title_bucket=str(payload.get("title_bucket") or "in"))
    recorded = runtime_payload("discovery", "record-jd", {
        "run_id": payload.get("run_id", ""), "company": payload.get("company", ""),
        "key": payload.get("key", ""), "title": payload.get("title", ""),
        "pass": gates["pass"], "reason": gates["reason"],
    })
    queued = False
    if gates["pass"] and not gates["legal_block"]:
        existing = state_value("preparation_requests", [])
        rows = [row for row in existing if isinstance(row, dict)] if isinstance(existing, list) else []
        rows = [row for row in rows if row.get("key") != payload.get("key")]
        rows.append({"key": payload.get("key", ""), "company": payload.get("company", ""),
                     "title": payload.get("title", ""), "url": url,
                     "status": "pending", "at": _now()})
        queued = save_state({"preparation_requests": rows})["ok"]
    return {
        "ok": True,
        "jd": {"title": jd.get("title", ""), "url": jd.get("url", url)},
        "gates": gates, "recorded": recorded.get("ok", False), "queued": queued,
    }


def _tailoring_payload(payload: dict) -> dict:
    return {
        "company": str(payload.get("company") or "").strip(),
        "title": str(payload.get("title") or "").strip(),
        "url": str(payload.get("url") or "").strip(),
        "job_id": str(payload.get("job_id") or "").strip(),
        "location": str(payload.get("location") or "").strip(),
        "adapter": payload.get("adapter") or None,
        "title_bucket": str(payload.get("title_bucket") or "in"),
        "description": str(payload.get("description") or ""),
        "visa_sponsorship": str(payload.get("visa_sponsorship") or ""),
        "key": str(payload.get("key") or ""),
        "tier": str(payload.get("tier") or ""),
        "matched": list(payload.get("matched") or []),
        "gaps": list(payload.get("gaps") or []),
        "evidence": list(payload.get("evidence") or []),
    }


def start_tailoring(payload: dict) -> dict:
    """Start the tailoring worker for one scan candidate; safe to click twice."""
    data = _tailoring_payload(payload)
    if not data["company"] or not data["title"] or not data["url"]:
        return {"ok": False, "error": "candidate needs a company, title and posting URL"}
    folder = prepare_job.folder_name(data["company"], data["job_id"], data["url"])

    with _TAILOR_LOCK:
        rows = tailoring_state()
        record = rows.get(folder) or {}
        status = str(record.get("status") or "")
        if status in {"queued", "tailoring"}:
            if _TAILOR_BATCH.get("running") or not _tailoring_stale(record):
                return {"ok": True, "key": folder, "status": status,
                        "already_running": True}
        if status == "ready":
            docs = _ready_docs(_current() / folder) if (_current() / folder).is_dir() else {}
            if docs.get("ready"):
                return {"ok": True, "key": folder, "status": "ready", "already_tailored": True}
        if _already_tailored(folder, data["url"]):
            return {"ok": True, "key": folder, "status": "ready", "already_tailored": True}
        rows[folder] = {
            **record, "status": "queued", "stage": "Queued", "error": "",
            "company": data["company"], "title": data["title"], "url": data["url"],
            "job_id": data["job_id"], "location": data["location"],
            "candidate_key": data["key"], "queued_at": _now(), "started_at": "",
        }
        saved = save_state({"tailoring_jobs": rows})
        if not saved.get("ok"):
            return {"ok": False, "error": saved.get("output") or "could not queue tailoring"}
        _set_stage(candidate_key=data["key"], folder=folder, stage="candidate",
                   company=data["company"], title=data["title"], url=data["url"],
                   error="")

    threading.Thread(target=_run_tailoring, args=(folder, data), daemon=True).start()
    return {"ok": True, "key": folder, "status": "queued"}


def _run_tailoring(folder: str, data: dict) -> None:
    _set_tailoring(folder, {"status": "tailoring", "stage": "Tailoring",
                            "started_at": _now(), "error": ""})
    try:
        description = data.get("description", "")
        visa = data.get("visa_sponsorship", "")
        if not description:
            description = _cached_jd(data["url"])
        if not description:
            jd = fetch_jd.fetch(data["url"], data.get("adapter"))
            if not jd.get("ok"):
                raise RuntimeError(jd.get("error") or "JD fetch failed")
            description = jd.get("text") or ""
            visa = jd.get("visa_sponsorship") or visa
        gates = jd_gates.evaluate(description, title_bucket=data.get("title_bucket") or "in")
        visa = gates.get("visa_sponsorship") or visa or "Not sure"
        if not gates.get("pass"):
            raise RuntimeError(f"eligibility gate blocked this posting: {gates.get('reason')}")
        job_payload = {
            "company": data["company"], "title": data["title"], "url": data["url"],
            "job_id": data["job_id"], "location": data["location"],
            "description": description, "visa_sponsorship": visa, "folder": folder,
            "tier": data.get("tier", ""), "matched": data.get("matched") or [],
            "gaps": data.get("gaps") or [], "evidence": data.get("evidence") or [],
        }
        handle, name = tempfile.mkstemp(prefix="tailor-", suffix=".json",
                                         dir=str(DATA / "state"))
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as stream:
                json.dump(job_payload, stream, ensure_ascii=False)
            result = run("scripts/tailoring/prepare_job.py", "--file", name)
            output = (result.stdout + result.stderr).strip()
            try:
                prepared = json.loads(output.splitlines()[-1] or "{}")
            except (ValueError, IndexError):
                prepared = {}
            if result.returncode != 0 or not prepared.get("ok"):
                raise RuntimeError(prepared.get("error") or output[-400:] or "tailoring failed")
            extras = [item for item in prepared.get("extras") or [] if item != "review.json"]
            if extras:
                raise RuntimeError("unexpected files in the job folder: " + ", ".join(extras))
            _set_tailoring(folder, {
                "status": "ready", "stage": "Ready", "error": "",
                "score": prepared.get("score", 0),
                "resume": prepared.get("resume", ""), "cover": prepared.get("cover", ""),
                "job_md": prepared.get("job_md", "Job.md"), "visa": visa,
                "finished_at": _now(),
            })
            _set_stage(candidate_key=data.get("key", ""), folder=folder, stage="tailored",
                       company=data.get("company"), title=data.get("title"),
                       url=data.get("url"), error="",
                       tier=data.get("tier") or "", score=prepared.get("score", 0))
        finally:
            Path(name).unlink(missing_ok=True)
    except Exception as error:
        _set_tailoring(folder, {"status": "error", "stage": "Error",
                                "error": str(error)[:600], "finished_at": _now()})
        _set_stage(candidate_key=data.get("key", ""), folder=folder, stage="candidate",
                   company=data.get("company"), title=data.get("title"),
                   url=data.get("url"), error=str(error)[:600])


def retry_tailoring(key: str) -> dict:
    record = tailoring_state().get(key)
    if not isinstance(record, dict):
        return {"ok": False, "error": "tailoring job not found"}
    status = str(record.get("status") or "")
    if status == "ready":
        docs = _ready_docs(_current() / key) if (_current() / key).is_dir() else {}
        if docs.get("ready"):
            return {"ok": False, "error": "this job is already tailored"}
    elif status not in {"error", "needs_attention"}:
        return {"ok": False, "error": "this job is not in an error state"}
    return start_tailoring({
        "company": record.get("company"), "title": record.get("title"),
        "url": record.get("url"), "job_id": record.get("job_id"),
        "location": record.get("location"), "candidate_key": record.get("candidate_key"),
        "key": record.get("candidate_key"), "description": "", "visa_sponsorship": "",
    })


def _ensure_running() -> dict:
    brief = boot().get("brief", {})
    if brief.get("mode") == "running":
        return {"ok": True}
    return set_mode("running")


def _ui_log(event: str, **fields) -> None:
    try:
        path = DATA / "state" / "ui.log"
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps({"at": _now(), "event": event, **fields},
                                    ensure_ascii=False, separators=(",", ":")) + "\n")
    except OSError:
        pass


def start_agent_apply(key: str) -> dict:
    """Start the visible-browser apply flow; guard/presubmit run inside the worker."""
    job = _find_job(key)
    if job is None:
        _ui_log("apply_not_found", key=key)
        return {"ok": False, "error": "job not found"}
    if not job.get("ready"):
        docs = _ready_docs(_current() / key)
        if not docs.get("ready"):
            _ui_log("apply_docs_missing", key=key)
            return {"ok": False, "error": "tailored documents are not ready"}
        job = {**job, **docs}
    with _APPLY_LOCK:
        current = apply_job_state().get(key) or {}
        if current.get("status") in {"applying", "submitted"}:
            _ui_log("apply_ignored", key=key, status=current.get("status"))
            return {"ok": True, "status": current.get("status"), "already_running": True}
        opened = _ensure_running()
        if not opened.get("ok"):
            _set_apply(key, {"status": "needs_attention", "error": opened.get("error", ""),
                             "reason": opened.get("error") or "could not start the run"})
            return {"ok": False, "error": opened.get("error") or "could not start the run"}
        _set_apply(key, {"status": "applying", "stage": "Applying", "reason": "",
                         "questions": [],
                         "company": job.get("company"), "title": job.get("title"),
                         "url": job.get("url"), "match": job.get("match"),
                         "started_at": _now(), "applied_by": "Agent"})
    _ui_log("agent_apply_start", key=key)
    threading.Thread(target=_run_agent_apply, args=(key,), daemon=True).start()
    return {"ok": True, "status": "applying", "browser": "visible"}


def _run_agent_apply(key: str) -> None:
    folder = _current() / key
    job = apply_job_state().get(key) or {}
    dry_run = os.environ.get("JOB_AGENT_APPLY_DRY_RUN") == "1"
    try:
        import apply as apply_flow
        result = apply_flow.run(folder, job.get("match"), dry_run=dry_run)
    except Exception as error:
        _ui_log("agent_apply_exception", key=key, error=str(error)[:300])
        _set_apply(key, {"status": "needs_attention", "stage": "Needs my attention",
                         "reason": str(error)[:600], "finished_at": _now()})
        return
    if result.get("submitted"):
        reason = "Dry run: guard and presubmit passed; nothing was submitted" \
            if dry_run else "Submitted; tracker updated"
        if not dry_run:
            try:
                import finalize as finalizer
                recorded = finalizer.finalize(folder, "Agent")
                if not recorded.get("ok"):
                    reason = f"Submitted, but tracking failed: {recorded.get('error')}"
                _set_stage(candidate_key="", folder=key, stage="applied_agent",
                           company=job.get("company"), title=job.get("title"),
                           url=job.get("url"))
            except Exception as error:
                reason = f"Submitted, but tracking failed: {error}"
        _set_apply(key, {"status": "submitted", "stage": "Submitted",
                         "reason": reason, "dry_run": dry_run,
                         "finished_at": _now()})
        _ui_log("agent_apply_submitted", key=key, dry_run=dry_run)
        return
    _ui_log("agent_apply_needs_attention", key=key,
            reason=str(result.get("reason") or "")[:300])
    _set_apply(key, {"status": "needs_attention", "stage": "Needs my attention",
                     "reason": result.get("reason") or "apply flow needs a human",
                     "questions": result.get("questions") or [],
                     "finished_at": _now()})


def save_answers_bank(payload: dict) -> dict:
    """Save answers typed on the apply card to the bank without continuing the run."""
    answers = payload.get("answers")
    if not isinstance(answers, dict):
        return {"ok": False, "error": "answers must be an object", "_status": 400}
    cleaned = {}
    for question, answer in answers.items():
        question = re.sub(r"\s+", " ", str(question or "")).strip().rstrip("*").strip()
        answer = str(answer or "").strip()
        if question and answer and len(question) <= 300 and len(answer) <= 300:
            cleaned[question] = answer
    if not cleaned:
        return {"ok": False, "error": "no answers supplied", "_status": 400}
    for question, answer in cleaned.items():
        result = run("scripts/runtime/answers.py", "add", question, answer)
        if result.returncode != 0:
            return {"ok": False,
                    "error": (result.stdout + result.stderr).strip()[-300:]
                    or "could not save answer"}
    return {"ok": True, "saved": len(cleaned)}


def save_answers(key: str, payload: dict) -> dict:
    """Persist UI answers to the answers bank, then retry Agent apply."""
    job = _find_job(key)
    if job is None:
        return {"ok": False, "error": "job not found"}
    answers = payload.get("answers")
    if not isinstance(answers, dict):
        return {"ok": False, "error": "answers must be an object"}
    cleaned = {}
    for question, answer in answers.items():
        question = re.sub(r"\s+", " ", str(question or "")).strip().rstrip("*").strip()
        answer = str(answer or "").strip()
        if question and answer and len(question) <= 300 and len(answer) <= 300:
            cleaned[question] = answer
    if not cleaned:
        return {"ok": False, "error": "no answers supplied"}
    for question, answer in cleaned.items():
        result = run("scripts/runtime/answers.py", "add", question, answer)
        if result.returncode != 0:
            return {"ok": False, "error": (result.stdout + result.stderr).strip()[-300:]
                    or "could not save answer"}
    started = start_agent_apply(key)
    return {"ok": bool(started.get("ok")), "saved": len(cleaned),
            "status": started.get("status", ""),
            "error": started.get("error", "")}


def _apply_event(kind: str, payload: dict) -> None:
    key = str(payload.get("key") or "")
    if kind == "start":
        _set_apply(key, {"status": "applying", "stage": "Applying", "reason": "",
                         "questions": [], "company": payload.get("company"),
                         "title": payload.get("title"), "started_at": _now(),
                         "applied_by": "Agent", "dry_run": False})
        with _APPLY_BATCH_LOCK:
            _APPLY_BATCH.update({"index": int(payload.get("index") or 0),
                                 "total": int(payload.get("total") or 0),
                                 "current": f"{payload.get('company')}, {payload.get('title')}"})
    elif kind == "captcha":
        _set_apply(key, {"status": "needs_attention", "stage": "Waiting for you (CAPTCHA)",
                         "reason": "CAPTCHA: solve it in the open browser",
                         "questions": []})
    elif kind == "needs_answer":
        _set_apply(key, {"status": "needs_attention", "stage": "Needs your answer",
                         "reason": "answer the required field(s) to continue",
                         "questions": payload.get("questions") or []})
        with _APPLY_BATCH_LOCK:
            _APPLY_ANSWER.update({"job": key,
                                  "questions": payload.get("questions") or []})
            _APPLY_ANSWER["event"].clear()
    elif kind == "submitted":
        reason = ("Submitted; tracker updated" if payload.get("tracking_ok", True)
                  else f"Submitted, but tracking failed: {payload.get('tracking_error')}")
        _set_apply(key, {"status": "submitted", "stage": "Submitted", "reason": reason,
                         "finished_at": _now()})
        _set_stage(candidate_key="", folder=key, stage="applied_agent")
        _ui_log("agent_apply_submitted", key=key, dry_run=False)
    elif kind == "dry_run":
        _set_apply(key, {"status": "needs_attention", "stage": "Dry run",
                         "reason": "Dry run: form filled and verified twice; nothing was submitted",
                         "finished_at": _now()})
    elif kind == "needs_attention":
        _set_apply(key, {"status": "needs_attention", "stage": "Needs attention",
                         "reason": payload.get("reason") or "apply needs attention",
                         "finished_at": _now()})
    elif kind == "finished":
        with _APPLY_BATCH_LOCK:
            _APPLY_BATCH.update({"running": False, "current": "",
                                 "stop_requested": False})


def _batch_wait_for_answer(job: str, questions: list[str], timeout: int,
                           stop_requested) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if stop_requested and stop_requested():
            return False
        if _APPLY_ANSWER["event"].wait(1.0):
            _APPLY_ANSWER["event"].clear()
            with _APPLY_BATCH_LOCK:
                return _APPLY_ANSWER.get("job") == job
    return False


def _run_apply_batch(keys: list[str], dry_run: bool) -> None:
    try:
        import apply_batch
        apply_batch.run(keys, dry_run=dry_run, on_event=_apply_event,
                        stop_requested=lambda: _APPLY_BATCH["stop_requested"],
                        wait_for_answer=_batch_wait_for_answer)
    except Exception as error:
        _ui_log("apply_batch_exception", error=str(error)[:300])
    finally:
        with _APPLY_BATCH_LOCK:
            _APPLY_BATCH.update({"running": False, "current": "", "stop_requested": False})


def start_apply_batch(keys, confirm) -> dict:
    if confirm is not True:
        return {"ok": False, "error": "explicit confirm and keys required", "_status": 400}
    wanted = [str(key).strip() for key in (keys or []) if str(key).strip()]
    if not wanted:
        return {"ok": False, "error": "explicit confirm and keys required", "_status": 400}
    rows = jobs()
    by_key = {str(row.get("key")): row for row in rows}
    for key in wanted:
        if key in by_key:
            continue
        if (_current() / key).is_dir():
            return {"ok": False, "error": "job is not on the Jobs page", "_status": 400}
        return {"ok": False, "error": "unknown job", "_status": 404}
    with _APPLY_BATCH_LOCK:
        if _APPLY_BATCH["running"]:
            return {"ok": False, "error": "apply batch already running", "_status": 409}
        _APPLY_BATCH.update({"running": True, "index": 0, "total": len(wanted),
                             "current": "", "stop_requested": False})
    opened = _ensure_running()
    if not opened.get("ok"):
        with _APPLY_BATCH_LOCK:
            _APPLY_BATCH.update({"running": False})
        return opened
    order = [str(row.get("key")) for row in rows if str(row.get("key")) in wanted]
    dry_run = os.environ.get("JOB_AGENT_APPLY_DRY_RUN") == "1"
    threading.Thread(target=_run_apply_batch, args=(order, dry_run), daemon=True).start()
    return {"ok": True, "total": len(order)}


def stop_apply_batch() -> dict:
    with _APPLY_BATCH_LOCK:
        running = _APPLY_BATCH["running"]
        _APPLY_BATCH["stop_requested"] = running
    return {"ok": True, "running": running, "stopping": running}


def apply_answer(payload: dict) -> dict:
    job = str(payload.get("job") or "").strip()
    field = re.sub(r"\s+", " ", str(payload.get("field_id") or "")).strip()
    value = str(payload.get("value") or "").strip()
    if not job or not field or not value:
        return {"ok": False, "error": "job, field_id and value are required", "_status": 400}
    result = run("scripts/runtime/answers.py", "add", field, value)
    if result.returncode != 0:
        return {"ok": False, "error": (result.stdout + result.stderr).strip()[-300:]}
    with _APPLY_BATCH_LOCK:
        if _APPLY_ANSWER.get("job") != job:
            return {"ok": False, "error": "this job is not waiting for an answer"}
        _APPLY_ANSWER["event"].set()
    return {"ok": True}


def mark_job_attention(payload: dict) -> dict:
    job = str(payload.get("job") or "").strip()
    if not job:
        return {"ok": False, "error": "job is required", "_status": 400}
    with _APPLY_BATCH_LOCK:
        if _APPLY_ANSWER.get("job") != job:
            return {"ok": False, "error": "this job is not waiting for an answer"}
        _APPLY_ANSWER["event"].set()
    return {"ok": True}


def mark_manual(keys) -> dict:
    wanted = [str(key).strip() for key in (keys or []) if str(key).strip()]
    if not wanted:
        return {"ok": False, "error": "keys are required", "_status": 400}
    known = {str(row.get("key")) for row in jobs()}
    results = {}
    for key in wanted:
        if key not in known:
            return {"ok": False, "error": "unknown job", "_status": 404}
    for key in wanted:
        results[key] = applied_manually(key)
    return {"ok": all(result.get("ok") for result in results.values()), "results": results}


def applied_manually(key: str) -> dict:
    """Mark the job applied by the user; no browser, then run the data step."""
    job = _find_job(key)
    if job is None:
        return {"ok": False, "error": "job not found"}
    with _APPLY_LOCK:
        current = apply_job_state().get(key) or {}
        if current.get("status") in {"applying", "submitted"}:
            return {"ok": True, "status": current.get("status"), "already_running": True}
        _set_apply(key, {"status": "applying", "stage": "Recording",
                         "company": job.get("company"), "title": job.get("title"),
                         "url": job.get("url"), "match": job.get("match"),
                         "started_at": _now(), "applied_by": "Manual"})
    folder = _current() / key
    try:
        import finalize as finalizer
        result = finalizer.finalize(folder, "Manual")
    except Exception as error:
        result = {"ok": False, "error": str(error)}
    if result.get("ok"):
        _set_apply(key, {"status": "submitted", "stage": "Submitted",
                         "reason": "Recorded as applied manually; tracker updated",
                         "finished_at": _now()})
        _set_stage(candidate_key="", folder=key, stage="applied_manual",
                   company=job.get("company"), title=job.get("title"),
                   url=job.get("url"))
        _ui_log("manual_applied", key=key)
    else:
        _set_apply(key, {"status": "needs_attention", "stage": "Needs my attention",
                         "reason": result.get("error") or "tracking failed",
                         "finished_at": _now()})
    return {"ok": bool(result.get("ok")), "status": "submitted" if result.get("ok")
            else "needs_attention", "result": result}


def _candidate_rows() -> list[dict]:
    with _SEARCH_LOCK:
        rows = list(_SEARCH_JOB.get("candidates") or [])
    if rows:
        return rows
    last = state_value("last_search")
    return list(last.get("candidates") or []) if isinstance(last, dict) else []


def skip_candidate_key(key: str) -> dict:
    """Skip one candidate by key; no reason, and the key never comes back in a scan."""
    if not key:
        return {"ok": False, "error": "not found", "_status": 404}
    if not any(str(row.get("key") or "") == key for row in _candidate_rows()):
        return {"ok": False, "error": "not found", "_status": 404}
    skipped = state_value("skipped_candidates", {})
    skipped = dict(skipped) if isinstance(skipped, dict) else {}
    row = next((item for item in _candidate_rows()
                if str(item.get("key") or "") == key), {})
    skipped[key] = {"skipped_at": _now(), "tier": row.get("tier") or "",
                    "score": row.get("score"), "alignment": row.get("alignment"),
                    "overlap": row.get("overlap")}
    saved = save_state({"skipped_candidates": skipped})
    if not saved.get("ok"):
        return {"ok": False, "error": saved.get("output") or "could not save the skip"}
    with _SEARCH_LOCK:
        _SEARCH_JOB["candidates"] = [
            row for row in _SEARCH_JOB.get("candidates", [])
            if str(row.get("key") or "") != key]
    last = state_value("last_search")
    if isinstance(last, dict):
        rows = [row for row in last.get("candidates") or []
                if str(row.get("key") or "") != key]
        summary = dict(last.get("summary") or {})
        if summary:
            summary["candidates"] = max(0, int(summary.get("candidates") or 0) - 1)
        save_state({"last_search": {**last, "candidates": rows,
                                    "candidate_count": len(rows), "summary": summary}})
    return {"ok": True}


def _remaining_candidates() -> list[dict]:
    skipped = state_value("skipped_candidates", {})
    skipped = skipped if isinstance(skipped, dict) else {}
    rows, seen = [], set()
    for row in _candidate_rows():
        key = str(row.get("key") or "")
        if not key or key in skipped or key in seen:
            continue
        if _best_stage(key, str(row.get("url") or "")).get("stage") in {
                "tailored", "applied_agent", "applied_manual"}:
            continue
        seen.add(key)
        rows.append(row)
    return rows


def _wait_tailoring(folder: str, timeout: float = 300.0) -> str:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        status = str((tailoring_state().get(folder) or {}).get("status") or "")
        if status in {"ready", "error"}:
            return status
        time.sleep(0.5)
    return "timeout"


def start_tailoring_batch() -> dict:
    """Tailor every remaining candidate, one at a time."""
    with _TAILOR_BATCH_LOCK:
        if _TAILOR_BATCH["running"]:
            return {"ok": False, "error": "tailoring already running", "_status": 409}
        rows = _remaining_candidates()
        if not rows:
            return {"ok": True, "total": 0}
        _TAILOR_BATCH.update({"running": True, "index": 0, "total": len(rows),
                              "current": ""})
    threading.Thread(target=_run_tailoring_batch, args=(rows,), daemon=True).start()
    return {"ok": True, "total": len(rows)}


def _record_decision(row: dict) -> None:
    key = str(row.get("key") or "")
    if not key:
        return
    decisions = state_value("decisions", {})
    decisions = dict(decisions) if isinstance(decisions, dict) else {}
    decisions[key] = {"tailored_at": _now(), "tier": row.get("tier") or "",
                      "score": row.get("score"), "alignment": row.get("alignment"),
                      "overlap": row.get("overlap")}
    save_state({"decisions": decisions})


def _run_tailoring_batch(rows: list[dict]) -> None:
    try:
        for index, row in enumerate(rows, 1):
            key = str(row.get("key") or "")
            company = str(row.get("company") or "")
            title = str(row.get("title") or "")
            _record_decision(row)
            with _TAILOR_BATCH_LOCK:
                _TAILOR_BATCH.update({"index": index, "current": f"{company}, {title}"})
            started = start_tailoring(row)
            if not started.get("ok"):
                reason = str(started.get("error") or "tailoring could not start")
                _set_stage(candidate_key=key, folder="", stage="candidate",
                           company=company, title=title,
                           url=str(row.get("url") or ""),
                           error=f"Needs attention: {reason}")
                continue
            folder = str(started.get("key") or "")
            status = _wait_tailoring(folder)
            if status != "ready":
                reason = str((tailoring_state().get(folder) or {}).get("error")
                             or "tailoring failed")
                _set_stage(candidate_key=key, folder=folder, stage="candidate",
                           company=company, title=title,
                           url=str(row.get("url") or ""),
                           error=f"Needs attention: {reason}"[:600])
    finally:
        with _TAILOR_BATCH_LOCK:
            _TAILOR_BATCH.update({"running": False, "current": ""})


def review_candidate(payload: dict) -> dict:
    return runtime_payload("discovery", "review-proposal", payload)


def promote_held(key: str) -> dict:
    result = run("scripts/runtime/discovery.py", "promote-held", "--key", key)
    try:
        return json.loads(result.stdout.strip().splitlines()[-1] or "{}")
    except (ValueError, IndexError):
        return {"ok": result.returncode == 0, "output": _output(result)}


def _norm(value) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(value or "").lower())


def _job_meta(folder: Path) -> dict:
    """Read the Job.md header written by the tailoring flow (small slice only)."""
    jd = folder / "Job.md"
    if not jd.exists():
        legacy = folder / "job-description.md"
        jd = legacy if legacy.exists() else jd
    meta = {}
    try:
        for line in jd.read_text(encoding="utf-8-sig", errors="replace").splitlines()[:60]:
            if line.startswith("# ") and "title" not in meta:
                meta["title"] = line[2:].strip()
            match = re.match(r"-\s*([A-Za-z ]+):\s*(.*)", line.strip())
            if match:
                meta[match.group(1).strip().lower()] = match.group(2).strip()
    except OSError:
        pass
    return meta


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


def tailoring_state() -> dict:
    value = _state_get("tailoring_jobs", {})
    return value if isinstance(value, dict) else {}


def _tailoring_age(record: dict) -> float | None:
    stamp = str(record.get("started_at") or record.get("queued_at") or "")
    if not stamp:
        return None
    try:
        when = datetime.fromisoformat(stamp)
    except ValueError:
        return None
    now = datetime.now(when.tzinfo) if when.tzinfo else datetime.now()
    return max(0.0, (now - when).total_seconds())


def _tailoring_stale(record: dict, max_age: float = 60.0) -> bool:
    """A queued/tailoring row is stale when its timestamp proves it is old."""
    age = _tailoring_age(record)
    return age is not None and age > max_age


def recover_tailoring() -> dict:
    """A fresh server has no live tailoring threads: stale rows become retryable errors."""
    rows = tailoring_state()
    changed = 0
    for key, record in list(rows.items()):
        if not isinstance(record, dict):
            continue
        if str(record.get("status") or "") in {"queued", "tailoring"}:
            rows[key] = {**record, "status": "error", "stage": "Error",
                         "error": "Interrupted before completion; retry.",
                         "finished_at": _now()}
            changed += 1
    if changed:
        save_state({"tailoring_jobs": rows})
    return {"ok": True, "recovered": changed}


def _cached_jd(url: str) -> str:
    """Reuse the JD the scan already fetched for this exact URL."""
    url = str(url or "").strip()
    if not url:
        return ""
    digest = hashlib.sha1(url.encode("utf-8")).hexdigest()
    path = DATA / "discovery" / "jd-cache" / f"{digest}.json"
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    text = str(payload.get("text") or "")
    return text if len(text) >= 200 else ""


def job_stages() -> dict:
    value = _state_get("job_stages", {})
    return value if isinstance(value, dict) else {}


def _stage_rank(stage: str) -> int:
    return {"candidate": 0, "tailored": 1, "applied_agent": 2,
            "applied_manual": 2}.get(str(stage), -1)


def _best_stage(candidate_key: str = "", url: str = "") -> dict:
    rows = job_stages()
    matches = []
    for key, row in rows.items():
        if not isinstance(row, dict):
            continue
        if candidate_key and key == candidate_key:
            matches.append(row)
        elif url and str(row.get("url") or "").strip() == url:
            matches.append(row)
    return max(matches, key=lambda row: _stage_rank(row.get("stage")),
               default={})


def _stage_record(candidate_key: str = "", folder: str = "") -> tuple[str, dict]:
    rows = job_stages()
    if candidate_key and isinstance(rows.get(candidate_key), dict):
        return candidate_key, rows[candidate_key]
    for key, row in rows.items():
        if not isinstance(row, dict):
            continue
        if folder and (row.get("folder") == folder or key == folder):
            return key, row
    return "", {}


def _set_stage(candidate_key: str = "", folder: str = "", stage: str = "",
               **fields) -> dict:
    if stage not in {"candidate", "tailored", "applied_agent", "applied_manual"}:
        return {"ok": False, "error": "invalid stage"}
    with _TAILOR_LOCK:
        rows = job_stages()
        url = str(fields.get("url") or "")
        keys = []
        for name, row in rows.items():
            if not isinstance(row, dict):
                continue
            if (candidate_key and name == candidate_key) \
                    or (folder and (row.get("folder") == folder or name == folder)) \
                    or (url and str(row.get("url") or "").strip() == url):
                keys.append(name)
        key = keys[0] if keys else (candidate_key or folder)
        if not key:
            return {"ok": False, "error": "job key or folder is required"}
        if not keys:
            keys = [key]
        for name in keys:
            row = {**rows.get(name, {}), **fields}
            if folder:
                row["folder"] = folder
            row.update({"stage": stage, "updated_at": _now()})
            rows[name] = row
        saved = save_state({"job_stages": rows})
    return {"ok": bool(saved.get("ok")), "key": key, "state": rows[key],
            "output": saved.get("output", "")}


def ensure_stages() -> dict:
    """Seed one stage per existing job from current folders, scans and records."""
    try:
        rows = job_stages()
        changed = False

        def add(key: str, stage: str, **fields) -> None:
            nonlocal changed
            if not key:
                return
            url = str(fields.get("url") or "")
            if url:
                higher = max(
                    (row for row in rows.values()
                     if isinstance(row, dict)
                     and str(row.get("url") or "").strip() == url),
                    key=lambda row: _stage_rank(row.get("stage")), default={})
                if _stage_rank(higher.get("stage")) > _stage_rank(stage):
                    stage = higher.get("stage")
                    fields = {**higher, **fields}
            folder = str(fields.get("folder") or key)
            existing_key, current = _stage_record(key, folder)
            key = existing_key or key
            if isinstance(current, dict):
                if current.get("stage") in {"tailored", "applied_agent", "applied_manual"} \
                        and stage == "candidate":
                    return
                if current.get("stage") == stage and current.get("folder") == folder:
                    return
            rows[key] = {**current, **fields, "stage": stage, "updated_at": _now()}
            changed = True

        for record in tailoring_state().values():
            if not isinstance(record, dict):
                continue
            key = record.get("candidate_key") or record.get("folder")
            if record.get("status") == "ready":
                add(key, "tailored", folder=record.get("folder") or key,
                    candidate_key=record.get("candidate_key"),
                    company=record.get("company"), title=record.get("title"),
                    url=record.get("url"))
            elif record.get("status") in {"queued", "tailoring", "error"}:
                add(key, "candidate", folder=record.get("folder") or key,
                    candidate_key=record.get("candidate_key"),
                    company=record.get("company"), title=record.get("title"),
                    url=record.get("url"), error=record.get("error", ""))

        current = _current()
        if current.is_dir():
            for folder in (item for item in current.iterdir() if item.is_dir()):
                docs = _ready_docs(folder)
                if docs.get("ready"):
                    add(folder.name, "tailored", folder=folder.name,
                        company=docs.get("company"), title=docs.get("title"),
                        url=docs.get("url"))

        for key, record in apply_job_state().items():
            if not isinstance(record, dict) or record.get("dry_run"):
                continue
            if record.get("status") == "submitted":
                stage = "applied_manual" if record.get("applied_by") == "Manual" \
                    else "applied_agent"
                add(key, stage, folder=key, company=record.get("company"),
                    title=record.get("title"), url=record.get("url"))

        last = state_value("last_search", {})
        if isinstance(last, dict):
            for candidate in last.get("candidates") or []:
                if isinstance(candidate, dict):
                    add(str(candidate.get("key") or ""), "candidate",
                        company=candidate.get("company"), title=candidate.get("title"),
                        url=candidate.get("url"))

        if changed:
            save_state({"job_stages": rows})
        return {"ok": True, "changed": changed, "stages": rows}
    except Exception:
        return {"ok": False}



def apply_job_state() -> dict:
    value = _state_get("apply_jobs", {})
    return value if isinstance(value, dict) else {}


def _set_tailoring(key: str, patch: dict) -> dict:
    with _TAILOR_LOCK:
        rows = tailoring_state()
        rows[key] = {**rows.get(key, {}), **patch}
        saved = save_state({"tailoring_jobs": rows})
    return {"ok": bool(saved.get("ok")), "state": rows[key],
            "output": saved.get("output", "")}


def _set_apply(key: str, patch: dict) -> dict:
    rows = apply_job_state()
    rows[key] = {**rows.get(key, {}), **patch}
    saved = save_state({"apply_jobs": rows})
    return {"ok": bool(saved.get("ok")), "state": rows[key],
            "output": saved.get("output", "")}


def _current() -> Path:
    return DATA / "applications" / "current"


def _application_dirs() -> list[Path]:
    return [DATA / "applications" / "current",
            DATA / "applications" / "history",
            DATA / "applications_old"]


def _already_tailored(key: str, url: str = "") -> bool:
    """A job is done if its folder already holds documents or sits in an archive."""
    wanted_url = str(url or "").strip()
    for base in _application_dirs():
        if not base.is_dir():
            continue
        folders = (item for item in base.iterdir() if item.is_dir()) if base.name == "current" \
            else (item for item in base.rglob("*") if item.is_dir())
        for folder in folders:
            complete = bool((folder / "Job.md").exists()
                            and list(folder.glob("*_Resume.pdf"))
                            and list(folder.glob("*_CoverLetter.pdf")))
            if base.name != "current" and folder.name == key:
                return True
            if base.name == "current" and folder.name == key and complete:
                return True
            if wanted_url:
                meta = _job_meta(folder)
                if str(meta.get("job link") or "").strip() == wanted_url:
                    if base.name != "current" or complete:
                        return True
    return False


def _ready_docs(folder: Path) -> dict:
    meta = _job_meta(folder)
    pdfs = sorted(folder.glob("*_Resume.pdf"))
    covers = sorted(folder.glob("*_CoverLetter.pdf"))
    jd = folder / "Job.md"
    if not jd.exists():
        legacy = folder / "job-description.md"
        jd = legacy if legacy.exists() else jd
    score = re.search(r"\d+", str(meta.get("match score") or ""))
    return {
        "company": meta.get("company") or folder.name.split("_")[0],
        "title": meta.get("title") or "",
        "job_id": meta.get("job id") or "",
        "url": meta.get("job link") or "",
        "location": meta.get("location") or "",
        "visa": meta.get("visa sponsorship") or "Not sure",
        "tier": meta.get("tier") or "",
        "match": int(score.group()) if score else 0,
        "resume": pdfs[0].name if pdfs else None,
        "cover": covers[0].name if covers else None,
        "job_md": jd.name if jd.exists() else None,
        "ready": bool(jd.exists() and pdfs and covers),
    }


def jobs() -> list[dict]:
    """Tailored jobs only; an applied job leaves Jobs for the Dashboard."""
    applying = apply_job_state()
    lookup = _status_lookup(tracker_summary().get("summary") or {})
    rows: list[dict] = []
    current = _current()
    if not current.is_dir():
        return rows
    for folder in sorted(p for p in current.iterdir() if p.is_dir()):
        docs = _ready_docs(folder)
        if not docs["ready"]:
            continue
        _key, stage = _stage_record(folder.name, folder.name)
        if stage.get("stage") != "tailored":
            continue
        match = lookup.get((_norm(docs["company"]), str(docs["job_id"]))) or lookup.get(
            (_norm(docs["company"]), _norm(docs["title"])))
        if str((match or {}).get("reason") or "") == "closed":
            continue
        row = {
            "key": folder.name, **docs,
            "candidate_key": stage.get("candidate_key") or "",
            "status": "ready", "stage": "Ready", "error": "",
            "tier": stage.get("tier") or docs.get("tier") or "",
            "score": (stage.get("score") if stage.get("score") is not None
                      else docs.get("match")),
        }
        applied_now = applying.get(folder.name) or {}
        if applied_now.get("status") in {"applying", "needs_attention"}:
            row["apply_status"] = applied_now["status"]
            row["apply_stage"] = applied_now.get("stage", "")
            row["apply_reason"] = applied_now.get("reason", "")
            row["questions"] = applied_now.get("questions") or []
        rows.append(row)
    rows.sort(key=lambda row: (_norm(row.get("company")), _norm(row.get("key"))))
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
    state_path = DATA / "state" / "state.json"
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
    if mode == "stopped":
        stop_apply_batch()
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


def _find_job(key: str) -> dict | None:
    if not key or "/" in key or "\\" in key or ".." in key:
        return None
    return next((row for row in jobs() if row["key"] == key), None)


def job_file(key: str, filename: str) -> Path | None:
    """Serve one PDF or Job.md from the current job folder; never expose arbitrary paths."""
    job = _find_job(key)
    if job is None or not filename or Path(filename).name != filename:
        return None
    if not filename.lower().endswith((".pdf", ".md")):
        return None
    current = (DATA / "applications" / "current").resolve()
    target = (current / key / filename).resolve()
    if not target.is_relative_to(current) or not target.is_file():
        return None
    return target


def job_action(key: str, action: str) -> dict:
    """Record a user decision through the data-owned tracker/checkpoint helpers."""
    job = _find_job(key)
    if job is None:
        return {"ok": False, "error": "prepared job not found"}
    if action == "applied":
        # Redirect the old tracker-only path through the shared finalize step.
        return applied_manually(key)
    if action == "skipped":
        status = "Skipped"
        title = job.get("title") or job["key"]
        update_args = ["scripts/runtime/tracker.py", "update", "--company", job["company"],
                       "--title", title, "--status", status]
        updated = run(*update_args)
        try:
            result = json.loads(updated.stdout.strip().splitlines()[-1] or "{}")
        except (ValueError, IndexError):
            result = {}
        if not result.get("ok"):
            result = run("scripts/runtime/tracker.py", "add", "--company", job["company"],
                         "--title", title, "--status", status)
            try:
                result = json.loads(result.stdout.strip().splitlines()[-1] or "{}")
            except (ValueError, IndexError):
                result = {}
        return {"ok": bool(result.get("ok")), "action": action, "result": result}
    if action in {"resume", "cover"}:
        existing = state_value("regenerate_requests", [])
        rows = [row for row in existing if isinstance(row, dict)] if isinstance(existing, list) else []
        rows = [row for row in rows
                if not (row.get("key") == key and row.get("document") == action
                        and row.get("status") == "pending")]
        rows.append({"key": key, "company": job["company"], "document": action,
                     "status": "pending", "at": _now()})
        saved = save_state({"regenerate_requests": rows})
        return {"ok": saved["ok"], "action": action, "output": saved.get("output", "")}
    return {"ok": False, "error": "invalid job action"}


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


def metrics_payload() -> dict:
    """Dashboard counts from the data-owned canonical metrics helper."""
    result = run("scripts/runtime/tracker.py", "metrics")
    if result.returncode != 0:
        return {"ok": False, "metrics": {"prepared": 0, "ready": 0, "applied": 0,
                                         "agent_applied": 0, "manual_applied": 0,
                                         "unattributed_applied": 0,
                                         "active": 0, "interviews": 0, "offers": 0,
                                         "skipped": 0}}
    try:
        payload = json.loads(result.stdout.strip() or "{}")
    except ValueError:
        payload = {}
    return {"ok": True, "metrics": payload}


def live_payload() -> dict:
    """Small polling payload so cards and dashboard counts update automatically."""
    _reap_stale_lock()
    summary = tracker_summary().get("summary") or {}
    return {"ok": True, "jobs": jobs(),
            "metrics": metrics_payload().get("metrics") or {},
            "applied_jobs": summary.get("applied_jobs") or [],
            "apply_batch": dict(_APPLY_BATCH),
            "tailoring": tailoring_state(), "applying": apply_job_state(),
            }


def queue_rows() -> dict:
    value = _state_get("queue", [])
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
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionAbortedError, ConnectionResetError):
            # A tab closed mid-poll is normal; do not print a traceback for it.
            return

    def _json(self, payload: dict, status: int = 200):
        self._send(status, json.dumps(payload, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

    def do_GET(self):
        path = urlparse(self.path).path
        if path in {"/", "/index.html"}:
            self._send(200, WEB.read_bytes(), "text/html; charset=utf-8")
        elif path == "/favicon.ico":
            self._send(204, b"", "image/x-icon")
        elif path == "/api/state":
            self._json(boot())
        elif path == "/api/jobs":
            self._json({"ok": True, "jobs": jobs()})
        elif path == "/api/live":
            self._json(live_payload())
        elif path == "/api/health":
            self._json({"ok": True, "build": SERVER_BUILD, "pid": os.getpid()})
        elif path == "/api/tracker":
            self._json(tracker_summary())
        elif path == "/api/metrics":
            self._json(metrics_payload())
        elif path == "/api/queue":
            self._json(queue_rows())
        elif path == "/api/search":
            self._json(search_snapshot())
        elif path == "/api/search/profile":
            self._json(search_profile_payload())
        elif path.startswith("/api/file/"):
            parts = path.removeprefix("/api/file/").strip("/").split("/")
            target = job_file(unquote(parts[0]), unquote(parts[1])) if len(parts) == 2 else None
            if target is None:
                self._json({"ok": False, "error": "file not found"}, 404)
            elif target.suffix.lower() == ".md":
                self._send(200, target.read_bytes(), "text/markdown; charset=utf-8")
            else:
                self._send(200, target.read_bytes(), "application/pdf")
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
        elif path.startswith("/api/jobs/") and path.endswith("/status"):
            key = unquote(path.removeprefix("/api/jobs/").removesuffix("/status")).strip("/")
            self._json(job_action(key, str(payload.get("status", ""))))
        elif path.startswith("/api/jobs/") and path.endswith("/regenerate"):
            key = unquote(path.removeprefix("/api/jobs/").removesuffix("/regenerate")).strip("/")
            self._json(job_action(key, str(payload.get("document", ""))))
        elif path.startswith("/api/jobs/") and path.endswith("/apply"):
            key = unquote(path.removeprefix("/api/jobs/").removesuffix("/apply")).strip("/")
            self._json(start_agent_apply(key))
        elif path.startswith("/api/jobs/") and path.endswith("/manual"):
            key = unquote(path.removeprefix("/api/jobs/").removesuffix("/manual")).strip("/")
            self._json(applied_manually(key))
        elif path.startswith("/api/jobs/") and path.endswith("/answers"):
            key = unquote(path.removeprefix("/api/jobs/").removesuffix("/answers")).strip("/")
            self._json(save_answers(key, payload))
        elif path.startswith("/api/jobs/") and path.endswith("/retry"):
            key = unquote(path.removeprefix("/api/jobs/").removesuffix("/retry")).strip("/")
            self._json(retry_tailoring(key))
        elif path == "/api/focus":
            self._json(set_focus(str(payload.get("focus", ""))))
        elif path == "/api/search/start":
            result = start_search(payload.get("keys"))
            status = int(result.pop("_status", 200))
            self._json(result, status)
        elif path == "/api/candidate/jd":
            self._json(prepare_candidate(payload))
        elif path == "/api/candidate/tailor":
            self._json(start_tailoring(payload))
        elif path.startswith("/api/candidates/") and path.endswith("/skip"):
            key = unquote(path.removeprefix("/api/candidates/").removesuffix("/skip")).strip("/")
            result = skip_candidate_key(key)
            status = int(result.pop("_status", 200))
            self._json(result, status)
        elif path == "/api/apply/start":
            result = start_apply_batch(payload.get("keys"), payload.get("confirm"))
            status = int(result.pop("_status", 200))
            self._json(result, status)
        elif path == "/api/apply/stop":
            self._json(stop_apply_batch())
        elif path == "/api/apply/answer":
            result = apply_answer(payload)
            status = int(result.pop("_status", 200))
            self._json(result, status)
        elif path == "/api/apply/save":
            result = save_answers_bank(payload)
            status = int(result.pop("_status", 200))
            self._json(result, status)
        elif path == "/api/apply/attention":
            result = mark_job_attention(payload)
            status = int(result.pop("_status", 200))
            self._json(result, status)
        elif path == "/api/jobs/mark-manual":
            result = mark_manual(payload.get("keys"))
            status = int(result.pop("_status", 200))
            self._json(result, status)
        elif path == "/api/tailoring/start":
            result = start_tailoring_batch()
            status = int(result.pop("_status", 200))
            self._json(result, status)
        elif path == "/api/candidate/review":
            self._json(review_candidate(payload))
        elif path.startswith("/api/held/"):
            key = unquote(path.removeprefix("/api/held/")).strip("/")
            self._json(promote_held(key))
        elif path == "/api/validate":
            self._json(maintenance("validate"))
        elif path == "/api/dry-run":
            self._json(maintenance("dry-run"))
        else:
            self._json({"ok": False, "error": "not found"}, 404)


class LocalServer(ThreadingHTTPServer):
    """One server per port: a stale instance must not answer for a new build."""
    allow_reuse_address = False


def main() -> int:
    port = int(os.environ.get("JOB_AGENT_UI_PORT", "8765"))
    # Migrate once at startup, never on a request path.
    run("scripts/runtime/migrate_state.py", "--apply")
    ensure_stages()
    recover_tailoring()
    try:
        server = LocalServer(("127.0.0.1", port), Handler)
    except OSError as error:
        print(f"job-agent UI: port {port} is already in use ({error}). "
              f"Close the other UI server or restart with start-ui.cmd.")
        return 1
    print(f"job-agent UI: http://127.0.0.1:{port}/ (build {SERVER_BUILD})")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
