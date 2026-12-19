#!/usr/bin/env python
"""Full job-description matching terminal adapter.

    python scripts/runtime/match_job.py analyze --jd path/to/job-description.md
    python scripts/runtime/match_job.py evaluate --jd path --title "..." --company "..."
    python scripts/runtime/match_job.py evaluate --job-folder path/to/job/folder
    python scripts/runtime/match_job.py rank --job-folder folder1 --job-folder folder2
    python scripts/runtime/match_job.py rank --jobs-json jobs.json --tiers A,B

All logic lives in `scripts/services/jd_analysis_service.py`,
`candidate_evidence_service.py`, and `matching_service.py` so a future UI/API can call the same
functions. Missing JDs are reported as incomplete analyses, never as weak matches.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

_RUNTIME_DIR = Path(__file__).resolve().parent
_SCRIPTS_DIR = _RUNTIME_DIR.parent
for _entry in (str(_RUNTIME_DIR), str(_SCRIPTS_DIR)):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

from services import (  # noqa: E402
    candidate_evidence_service,
    jd_analysis_service,
    matching_service,
    preferences_service,
    privacy,
    profile_service,
)
import cli_privacy  # noqa: E402

TIERS = {"A", "B", "C"}
_ACTIVE_ROOT = None


def _emit(payload) -> None:
    print(json.dumps(privacy.redact_sensitive(payload, root=_ACTIVE_ROOT), ensure_ascii=False,
                     separators=(",", ":")))


def _emit_text(text) -> None:
    print(privacy.redact_text(text, root=_ACTIVE_ROOT))


def _read_text(path: str | None) -> str:
    if not path:
        return ""
    return Path(path).read_text(encoding="utf-8-sig", errors="replace")


def _job_from_args(args) -> dict:
    if getattr(args, "job_folder", None):
        return matching_service.load_job_folder(args.job_folder)
    return {
        "jd_text": _read_text(args.jd),
        "title": args.title or "",
        "company": args.company or "",
        "location": args.location or "",
        "url": args.url or "",
        "job_id": args.job_id or "",
        "employment_type": getattr(args, "employment_type", "") or "",
    }


def _profile_and_preferences(root):
    read = profile_service.read_profile(root)
    profile = read["profile"] if read["valid"] else None
    preferences = preferences_service.load_preferences(root) if profile else {}
    return profile, preferences, read


def _evaluate(args, root) -> dict:
    job = _job_from_args(args)
    profile, preferences, profile_read = _profile_and_preferences(root)
    evidence = candidate_evidence_service.load_candidate_evidence(root)
    result = matching_service.evaluate_job(
        job, profile=profile, preferences=preferences, candidate_evidence=evidence, root=root
    )
    if not profile_read["exists"]:
        result.setdefault("candidate_warnings", []).append(
            "profile.json is missing; run onboarding init and confirm profile details"
        )
    return result


def _load_jobs_json(path: str) -> list[dict]:
    data = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    if isinstance(data, dict):
        data = data.get("jobs") or []
    jobs = []
    for item in data if isinstance(data, list) else []:
        if not isinstance(item, dict):
            continue
        job = dict(item)
        if not job.get("jd_text") and job.get("jd_path"):
            job["jd_text"] = _read_text(job["jd_path"])
        jobs.append(job)
    return jobs


def main(argv: list[str] | None = None) -> int:
    global _ACTIVE_ROOT
    parser = cli_privacy.RedactingArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", default=None,
                        help="explicit profile root (default: JOB_AGENT_PROFILE_DIR/my_profile)")
    sub = parser.add_subparsers(dest="command", required=True)

    analyze = sub.add_parser("analyze", help="extract structured JD requirements and constraints")
    analyze.add_argument("--jd", required=True)
    analyze.add_argument("--title", default="")
    analyze.add_argument("--company", default="")
    analyze.add_argument("--location", default="")
    analyze.add_argument("--url", default="")
    analyze.add_argument("--job-id", default="")
    analyze.add_argument("--employment-type", default="")

    evaluate = sub.add_parser("evaluate", help="evaluate one job against the confirmed profile")
    group = evaluate.add_mutually_exclusive_group(required=True)
    group.add_argument("--jd")
    group.add_argument("--job-folder")
    evaluate.add_argument("--title", default="")
    evaluate.add_argument("--company", default="")
    evaluate.add_argument("--location", default="")
    evaluate.add_argument("--url", default="")
    evaluate.add_argument("--job-id", default="")
    evaluate.add_argument("--employment-type", default="")

    rank = sub.add_parser("rank", help="evaluate and rank multiple jobs")
    rank.add_argument("--job-folder", action="append", default=[])
    rank.add_argument("--jobs-json")
    rank.add_argument("--tiers", default="",
                      help="comma-separated tiers to include, e.g. A,B")
    rank.add_argument("--min-score", type=int, default=None)
    rank.add_argument("--no-incomplete", action="store_true",
                      help="exclude jobs whose JD could not be evaluated")
    rank.add_argument("--text", action="store_true", help="print ranking explanation as text")

    args = parser.parse_args(argv)
    root = Path(args.root) if args.root else None
    _ACTIVE_ROOT = cli_privacy.redaction_root(root)

    if args.command == "analyze":
        job = _job_from_args(args)
        _emit(jd_analysis_service.analyze_job_description(
            job["jd_text"], title=job["title"], company=job["company"],
            location=job["location"], url=job["url"], job_id=job["job_id"],
            employment_type=job.get("employment_type", ""),
        ))
        return 0

    if args.command == "evaluate":
        result = _evaluate(args, root)
        _emit(result)
        return 0

    if args.command == "rank":
        jobs = []
        for folder in args.job_folder:
            jobs.append(matching_service.load_job_folder(folder))
        if args.jobs_json:
            jobs.extend(_load_jobs_json(args.jobs_json))
        if not jobs:
            print("rank needs --job-folder or --jobs-json", file=sys.stderr)
            return 2
        requested_tiers = {tier.strip().upper() for tier in args.tiers.split(",") if tier.strip()}
        invalid = requested_tiers - TIERS
        if invalid:
            print(f"unknown tier(s): {', '.join(sorted(invalid))}", file=sys.stderr)
            return 2
        profile, preferences, _ = _profile_and_preferences(root)
        report = matching_service.rank_jobs_report(
            jobs, profile=profile, preferences=preferences, root=root,
            tiers=requested_tiers or None, min_score=args.min_score,
            include_incomplete=not args.no_incomplete,
        )
        if args.text:
            _emit_text(matching_service.explain_ranking(report["ranked"]))
            if report["omitted"]:
                print(f"omitted by explicit filters: {len(report['omitted'])}", file=sys.stderr)
        else:
            _emit(report)
        return 0

    return 2


if __name__ == "__main__":
    raise SystemExit(cli_privacy.run_safely(main))
