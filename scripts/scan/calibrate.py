#!/usr/bin/env python
"""Print calibration counts from the skip and tailoring decisions (Part 1.6).

    python scripts/scan/calibrate.py

Read-only: it reads state.json, prints two tables and writes docs/audits/CALIBRATION.md.
It changes no config and makes no suggestions.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "runtime"))

import checkpoint  # noqa: E402

TIERS = ("Strong", "Stretch", "Adjacent", "unknown")
BUCKETS = ("30-39", "40-49", "50-59", "60-69", "70-79", "80-100")


def bucket(score) -> str:
    try:
        value = int(score)
    except (TypeError, ValueError):
        return "unknown"
    if value < 30:
        return "below 30"
    for low, label in ((80, "80-100"), (70, "70-79"), (60, "60-69"), (50, "50-59"),
                       (40, "40-49"), (30, "30-39")):
        if value >= low:
            return label
    return "below 30"


def collect(state: dict) -> dict:
    skipped = state.get("skipped_candidates") or {}
    decisions = state.get("decisions") or {}
    last = state.get("last_search") or {}
    candidates = {str(row.get("key") or ""): row for row in last.get("candidates") or []}
    rows = {}
    for source, table in (("skipped", skipped), ("tailored", decisions)):
        for key, record in table.items():
            record = record if isinstance(record, dict) else {}
            candidate = candidates.get(str(key)) or {}
            tier = str(record.get("tier") or candidate.get("tier") or "unknown")
            score = record.get("score", candidate.get("score"))
            slot = rows.setdefault(tier, {"skipped": 0, "tailored": 0, "undecided": 0})
            slot[source] += 1
            rows.setdefault("__scores__", {}).setdefault(bucket(score), {
                "skipped": 0, "tailored": 0})[source] += 1
    for key in candidates:
        if key in skipped or key in decisions:
            continue
        tier = str(candidates[key].get("tier") or "unknown")
        rows.setdefault(tier, {"skipped": 0, "tailored": 0, "undecided": 0})["undecided"] += 1
    return rows


def report(state: dict) -> str:
    rows = collect(state)
    lines = ["# CALIBRATION.md", "",
             "Read-only counts from `state.skipped_candidates` and `state.decisions`. "
             "No config is changed and no suggestion is made.", "",
             "## Decisions by tier", "",
             "| Tier | Skipped | Tailored | Undecided |",
             "|---|---|---|---|"]
    for tier in TIERS + (("below 30",) if "below 30" in rows else ()):
        slot = rows.get(tier) or {}
        if not slot:
            continue
        lines.append(f"| {tier} | {slot.get('skipped', 0)} | {slot.get('tailored', 0)} | "
                     f"{slot.get('undecided', 0)} |")
    lines += ["", "## Decisions by score bucket", "",
              "| Score | Skipped | Tailored |", "|---|---|---|"]
    scores = rows.get("__scores__") or {}
    for label in BUCKETS + ("below 30",):
        slot = scores.get(label) or {}
        if not slot:
            continue
        lines.append(f"| {label} | {slot.get('skipped', 0)} | {slot.get('tailored', 0)} |")
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--state", type=Path, default=checkpoint.DEFAULT_STATE)
    parser.add_argument("--out", type=Path,
                        default=ROOT / "docs" / "audits" / "CALIBRATION.md")
    args = parser.parse_args(argv)
    try:
        state = checkpoint.read_state(args.state)
    except (OSError, ValueError):
        state = {}
    markdown = report(state if isinstance(state, dict) else {})
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(markdown, encoding="utf-8")
    print(markdown)
    print(f"wrote {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
