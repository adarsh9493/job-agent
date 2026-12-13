#!/usr/bin/env python
"""Merge config/companies.seed.automotive.json into data/profile/companies.json.

    python scripts/profile/import_companies.py [--seed PATH] [--path PATH] [--dry-run]

Idempotent: existing entries are never edited or removed, excluded companies are never added,
and the file is backed up before it changes. Run it against a temp copy first; the real data
folder is only changed when you point --path at it.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "runtime"))

from paths import DATA  # noqa: E402

import company_policy  # noqa: E402

SEED_PATH = ROOT / "config" / "companies.seed.automotive.json"
TARGET = DATA / "profile" / "companies.json"
CATEGORIES = {"oem", "av_adas", "tier1", "tier2", "semiconductor", "software_tools",
              "engineering_services", "ev"}
ATS_TYPES = {"workday", "greenhouse", "lever", "ashby", "smartrecruiters"}


def _key(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(name or "").lower())


def load_seed(path: Path = SEED_PATH) -> list[dict]:
    payload = json.loads(path.read_text(encoding="utf-8-sig"))
    rows = payload.get("companies") if isinstance(payload, dict) else None
    return rows if isinstance(rows, list) else []


def validate_seed(rows: list[dict]) -> list[str]:
    errors = []
    for index, row in enumerate(rows):
        label = row.get("name") or f"row {index}"
        for field in ("name", "category", "careers_url", "ats", "us_presence", "source_note"):
            if field not in row:
                errors.append(f"{label}: missing {field}")
        if row.get("category") not in CATEGORIES:
            errors.append(f"{label}: invalid category {row.get('category')!r}")
        ats = row.get("ats") or {}
        if not isinstance(ats, dict) or ats.get("type") not in ATS_TYPES:
            errors.append(f"{label}: invalid ats type")
        elif not (ats.get("slug") or ats.get("tenant")):
            errors.append(f"{label}: ats needs a slug or tenant")
    return errors


def excluded_names() -> set[str]:
    names = {str(name).strip().lower() for name in company_policy.excluded_names()}
    return names


def merge(seed: list[dict], path: Path = TARGET, dry_run: bool = False) -> dict:
    errors = validate_seed(seed)
    if errors:
        return {"ok": False, "errors": errors, "added": [], "skipped_excluded": [],
                "already_present": []}
    data = json.loads(path.read_text(encoding="utf-8-sig")) if path.exists() else {}
    rows = data.setdefault("companies", []) if isinstance(data, dict) else []
    existing = {str(row.get("name") or "").strip().lower() for row in rows}
    excluded = excluded_names()
    next_index = max((int(row.get("index") or 0) for row in rows), default=0) + 1
    added, skipped, present = [], [], []
    for row in seed:
        name = str(row.get("name") or "").strip()
        lowered = name.lower()
        if lowered in existing:
            present.append(name)
            continue
        if lowered in excluded:
            skipped.append({"name": name, "reason": "excluded"})
            continue
        rows.append({
            "index": next_index,
            "name": name,
            "sector": row.get("category", ""),
            "category": row.get("category", ""),
            "careers_url": row.get("careers_url", ""),
            "ats": row.get("ats", {}),
            "key": _key(name),
            "status": "new",
            "source": "seed",
            "us_presence": bool(row.get("us_presence")),
            "source_note": row.get("source_note", ""),
            "last_checked": date.today().isoformat(),
        })
        existing.add(lowered)
        added.append(name)
        next_index += 1
    backup = ""
    if added and not dry_run:
        backup_path = path.with_name(f"{path.name}.bak-{datetime.now().strftime('%Y%m%d%H%M%S')}")
        shutil.copy2(path, backup_path)
        backup = str(backup_path)
        data["updated_at"] = date.today().isoformat()
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        temporary.replace(path)
    return {"ok": True, "added": added, "skipped_excluded": skipped,
            "already_present": present, "backup": backup, "dry_run": dry_run}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--seed", type=Path, default=SEED_PATH)
    parser.add_argument("--path", type=Path, default=TARGET)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    result = merge(load_seed(args.seed), args.path, args.dry_run)
    print(json.dumps(result, indent=1))
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
