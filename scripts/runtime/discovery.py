#!/usr/bin/env python
"""Data-owned first-seen snapshots, funnel log, and held-role storage.

The scanner only reports what it found. This helper is the sole writer of the
local discovery records; everything it writes stays under gitignored `data/`.
All command output is one JSON line so the UI never reads the data files itself.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from collections import Counter
from datetime import datetime
from pathlib import Path

from _common import DATA, TRACKER_PATH, emit, norm, replace_with_retry
import checkpoint
import company_policy
import tracker

ROOT = Path(__file__).resolve().parents[2]
DISCOVERY = DATA / "discovery"
SNAPSHOT_PATH = DISCOVERY / "first-seen.json"
FUNNEL_PATH = DISCOVERY / "funnel.jsonl"
STATE_DIR = DATA / "state"
SNAPSHOT_VERSION = 1

FRESH_RANK = {"24h": 0, "7d": 1, "first-seen": 2, "baseline": 3, "stale": 9}


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _read_json(path: Path, default):
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return default
    return payload if isinstance(payload, dict) else default


def _write_json(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="\n", dir=path.parent,
            prefix=f".{path.name}.", suffix=".tmp", delete=False,
        ) as handle:
            temporary = Path(handle.name)
            json.dump(payload, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        replace_with_retry(temporary, path)
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()


def _append_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n")


def _save_state(payload: dict) -> dict:
    """Persist through the checkpoint helper; never write state.json directly."""
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    handle, name = tempfile.mkstemp(prefix="discovery-", suffix=".json", dir=str(STATE_DIR))
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as stream:
            json.dump(payload, stream, ensure_ascii=False)
        result = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "runtime" / "checkpoint.py"),
             "save", "--file", name],
            cwd=ROOT, capture_output=True, text=True, check=False,
        )
        output = (result.stdout + result.stderr).strip()
        return {"ok": result.returncode == 0, "output": output}
    finally:
        Path(name).unlink(missing_ok=True)


def _state_value(path: str, default):
    try:
        state = checkpoint.read_state(checkpoint.DEFAULT_STATE)
    except (OSError, ValueError):
        return default
    value = state.get(path, default)
    return value if value is not None else default


TRACKING_PARAMS = {
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content", "utm_id",
    "ref", "referrer", "source", "src", "gh_src", "lever-source", "lever-origin",
    "trk", "trackingid", "campaign",
}


def _url_key(url: str) -> str:
    """Stable identity for a posting URL.

    Query parameters are kept (several boards carry the job id there, e.g. `?gh_jid=`),
    minus tracking parameters, and sorted so their order cannot split one job in two.
    """
    base, _, query = str(url or "").partition("?")
    kept = []
    for part in query.split("&"):
        if not part:
            continue
        name = part.split("=", 1)[0].strip().lower()
        if name in TRACKING_PARAMS or name.startswith("utm") or name in {"gclid", "fbclid"}:
            continue
        kept.append(part)
    if kept:
        base = base + "?" + "&".join(sorted(kept))
    return norm(base)


def _job_key(company_key: str, job_id: str, url: str) -> str:
    identity = str(job_id or "").strip() or _url_key(url)
    return f"{company_key}|{identity}" if identity else ""


def _tracker_rows() -> list[dict]:
    try:
        return tracker._rows(tracker._workbook(TRACKER_PATH))
    except Exception:
        return []


def _folder_jobs() -> tuple[set[str], set[str]]:
    """Job IDs and URLs already tailored/applied in current, history or old folders."""
    ids: set[str] = set()
    urls: set[str] = set()
    roots = (DATA / "applications" / "current", DATA / "applications" / "history",
             DATA / "applications_old")
    for root in roots:
        if not root.is_dir():
            continue
        for folder in root.rglob("*"):
            if not folder.is_dir():
                continue
            job_md = folder / "Job.md"
            if not job_md.is_file():
                job_md = folder / "job-description.md"
            if not job_md.is_file():
                continue
            try:
                lines = job_md.read_text(encoding="utf-8", errors="replace").splitlines()[:60]
            except OSError:
                continue
            for line in lines:
                match = re.match(r"-\s*([A-Za-z ]+):\s*(.*)", line.strip())
                if not match:
                    continue
                key, value = match.group(1).strip().lower(), match.group(2).strip()
                if key == "job id" and value and value.lower() != "not listed":
                    ids.add(norm(value))
                elif key == "job link" and value:
                    urls.add(_url_key(value))
    return ids, urls


def _duplicate(company: str, title: str, job_id: str, url: str, location: str) -> tuple[bool, bool, str]:
    """Return (duplicate, possible_duplicate, reason).

    Job ID is primary, URL is secondary. Title + company + location is only a
    possible duplicate and needs JD comparison, never a silent removal.
    """
    rows = _tracker_rows()
    company_norm = norm(company)
    url_norm = _url_key(url)
    folder_ids, folder_urls = _folder_jobs()
    for row in rows:
        if norm(row.get("Company")) != company_norm:
            continue
        row_id = str(row.get("Job ID") or "").strip()
        if job_id and row_id and row_id == job_id:
            return True, False, "duplicate-job-id"
        if url_norm and _url_key(str(row.get("Job URL") or "")) == url_norm:
            return True, False, "duplicate-url"
    if job_id and norm(job_id) in folder_ids:
        return True, False, "duplicate-folder-job-id"
    if url_norm and url_norm in folder_urls:
        return True, False, "duplicate-folder-url"
    if title and location:
        for row in rows:
            if (norm(row.get("Company")) == company_norm
                    and norm(row.get("Job Title")) == norm(title)
                    and norm(row.get("Location")) == norm(location)):
                return False, True, "possible-duplicate"
    return False, False, ""


def _company_gate(company: str, blocked_reason: str) -> tuple[str, str, bool]:
    if str(company).strip().lower() in {name.lower() for name in company_policy.excluded_names()}:
        return "reject", "company-excluded", False
    if blocked_reason:
        return "reject", "interview-blocked", False
    verdict = company_policy.verdict_for(company)
    value = str(verdict.get("verdict") or "unverified").lower()
    if value == "out":
        return "reject", "company-out", False
    jd_required = value == "unverified" or company_policy.requires_role_check(company)
    return "pass", "", jd_required


def _fresh_gate(posting: dict, is_new: bool, baseline_applied: bool) -> tuple[bool, str]:
    label = str(posting.get("freshness") or "")
    if baseline_applied:
        return True, "baseline"
    if not posting.get("posted"):
        return (True, "first-seen") if is_new else (False, "seen-unknown-date")
    rank = FRESH_RANK.get(label, 9)
    if rank <= 1:
        return True, label
    if rank == 2 and is_new:
        return True, "first-seen"
    return False, "stale"


def needs_baseline() -> bool:
    snapshot = _read_json(SNAPSHOT_PATH, {"baseline_completed": False})
    return not bool(snapshot.get("baseline_completed"))


def record_scan(payload: dict) -> dict:
    """Apply first-seen/dedupe/company gates and persist snapshots + funnel."""
    snapshot = _read_json(SNAPSHOT_PATH, {"version": SNAPSHOT_VERSION, "baseline_completed": False, "jobs": {}})
    seen = snapshot.setdefault("jobs", {})
    baseline_applied = bool(payload.get("baseline")) and not bool(snapshot.get("baseline_completed"))
    if baseline_applied and payload.get("baseline_complete"):
        snapshot["baseline_completed"] = True
        snapshot["baseline_at"] = _now()

    run_id = str(payload.get("run_id") or _now())
    blocked = payload.get("interview_blocked") or {}
    candidates, held, funnel, rejections = [], [], [], []
    seen_ids: set[str] = set()
    selected_by_company: dict[str, dict] = {}

    for entry in payload.get("companies") or []:
        company = str(entry.get("company") or entry.get("key") or "")
        key = str(entry.get("key") or "")
        counts = Counter()
        entry_rejections: Counter[str] = Counter()
        gate_counts = entry.get("rejection_counts")
        if isinstance(gate_counts, dict) and gate_counts:
            for reason, count in gate_counts.items():
                entry_rejections[str(reason)] += int(count or 0)
        else:
            for reason in (entry.get("rejected") or []):
                value = str(reason.get("reason") or "unknown")
                entry_rejections[value] += 1
        counts["found"] = int((entry.get("counts") or {}).get("found") or 0)
        counts["title"] = int((entry.get("counts") or {}).get("title") or 0)

        company_decision, company_reason, company_jd = _company_gate(
            company, str(blocked.get(key) or ""))
        if company_decision == "reject":
            entry_rejections[company_reason] += 1
            funnel.append(_funnel_row(run_id, payload, entry, counts, entry_rejections))
            rejections.append({"company": company, "reason": company_reason})
            continue

        posts = list(entry.get("candidates") or []) + list(entry.get("ambiguous") or [])
        posts.sort(key=lambda row: FRESH_RANK.get(str(row.get("freshness") or ""), 9))
        for posting in posts:
            job_key = _job_key(key, str(posting.get("job_id") or ""), str(posting.get("url") or ""))
            if not job_key:
                entry_rejections["missing-identity"] += 1
                continue
            is_new = job_key not in seen
            if is_new:
                seen[job_key] = {
                    "company": company, "company_key": key, "title": posting.get("title", ""),
                    "job_id": posting.get("job_id", ""), "url": posting.get("url", ""),
                    "first_seen_at": _now(), "first_seen_run": run_id,
                }
            counts["fresh"] += 1

            fresh_ok, fresh_label = _fresh_gate(posting, is_new, baseline_applied)
            if not fresh_ok:
                entry_rejections[fresh_label] += 1
                continue
            counts["eligible"] += 1

            duplicate, possible, duplicate_reason = _duplicate(
                company, str(posting.get("title") or ""), str(posting.get("job_id") or ""),
                str(posting.get("url") or ""), str(posting.get("location") or ""))
            if duplicate:
                entry_rejections[duplicate_reason] += 1
                continue
            if job_key in seen_ids:
                entry_rejections["duplicate-in-run"] += 1
                continue
            seen_ids.add(job_key)
            counts["not_duplicate"] += 1

            verdict = company_policy.verdict_for(company)
            title_bucket = str(posting.get("title_bucket") or "in")
            jd_required = bool(company_jd or title_bucket == "ambiguous" or possible)
            row = {
                "key": job_key, "company": company, "company_key": key,
                "title": posting.get("title", ""), "location": posting.get("location", ""),
                "posted": posting.get("posted", ""), "age": posting.get("age"),
                "url": posting.get("url", ""), "job_id": posting.get("job_id", ""),
                "adapter": posting.get("adapter", ""), "title_bucket": title_bucket,
                "freshness": fresh_label, "is_new": is_new, "baseline": baseline_applied,
                "possible_duplicate": possible, "jd_required": jd_required,
                "company_verdict": str(verdict.get("verdict") or "unverified"),
                "business_line": company_policy.business_line(company),
            }
            if jd_required:
                reasons = []
                if title_bucket == "ambiguous":
                    reasons.append("ambiguous-title")
                if company_policy.requires_role_check(company):
                    reasons.append("mixed-business-role-check")
                if verdict.get("verdict") == "unverified":
                    reasons.append("company-evidence-needed")
                if possible:
                    reasons.append("possible-duplicate")
                row["jd_reasons"] = reasons
            if key not in selected_by_company:
                selected_by_company[key] = row
                row["stage"] = "selected"
                row["status"] = "Ready to prepare"
                candidates.append(row)
            else:
                held.append({**row, "stage": "held", "status": "Held: same company"})

        funnel.append(_funnel_row(run_id, payload, entry, counts, entry_rejections))

    _write_json(SNAPSHOT_PATH, snapshot)
    _append_jsonl(FUNNEL_PATH, funnel)

    state = _state_value("held_roles", [])
    state_held = [row for row in state if isinstance(row, dict)] if isinstance(state, list) else []
    state_held = [row for row in state_held
                  if str(row.get("status") or "held") != "held"
                  or str(row.get("run_id") or "") != run_id]
    for row in held:
        state_held.append({k: row[k] for k in ("key", "company", "title", "url", "job_id")}
                          | {"status": "held", "stage": "Held: same company", "run_id": run_id})
    saved = _save_state({"held_roles": state_held})

    return {
        "ok": saved["ok"], "run_id": run_id, "baseline_applied": baseline_applied,
        "at": _now(), "candidates": candidates, "held": held,
        "funnel": funnel, "rejections": rejections[:40],
        "coverage": payload.get("coverage") or {},
        "snapshot_jobs": len(seen), "state_output": saved.get("output", ""),
    }


def _funnel_row(run_id: str, payload: dict, entry: dict, counts: Counter,
                rejections: Counter) -> dict:
    source = entry.get("counts") or {}
    return {
        "at": _now(), "run_id": run_id, "focus": payload.get("focus", "ivi"),
        "company": entry.get("company") or entry.get("key", ""),
        "key": entry.get("key", ""), "status": entry.get("status", ""),
        "found": counts.get("found", int(source.get("found") or 0)),
        "title": counts.get("title", int(source.get("title") or 0)),
        "fresh": counts.get("fresh", 0), "eligible": counts.get("eligible", 0),
        "not_duplicate": counts.get("not_duplicate", 0), "jd_pass": counts.get("jd_pass", 0),
        "jd_methods": dict(source.get("jd_methods") or {}),
        "rejections": dict(sorted(rejections.items())),
        "rejection_counts": dict(sorted(rejections.items())),
    }


def record_jd(payload: dict) -> dict:
    """Append a JD-gate outcome; the scan funnel stays append-only."""
    row = {
        "at": _now(), "run_id": str(payload.get("run_id") or ""),
        "company": str(payload.get("company") or ""),
        "key": str(payload.get("key") or ""),
        "event": "jd-gate", "title": str(payload.get("title") or ""),
        "jd_pass": 1 if payload.get("pass") else 0,
        "reason": str(payload.get("reason") or ""),
    }
    _append_jsonl(FUNNEL_PATH, [row])
    return {"ok": True, "event": row}


def record_skip(payload: dict) -> dict:
    """Persist a skip decision so the role stays out of later candidate lists."""
    key = str(payload.get("key") or "")
    reason = str(payload.get("reason") or "other")
    if not key:
        return {"ok": False, "error": "candidate key is required"}
    state = checkpoint.read_state(checkpoint.DEFAULT_STATE)
    skipped = state.get("skipped_candidates")
    skipped = dict(skipped) if isinstance(skipped, dict) else {}
    skipped[key] = {"reason": reason, "at": _now()}
    saved = _save_state({"skipped_candidates": skipped})
    if not saved.get("ok"):
        return {"ok": False, "error": saved.get("output") or "could not save skip decision"}
    row = {
        "at": _now(), "run_id": str(payload.get("run_id") or ""),
        "company": str(payload.get("company") or ""),
        "key": key,
        "event": "skip", "title": str(payload.get("title") or ""),
        "reason": reason,
    }
    _append_jsonl(FUNNEL_PATH, [row])
    return {"ok": True, "event": row}


def review_proposal(payload: dict) -> dict:
    """Propose a rule review only. Deliberately writes nothing."""
    reason = str(payload.get("reason") or "other")
    company = str(payload.get("company") or "a company")
    title = str(payload.get("title") or "this role")
    proposal = (
        f"Review proposed for {company} / {title}: '{reason}'. "
        "No rule was changed. A human must confirm the evidence before any filter edit."
    )
    return {"ok": True, "proposal": proposal, "writes": []}


def promote_held(key: str) -> dict:
    if not key or "/" in key or "\\" in key:
        return {"ok": False, "error": "invalid held role key"}
    rows = _state_value("held_roles", [])
    rows = [row for row in rows if isinstance(row, dict)]
    found = False
    for row in rows:
        if str(row.get("key") or "") == key:
            row["status"] = "promoted"
            row["stage"] = "Promoted"
            found = True
    if not found:
        return {"ok": False, "error": "held role not found"}
    saved = _save_state({"held_roles": rows})
    return {"ok": saved["ok"], "key": key, "output": saved.get("output", "")}


def funnel_summary(limit: int = 200) -> dict:
    rows = []
    try:
        lines = FUNNEL_PATH.read_text(encoding="utf-8-sig").splitlines()
    except OSError:
        lines = []
    for line in lines[-limit:]:
        try:
            payload = json.loads(line)
        except ValueError:
            continue
        if isinstance(payload, dict):
            rows.append(payload)
    return {"ok": True, "events": rows[-limit:]}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)

    def file_command(name: str, help_text: str):
        command = sub.add_parser(name, help=help_text)
        command.add_argument("--file", required=True, help="JSON payload file under data/state")
        return command

    file_command("record-scan", "write first-seen snapshots, funnel records, and held roles")
    file_command("record-jd", "append a JD-gate decision to the funnel")
    file_command("record-skip", "append an explicit skip reason to the funnel")
    file_command("review-proposal", "propose a rule review without writing rules")
    promote = sub.add_parser("promote-held", help="promote one held role for preparation")
    promote.add_argument("--key", required=True)
    sub.add_parser("funnel", help="read the recent funnel log")
    args = parser.parse_args(argv)

    payload = {}
    if getattr(args, "file", None):
        try:
            payload = json.loads(Path(args.file).read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as error:
            emit({"ok": False, "error": f"unreadable payload: {error}"})
            return 2

    if args.command == "record-scan":
        emit(record_scan(payload))
    elif args.command == "record-jd":
        emit(record_jd(payload))
    elif args.command == "record-skip":
        emit(record_skip(payload))
    elif args.command == "review-proposal":
        emit(review_proposal(payload))
    elif args.command == "promote-held":
        emit(promote_held(args.key))
    else:
        emit(funnel_summary())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
