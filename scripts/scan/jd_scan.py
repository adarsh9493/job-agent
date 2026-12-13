#!/usr/bin/env python
"""JD-driven board scan (Part C pipeline wired for the UI).

Fetches every approved board with the existing scanners, runs the C1 gates and JD scoring,
and returns entries shaped for `discovery.record-scan` (counts, rejection_counts, candidates).
Nothing here writes state; the server's progress callback does that through the data helper.
"""
from __future__ import annotations

import json
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
for helper in ("scripts/runtime", "scripts/scan"):
    path = str(ROOT / helper)
    if path not in sys.path:
        sys.path.insert(0, path)

import discovery  # noqa: E402
import fresh_scan  # noqa: E402
import jd_score  # noqa: E402

REJECT_SAMPLE_LIMIT = 40
COMPANY_TIMEOUT = 120.0
TIMEOUT_GRACE = 30.0


def load_config() -> dict:
    path = ROOT / "config" / "search-profile.json"
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return payload if isinstance(payload, dict) else {}


def _scored_view(record: dict) -> dict:
    return {key: record.get(key) for key in
            ("tier", "score", "alignment", "overlap", "matched", "gaps", "evidence",
             "jd_status", "jd_method", "jd_attempts", "provisional", "limited_evidence",
             "penalties")}


def scan_board(row: dict, profile: dict, config: dict, provider: jd_score.JdProvider,
               skip_keys: set[str], max_days: int, baseline: bool,
               first_seen: dict | None = None) -> dict:
    key = str(row.get("key") or "")
    company = str(row.get("name") or key)
    entry = {"key": key, "company": company, "status": "no_adapter", "adapter": None,
             "counts": {"found": 0}, "found": 0, "title_pass": 0, "fresh": 0,
             "candidates": [], "near_misses": [], "ambiguous": [], "rejected": [],
             "rejection_counts": {}, "scored": [], "blocked": bool(row.get("blocked")),
             "category": str(row.get("category") or ""),
             "ats": str((row.get("ats") or {}).get("type") if isinstance(row.get("ats"), dict)
                        else row.get("ats") or "")}
    specs = fresh_scan.company_specs(row)
    if not specs:
        entry["rejection_counts"]["no-adapter"] = 1
        return entry

    jobs = None
    used = None
    for spec in specs:
        jobs = fresh_scan.fetch_board(spec)
        if jobs is not None:
            used = spec
            break
    if jobs is None:
        entry["status"] = "unreachable"
        entry["rejection_counts"]["board-unreachable"] = 1
        return entry

    entry["status"] = "ok"
    entry["ats"] = str(used["type"])
    entry["adapter"] = {"type": used["type"], "token": used.get("token"),
                        "host": used.get("host"), "base": used.get("base")}
    entry["found"] = len(jobs)
    entry["counts"]["found"] = len(jobs)

    def reject(reason: str, posting: dict) -> None:
        counts = entry["rejection_counts"]
        counts[reason] = int(counts.get(reason) or 0) + 1
        if len(entry["rejected"]) < REJECT_SAMPLE_LIMIT:
            entry["rejected"].append({"reason": reason,
                                      "title": posting.get("title", ""),
                                      "url": posting.get("url", "")})

    for raw in jobs:
        posting = fresh_scan.normalize_posting(raw, company, key, str(used["type"]))
        title = str(posting.get("title") or "")
        location = str(posting.get("location") or "")
        # Statistics independent of the gate order: how many postings even have a
        # test/validation title, and how many of those are inside the window.
        title_ok = jd_score.title_gate(title, profile) == ""
        age_ok, _reason = jd_score.age_ok(posting.get("posted", ""), max_days)
        if title_ok:
            entry["title_pass"] += 1
            if age_ok and jd_score.location_gate(location)[0]:
                entry["fresh"] += 1

        posting["key"] = discovery._job_key(key, str(posting.get("job_id") or ""),
                                            str(posting.get("url") or ""))
        posting["category"] = str(row.get("category") or "")
        result = jd_score.evaluate(posting, profile, config, provider, skip_keys,
                                   first_seen=first_seen or {})
        method = str(result.get("jd_method") or "")
        if method:
            methods = entry["counts"].setdefault("jd_methods", {})
            methods[method] = int(methods.get(method) or 0) + 1
        if result["status"] == "near_miss":
            entry["near_misses"].append(result)
            continue
        if result["status"] != "candidate":
            reject(str(result.get("reason") or "unknown"), posting)
            continue
        job_key = discovery._job_key(key, str(posting.get("job_id") or ""),
                                     str(posting.get("url") or ""))
        result["key"] = job_key or result["key"]
        label, _rank = fresh_scan.freshness_label(result.get("posted") or "", max_days,
                                                  baseline)
        posting = {**posting, "key": result["key"], "title_bucket": "in", "freshness": label,
                   "posted": result.get("posted") or "", "company_key": key}
        entry["candidates"].append(posting)
        entry["scored"].append(result)
    entry["counts"]["title"] = entry["title_pass"]
    return entry


