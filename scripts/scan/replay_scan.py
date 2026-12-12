#!/usr/bin/env python
"""Replay a captured scan through the JD-driven pipeline (Part C7).

    python scripts/scan/replay_scan.py --postings <captured.json> [--report docs/audits/SCAN_FIX_REPORT.md]

The postings file is the capture from the 12/12/2026 scan (company, title, location, posted,
url, and the old gate label for each posting). The script copies data/ to a temp directory,
points JOB_AGENT_DATA_DIR at it, and never touches the real data folder.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
from collections import Counter
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def prepare_data(source: Path) -> Path:
    target = Path(tempfile.mkdtemp(prefix="ja-replay-")) / "data"
    for item in source.iterdir():
        if item.name == "browser-profile":
            continue
        destination = target / item.name
        if item.is_dir():
            shutil.copytree(item, destination)
        else:
            shutil.copy2(item, destination)
    return target


EXAMPLES = [
    ("Waymo", "Systems Test Engineer"),
    ("General Motors", "Integration and Validation engineer"),
    ("General Motors", "Staff Software Systems Engineer - Autonomous Vehicles Validation"),
    ("General Motors", "Principal TLM, Driving Behavior Validation"),
    ("General Motors", "Staff Engineer, Systems Test / QA"),
    ("Stellantis", "Autodrive Functional Integration Engineer"),
    ("Lucid Motors", "Sr. Test Engineer, DU"),
    ("PACCAR", "ECU Test Engineer"),
    ("Bosch", "V&V Test Manager"),
    ("Zoox (Amazon)", "Data Scientist - Perception Verification and Validation"),
]

ACCEPTANCE_TITLES = [
    ("Waymo", "Systems Test Engineer"),
    ("General Motors", "Integration and Validation engineer"),
    ("General Motors", "Driving Behavior Validation"),
]


def classify_example(record: dict | None, rejection: dict | None) -> str:
    if record:
        return f"candidate: {record['tier']} ({record['score']}) via {record['jd_status']}"
    if rejection:
        return f"rejected: {rejection['reason']}"
    return "not in the capture"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--postings", type=Path,
                        default=Path(tempfile.gettempdir()) / "ja-audit" / "scan_repro.json")
    parser.add_argument("--data", type=Path, default=ROOT / "data")
    parser.add_argument("--report", type=Path, default=ROOT / "docs" / "audits" / "SCAN_FIX_REPORT.md")
    parser.add_argument("--json-out", type=Path,
                        default=Path(tempfile.gettempdir()) / "ja-audit" / "replay_c.json")
    args = parser.parse_args(argv)

    posts = json.loads(args.postings.read_text(encoding="utf-8"))
    data_dir = prepare_data(args.data)
    os.environ["JOB_AGENT_DATA_DIR"] = str(data_dir)
    sys.path.insert(0, str(ROOT / "scripts" / "scan"))
    sys.path.insert(0, str(ROOT / "scripts" / "runtime"))

    import jd_score  # noqa: E402
    import fresh_scan  # noqa: E402

    profile = jd_score.load_profile()
    config = json.loads((ROOT / "config" / "search-profile.json").read_text(encoding="utf-8"))
    scan_cfg = config.get("scan") or {}
    provider = jd_score.JdProvider(int(scan_cfg.get("min_jd_chars", 400)),
                                   int(scan_cfg.get("jd_fetch_cap", 60)))

    skipped = {}
    try:
        state = json.loads((data_dir / "state" / "state.json").read_text(encoding="utf-8-sig"))
        skipped = state.get("skipped_candidates") or {}
    except (OSError, ValueError):
        pass
    skip_keys = set(skipped) if isinstance(skipped, dict) else set()

    old_counts = Counter()
    new_counts = Counter()
    candidates: list[dict] = []
    rejections: list[dict] = []
    outcomes: dict[tuple[str, str], dict] = {}
    total = 0
    max_age = int(scan_cfg.get("max_age_days", 7))
    today = date.today()

    for company_block in posts["companies"]:
        company = company_block["company"]
        for post in company_block["posts"]:
            total += 1
            old_counts[post.get("gate") or "candidate"] += 1
            posting = {**post, "company": company,
                       "key": post.get("key")
                       or f"{company}|{post.get('title')}|{post.get('url')}"}
            outcome = jd_score.evaluate(posting, profile, config, provider, skip_keys)
            if outcome["status"] == "candidate":
                candidates.append(outcome)
                new_counts["candidate"] += 1
            else:
                rejections.append(outcome)
                new_counts[outcome["reason"]] += 1
            outcomes[(company.lower(), str(post.get("title") or "").lower())] = outcome

    # example rows + acceptance
    example_rows = []
    for company, title in EXAMPLES:
        record = next((row for row in candidates
                       if row["company"] == company and title.lower() in row["title"].lower()),
                      None)
        rejection = next((row for row in rejections
                          if row["company"] == company and title.lower() in row["title"].lower()),
                         None)
        example_rows.append({"company": company, "title": title,
                             "outcome": classify_example(record, rejection),
                             "tier": (record or {}).get("tier", ""),
                             "score": (record or {}).get("score", ""),
                             "jd_status": (record or {}).get("jd_status", "")})

    acceptance = []
    for row in candidates:
        try:
            age = (today - date.fromisoformat(str(row["posted"])[:10])).days
        except ValueError:
            age = 999
        if age > max_age:
            acceptance.append(f"FAIL: {row['company']} / {row['title']} is {age} days old")
    for row in candidates:
        if any(word in row["title"].lower()
               for word in ("powertrain", "battery", "architect", "ev charging")):
            acceptance.append(f"FAIL: excluded word in {row['company']} / {row['title']}")
    for company, title in ACCEPTANCE_TITLES:
        record = next((row for row in candidates
                       if row["company"] == company and title.lower() in row["title"].lower()),
                      None)
        rejection = next((row for row in rejections
                          if row["company"] == company and title.lower() in row["title"].lower()),
                         None)
        if record and record["jd_status"] in {"listing", "fetched", "cached"}:
            continue
        if rejection and rejection["reason"] == "below threshold":
            continue
        reason = (rejection or {}).get("reason") or "not found"
        acceptance.append(f"FAIL: {company} / {title} was not decided on its JD ({reason})")

    result = {
        "total_postings": total,
        "old_counts": dict(old_counts),
        "new_counts": dict(new_counts),
        "jd": provider.counts,
        "candidates": candidates,
        "rejections": rejections,
        "examples": example_rows,
        "acceptance": acceptance or ["PASS"],
    }
    args.json_out.parent.mkdir(parents=True, exist_ok=True)
    args.json_out.write_text(json.dumps(result, indent=1), encoding="utf-8")

    print(f"data dir: {data_dir}")
    print(json.dumps({"total": total, "old": dict(old_counts), "new": dict(new_counts),
                      "jd": provider.counts, "candidates": len(candidates),
                      "acceptance": result["acceptance"]}, indent=1))
    for row in candidates:
        print(f"  {row['company'][:18]:18} {row['title'][:52]:52} {row['posted']} "
              f"{row['tier']:8} score={row['score']:3} align={row['alignment']:5} "
              f"overlap={row['overlap']} via={row['jd_status']}")
    for row in example_rows:
        print(f"  EXAMPLE {row['company'][:16]:16} {row['title'][:46]:46} {row['outcome']}")

    write_report(args.report, result)
    return 0


def write_report(path: Path, result: dict) -> None:
    old = result["old_counts"]
    new = result["new_counts"]
    jd = result["jd"]
    total = result["total_postings"]
    excluded = sum(value for key, value in new.items() if key.startswith("exclude:"))
    duplicates = sum(value for key, value in new.items() if key.startswith("duplicate"))
    stages = [
        ("1. not US", new.get("non-US", 0)),
        ("2. older than 7 days", new.get("stale", 0)),
        ("2. no posted date", new.get("no-date", 0)),
        ("3. visa ineligible", new.get("visa-ineligible", 0)),
        ("4. excluded title word", excluded),
        ("5. no test/validation word", new.get("title-not-test", 0)),
        ("6. duplicate", duplicates),
        ("scored, below threshold", new.get("below threshold", 0)),
    ]
    lines = []
    lines.append("## Part C replay - old vs JD-driven scan (12/12/2026 capture)\n")
    lines.append(f"Postings replayed: **{total}**, from the same capture as `SCAN_DIAGNOSIS.md`. "
                 "JDs come from listing text when present, else the URL cache, else "
                 "`fetch_jd.py` (unchanged) under `data/discovery/jd-cache/`.\n")
    lines.append("### New pipeline funnel (first failing gate, in order)\n")
    lines.append("| Stage | Rejected here | Remaining |")
    lines.append("|---|---|---|")
    remaining = total
    for label, count in stages:
        remaining -= count
        lines.append(f"| {label} | {count} | {remaining} |")
    lines.append(f"| **candidates** | 0 | **{new.get('candidate', 0)}** |")
    lines.append("")
    lines.append("### Old pipeline rejections (first failing gate; different gate order)\n")
    lines.append("| Gate | Count |")
    lines.append("|---|---|")
    for gate, count in sorted(old.items(), key=lambda kv: -kv[1]):
        if gate.startswith("fresh:"):
            continue
        lines.append(f"| {gate} | {count} |")
    lines.append("")
    lines.append(f"JD acquisition: fetched **{jd.get('fetched', 0)}**, cached {jd.get('cached', 0)}, "
                 f"skipped by cap {jd.get('skipped_cap', 0)}, unavailable "
                 f"{jd.get('unavailable', 0)}, from listing text {jd.get('listing', 0)}. "
                 f"Only postings that reached the JD stage were fetched; the cap was "
                 f"{'reached' if jd.get('skipped_cap') else 'not reached'}.\n")
    lines.append("### Candidates\n")
    if result["candidates"]:
        lines.append("| Company | Title | Posted | Tier | Score | Align | Overlap | Matched | Gaps | JD |")
        lines.append("|---|---|---|---|---|---|---|---|---|---|")
        for row in result["candidates"]:
            lines.append(f"| {row['company']} | {row['title']} | {row['posted']} | {row['tier']} | "
                         f"{row['score']} | {row['alignment']} | {row['overlap']} | "
                         f"{', '.join(row['matched'][:3])} | {', '.join(row['gaps'][:3])} | "
                         f"{row['jd_status']}{' (provisional)' if row['provisional'] else ''} |")
    else:
        lines.append("No candidates.")
    lines.append("")
    scored_rejects = [row for row in result.get("rejections", [])
                      if row.get("reason") == "below threshold"]
    lines.append("### Scored but below threshold\n")
    if scored_rejects:
        lines.append("| Company | Title | Score | Align | Overlap | JD |")
        lines.append("|---|---|---|---|---|---|")
        for row in scored_rejects:
            lines.append(f"| {row.get('company')} | {row.get('title')} | {row.get('score')} | "
                         f"{row.get('alignment')} | {row.get('overlap')} | "
                         f"{row.get('jd_status')}"
                         f"{' (provisional)' if row.get('provisional') else ''} |")
    else:
        lines.append("None.")
    lines.append("")
    lines.append("### The ten example rows\n")
    lines.append("| Company | Title | Outcome |")
    lines.append("|---|---|---|")
    for row in result["examples"]:
        lines.append(f"| {row['company']} | {row['title']} | {row['outcome']} |")
    lines.append("")
    lines.append("### Acceptance\n")
    for item in result["acceptance"]:
        lines.append(f"- {item}")
    lines.append("")
    section = "\n".join(lines)
    marker_start, marker_end = "<!-- replay:start -->", "<!-- replay:end -->"
    existing = path.read_text(encoding="utf-8") if path.exists() else "# SCAN_FIX_REPORT.md\n"
    if marker_start in existing and marker_end in existing:
        head_text, rest = existing.split(marker_start, 1)
        _old, tail = rest.split(marker_end, 1)
        existing = head_text + marker_start + "\n" + section + marker_end + tail
    else:
        existing = existing.rstrip() + "\n\n" + marker_start + "\n" + section + marker_end + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(existing, encoding="utf-8")


if __name__ == "__main__":
    raise SystemExit(main())
