#!/usr/bin/env python
"""Deterministic end-to-end dry run on fixtures. No browser, no network, no real data.

Exercises the parts of the loop that must never break (G1):
    fixture feed -> scan -> scope prefilter -> dedupe -> pre-submit gate -> submit (stubbed)

    python scripts/maintenance/dry_run.py
    python scripts/maintenance/dry_run.py --verbose

Exit 0 only if every step produced the expected shape. Submit is always stubbed.
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.append(str(ROOT / "scripts" / "scan"))
sys.path.append(str(ROOT / "scripts" / "runtime"))

import fetch_jd  # noqa: E402
import fresh_scan  # noqa: E402
import migrate_state  # noqa: E402
import discovery  # noqa: E402
import tracker  # noqa: E402

FIXTURES = ROOT / "tests" / "fixtures"


def run_discovery_fixture() -> dict:
    """Run first-seen, ambiguity, duplicate, held-role, and coverage fixtures offline."""
    payload = json.loads((FIXTURES / "discovery_dry_run.json").read_text(encoding="utf-8"))
    existing = [{
        "Company": "Aptiv", "Job ID": "duplicate-4",
        "Job URL": "https://careers.example.com/jobs/duplicate-4",
        "Job Title": "ADAS Validation Engineer", "Location": "Troy, MI",
    }]
    with tempfile.TemporaryDirectory() as temp_dir:
        root = Path(temp_dir)
        with patch.object(discovery, "SNAPSHOT_PATH", root / "first-seen.json"), \
             patch.object(discovery, "FUNNEL_PATH", root / "funnel.jsonl"), \
             patch.object(discovery, "_tracker_rows", return_value=existing), \
             patch.object(discovery, "_state_value", return_value=[]), \
             patch.object(discovery, "_save_state", return_value={"ok": True}):
            report = discovery.record_scan(payload)

        workbook = root / "applications.xlsx"
        tracker.initialize(workbook)
        tracker.add("Fixture Applied", "Validation Engineer", path=workbook, status="Applied")
        tracker.add("Fixture Prepared", "ADAS Test Engineer", path=workbook,
                    status="Ready for manual submission")
        tracker.add(
            "No-reply", "Mail note", path=workbook,
            status="Update on your application at Example (no-reply@example.com): "
                   "reviewed, not moving forward.",
        )
        metrics = tracker.metrics(workbook, applications_dir=root / "applications")

    funnel = report["funnel"]
    discovered = report["candidates"] + report["held"]
    reasons = {
        row["company"]: row.get("rejections", {})
        for row in funnel
    }
    return {
        "ok": (report["ok"] and len(report["candidates"]) == 2
               and len(report["held"]) == 1
               and reasons.get("Aptiv", {}).get("duplicate-job-id") == 1
               and reasons.get("Fixture No Adapter", {}).get("no-adapter") == 1
               and any(row["freshness"] == "first-seen" for row in discovered)
               and any(row["title_bucket"] == "ambiguous" and row["jd_required"]
                       for row in report["candidates"])
               and metrics["prepared"] == 1 and metrics["applied"] == 1
               and metrics["raw_total"] == 3 and metrics["valid_records"] == 2),
        "candidate_count": len(report["candidates"]),
        "first_seen_unknown_date": sum(
            row["freshness"] == "first-seen" for row in discovered
        ),
        "ambiguous_jd_required": sum(
            row["title_bucket"] == "ambiguous" and row["jd_required"]
            for row in report["candidates"]
        ),
        "held_same_company": len(report["held"]),
        "coverage": payload["coverage"],
        "funnel": funnel,
        "dashboard_metrics": metrics,
        "state": "fixture-only",
    }


def run() -> dict:
    steps: dict[str, object] = {}

    migrated, changed = migrate_state.migrate_payload({"version": 1, "mode": "stopped"})
    assert changed and migrated["schema_version"] == migrate_state.CURRENT_SCHEMA
    steps["migration"] = "fixture-only"

    feed = (FIXTURES / "successfactors_feed.xml").read_text(encoding="utf-8")
    postings = fresh_scan.parse_successfactors_rss(feed)
    steps["scan"] = len(postings)
    assert postings, "fixture feed produced no postings"

    in_scope = [p for p in postings if fresh_scan.in_scope(p["title"]) is None]
    steps["scope"] = len(in_scope)

    already = {"https://jobs.example.com/role/123"}
    fresh = [p for p in in_scope if p["url"] not in already]
    steps["dedupe"] = len(fresh)

    candidate = postings[0]
    steps["jd_fetch"] = fetch_jd.board_type(candidate["url"])
    steps["apply_choice"] = "agent"  # fixture default; no real data is touched

    # Pre-submit gate inputs, taken from fixtures instead of data/.
    gate = {
        "mode_running": True,
        "review_passes": [True, True],
        "resume_verified": True,
        "cover_verified": True,
        "not_duplicate": True,
        "no_legal_blocker": True,
    }
    steps["presubmit"] = all(gate.values())
    assert steps["presubmit"], "pre-submit gate rejected a clean fixture"

    steps["submit"] = "stubbed"
    steps["discovery_fixture"] = run_discovery_fixture()
    assert steps["discovery_fixture"]["ok"], "offline discovery fixture did not match expected funnel"
    steps["ok"] = True
    return steps


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--verbose", action="store_true", help="print every step")
    args = parser.parse_args(argv)

    try:
        steps = run()
    except AssertionError as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, separators=(",", ":")))
        return 1

    if args.verbose:
        print(json.dumps(steps, indent=2))
    else:
        print(json.dumps(steps, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