def scan_all(focus: str = "", max_days: int = 7, baseline: bool = False,
             resume_from: list[str] | None = None, progress=None) -> dict:
    del focus  # the profile drives the scan now; kept for the caller's signature
    profile = jd_score.load_profile()
    config = load_config()
    scan_cfg = config.get("scan") or {}
    provider = jd_score.JdProvider(int(scan_cfg.get("min_jd_chars", 400)),
                                   int(scan_cfg.get("jd_fetch_cap", 60)))
    try:
        skipped = discovery._state_value("skipped_candidates", {})
    except Exception:
        skipped = {}
    skip_keys = set(skipped) if isinstance(skipped, dict) else set()
    snapshot = discovery._read_json(discovery.SNAPSHOT_PATH, {"jobs": {}})
    first_seen = {str(key): str((value or {}).get("first_seen_at") or "")[:10]
                  for key, value in (snapshot.get("jobs") or {}).items()
                  if isinstance(value, dict)}

    companies = fresh_scan.approved_companies()
    resume = set(resume_from or [])
    selected = [row for row in companies if not resume or row["key"] in resume] if resume else companies
    cap = int(scan_cfg.get("max_companies_per_scan", 200) or 200)
    capped = False
    if len(selected) > cap:
        selected = sorted(selected, key=lambda row: str(row.get("last_checked") or ""))[:cap]
        capped = True
    pending = {row["key"] for row in selected}
    entries: dict[str, dict] = {}
    started_at = {str(row["key"]): time.monotonic() for row in selected}
    timeout_s = float(scan_cfg.get("scan_timeout_seconds", 1500) or 1500)
    deadline = time.monotonic() + timeout_s
    timed_out = False
    not_reached = 0

    def finish(row: dict, entry: dict) -> None:
        entry["index"] = row.get("index", 999)
        entry["duration_s"] = round(time.monotonic() - started_at.get(
            str(entry.get("key")), time.monotonic()), 1)
        entries[entry["key"]] = entry
        pending.discard(entry["key"])
        if progress is not None:
            progress(len(entries), len(selected), sorted(pending), entry)

    def stopped_entry(row: dict, status: str, reason: str) -> dict:
        return {"key": row["key"], "company": row["name"], "status": status,
                "adapter": None, "counts": {"found": 0}, "found": 0, "title_pass": 0,
                "fresh": 0, "candidates": [], "near_misses": [], "ambiguous": [],
                "rejected": [], "rejection_counts": {}, "scored": [], "blocked": False,
                "reason": reason, "category": str(row.get("category") or ""),
                "ats": str((row.get("ats") or {}).get("type")
                           if isinstance(row.get("ats"), dict) else row.get("ats") or "")}

    pool = ThreadPoolExecutor(max_workers=fresh_scan.MAX_WORKERS)
    try:
        queue = list(selected)
        index = 0
        while index < len(queue):
            if time.monotonic() >= deadline:
                timed_out = True
                break
            wave = queue[index:index + fresh_scan.MAX_WORKERS]
            index += len(wave)
            futures = {pool.submit(scan_board, row, profile, config, provider, skip_keys,
                                   max_days, baseline, first_seen): row for row in wave}
            for future, row in futures.items():
                limit = COMPANY_TIMEOUT
                if time.monotonic() >= deadline:
                    limit = TIMEOUT_GRACE
                try:
                    entry = future.result(timeout=limit)
                except TimeoutError:
                    entry = stopped_entry(row, "unreachable", "company timeout")
                except Exception as error:  # one broken board must not abort the scan
                    entry = stopped_entry(row, "unreachable", f"scan-error: {error}"[:300])
                    entry["rejection_counts"] = {"scan-error": 1}
                finish(row, entry)
    finally:
        pool.shutdown(wait=False, cancel_futures=True)

    if index < len(queue):
        timed_out = True
        for row in queue[index:]:
            finish(row, stopped_entry(row, "not_reached", "scan timeout"))
            not_reached += 1

    ordered = [entries[row["key"]] for row in companies if row["key"] in entries]
    summary = {
        "capped": capped,
        "timed_out": timed_out,
        "not_reached": not_reached,
        "postings": sum(int(entry.get("found") or 0) for entry in ordered),
        "title_pass": sum(int(entry.get("title_pass") or 0) for entry in ordered),
        "fresh": sum(int(entry.get("fresh") or 0) for entry in ordered),
        "scored": provider.counts["fetched"] + provider.counts["cached"]
        + provider.counts["listing"] + provider.counts["unavailable"],
        "fetched": provider.counts["fetched"],
        "cached": provider.counts["cached"],
        "unavailable": provider.counts["unavailable"],
        "pipeline_candidates": sum(len(entry.get("candidates") or []) for entry in ordered),
        "near_misses": sum(len(entry.get("near_misses") or []) for entry in ordered),
    }
    return {"mode": "all", "baseline": baseline, "max_days": max_days,
            "companies": ordered,
            "coverage": fresh_scan.coverage_report(companies, ordered),
            "summary": summary}
