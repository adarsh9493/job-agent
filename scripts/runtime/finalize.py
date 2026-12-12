#!/usr/bin/env python
"""Record a finished application: tracker, per-job record, narrow mail check, archive.

    python scripts/runtime/finalize.py --folder data/applications/current/ACME_123 \
        --applied-by Agent

This is the deterministic data step the UI runs after Agent apply succeeds or after
"Applied manually". It updates the Excel tracker (source of truth), writes one
per-job record, performs a narrow job-mail check for the same company/portal only,
and moves the job out of `current/` so it cannot be applied to twice.
"""
from __future__ import annotations

import argparse
import re
import shutil
import socket
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for helper in (ROOT / "scripts" / "runtime",):
    if str(helper) not in sys.path:
        sys.path.insert(0, str(helper))

from _common import DATA, STATE_PATH, emit, norm  # noqa: E402
import checkpoint  # noqa: E402
import mail_read  # noqa: E402
import tracker  # noqa: E402

CURRENT = DATA / "applications" / "current"
HISTORY = DATA / "applications" / "history"
APPLIED_BY = {"agent": "Agent", "manual": "Manual"}
PORTAL_HOSTS = ("greenhouse.io", "lever.co", "ashbyhq.com", "smartrecruiters.com",
                "myworkdayjobs.com", "workday.com", "icims.com", "taleo.net",
                "successfactors.com", "jobvite.com")


def _now() -> str:
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def job_meta(folder: Path) -> dict:
    try:
        text = (folder / "Job.md").read_text(encoding="utf-8-sig", errors="replace")
    except OSError:
        return {}
    meta = {}
    for line in text.splitlines()[:60]:
        if line.startswith("# ") and "title" not in meta:
            meta["title"] = line[2:].strip()
        match = re.match(r"-\s*([A-Za-z ]+):\s*(.*)", line.strip())
        if match:
            meta[match.group(1).strip().lower()] = match.group(2).strip()
    return meta


def _score(value) -> int | None:
    match = re.search(r"\d+", str(value or ""))
    return int(match.group()) if match else None


def portal_domain(url: str) -> str:
    host = (re.sub(r"^https?://", "", str(url or "")).split("/", 1)[0]).lower()
    for candidate in PORTAL_HOSTS:
        if host.endswith(candidate) or f".{candidate}" in host:
            return candidate
    return host[4:] if host.startswith("www.") else host


def record_in_tracker(meta: dict, applied_by: str, score: int | None) -> dict:
    company = str(meta.get("company") or "").strip()
    title = str(meta.get("title") or "").strip()
    job_id = str(meta.get("job id") or "").strip()
    url = str(meta.get("job link") or "").strip()
    if not company or not title:
        return {"ok": False, "error": "Job.md is missing company/title"}
    job_id = "" if job_id.lower() in ("", "not listed") else job_id
    note = f"Applied by {applied_by}"
    attempts = []
    if job_id:
        attempts.append({"job_id": job_id})
    if url:
        attempts.append({"url": url})
    if title and not job_id:
        attempts.append({"title": title})
    updated = {"ok": False}
    for match in attempts or [{}]:
        try:
            updated = tracker.update(company, job_id=match.get("job_id"),
                                     url=match.get("url"), title=match.get("title"),
                                     status="Applied", match=score, note=note,
                                     date=date.today().isoformat())
        except Exception:
            updated = {"ok": False}
            try:
                tracker.initialize()
            except Exception:
                pass
        if updated.get("ok"):
            break
    if updated.get("ok"):
        return {"ok": True, "added": False, "row": updated.get("row")}
    try:
        tracker.initialize()
    except Exception:
        pass
    try:
        added = tracker.add(company, title, job_id=job_id or None, url=url or None,
                            status="Applied", match=score, notes=note,
                            date=date.today().isoformat(),
                            portal=portal_domain(url), location=meta.get("location"))
    except Exception as error:
        return {"ok": False, "error": f"tracker unavailable: {error}"}
    return {"ok": bool(added.get("ok")), "added": bool(added.get("ok")),
            "row": added.get("row"), "error": added.get("error")}


def check_mail(company: str, url: str, since_days: int = 7) -> dict:
    """Narrow query: one portal sender domain plus recent date; company match only."""
    domain = portal_domain(url)
    if not domain or "." not in domain:
        return {"ok": False, "reason": "no portal domain on this posting", "checked": False}
    since = (date.today() - timedelta(days=since_days)).isoformat()
    previous = socket.getdefaulttimeout()
    try:
        socket.setdefaulttimeout(15)
        result = mail_read.search(domain, since, limit=20)
    except Exception as error:  # no credentials, offline, or IMAP unavailable
        return {"ok": False, "checked": False, "domain": domain, "since": since,
                "reason": str(error)[:200]}
    finally:
        socket.setdefaulttimeout(previous)
    tokens = {token for token in re.findall(r"[a-z0-9]+", company.lower())
              if len(token) > 2}
    hits = []
    for message in result.get("messages") or []:
        text = f"{message.get('from', '')} {message.get('subject', '')}".lower()
        if any(token in text for token in tokens):
            hits.append({"date": message.get("date"), "from": message.get("from"),
                         "subject": message.get("subject")})
    return {"ok": True, "checked": True, "domain": domain, "since": since,
            "matches": hits[:10], "matched": bool(hits)}


def _unique_destination(key: str) -> Path:
    target = HISTORY / key
    if not target.exists():
        return target
    return HISTORY / f"{key}_{datetime.now().strftime('%Y%m%d%H%M%S')}"


def move_out_of_ready(folder: Path) -> dict:
    if not folder.is_dir():
        return {"moved": False, "reason": "folder already gone"}
    HISTORY.mkdir(parents=True, exist_ok=True)
    target = _unique_destination(folder.name)
    try:
        shutil.move(str(folder), str(target))
    except OSError as error:
        return {"moved": False, "reason": str(error)}
    return {"moved": True, "destination": str(target)}


def finalize(folder, applied_by: str = "Agent", check_mail_too: bool = True) -> dict:
    folder = Path(folder)
    applied_by = APPLIED_BY.get(str(applied_by).lower(), "Manual")
    meta = job_meta(folder)
    score = _score(meta.get("match score"))
    tracked = record_in_tracker(meta, applied_by, score)
    if not tracked.get("ok"):
        return {"ok": False, "error": tracked.get("error") or "tracker update failed"}

    state = checkpoint.read_state(STATE_PATH)
    key = folder.name
    records = state.get("application_records")
    records = records if isinstance(records, dict) else {}
    record = {
        "company": meta.get("company", ""), "title": meta.get("title", ""),
        "job_id": meta.get("job id", ""), "url": meta.get("job link", ""),
        "match": score, "applied_by": applied_by, "applied_at": _now(),
        "status": "Applied", "folder": str(folder),
        "follow_up": (date.today() + timedelta(days=7)).isoformat(),
    }
    records[key] = record
    stages = state.get("job_stages")
    stages = stages if isinstance(stages, dict) else {}
    apply_jobs = state.get("apply_jobs") if isinstance(state.get("apply_jobs"), dict) else {}
    stage_keys = [name for name, row in stages.items()
                  if isinstance(row, dict)
                  and (row.get("folder") == key or name == key)]
    for stage_key in stage_keys:
        stages[stage_key].update({
            "stage": "applied_manual" if applied_by == "Manual" else "applied_agent",
            "folder": key, "applied_at": _now(),
            "company": meta.get("company", ""), "title": meta.get("title", ""),
            "url": meta.get("job link", ""),
        })
    apply_jobs.pop(key, None)
    choices = state.get("apply_choices") if isinstance(state.get("apply_choices"), dict) else {}
    choices.pop(key, None)
    preparation = state.get("preparation_requests")
    if isinstance(preparation, list):
        for row in preparation:
            if isinstance(row, dict) and (
                    str(row.get("url") or "") == meta.get("job link")
                    or norm(row.get("title")) == norm(meta.get("title"))):
                row["status"] = "done"
    checkpoint.save(STATE_PATH, {"application_records": records,
                                  "apply_jobs": apply_jobs,
                                  "apply_choices": choices,
                                  "job_stages": stages,
                                  "preparation_requests": preparation or []},
                    replace=("apply_jobs", "apply_choices", "preparation_requests"))

    mail = {"checked": False, "reason": "skipped"}
    if check_mail_too:
        mail = check_mail(str(meta.get("company") or ""), str(meta.get("job link") or ""))
        records[key]["mail"] = mail
        requests = state.get("mail_check_requests")
        requests = requests if isinstance(requests, list) else []
        if not mail.get("checked"):
            requests.append({"company": record["company"], "url": record["url"],
                             "domain": portal_domain(record["url"]),
                             "status": "pending", "at": _now(),
                             "reason": mail.get("reason", "")})
        checkpoint.save(STATE_PATH, {"application_records": records,
                                      "mail_check_requests": requests},
                        replace=("mail_check_requests",))

    moved = move_out_of_ready(folder)
    record["archive"] = moved
    try:
        checkpoint.save(STATE_PATH, {"application_records": records})
    except (OSError, ValueError):
        pass
    try:
        applied_total = tracker.metrics().get("applied", 0)
    except Exception:
        applied_total = None
    return {"ok": True, "applied_by": applied_by, "tracker": tracked,
            "mail": mail, "archive": moved, "record": record,
            "metrics": applied_total}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--folder", required=True, type=Path)
    parser.add_argument("--applied-by", default="Agent", choices=("Agent", "Manual", "agent", "manual"))
    parser.add_argument("--skip-mail", action="store_true")
    args = parser.parse_args(argv)
    result = finalize(args.folder, args.applied_by, not args.skip_mail)
    emit(result)
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
