#!/usr/bin/env python
"""Read the tracked company verdict config without exposing personal data.

The approved company list stays in gitignored `data/profile/companies.md`; this
module only reads the small, versioned verdict file that records one verdict and
one evidence note per company. Mixed businesses are marked for a role-level
business-line check instead of being approved wholesale.
"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = ROOT / "config" / "company-verdicts.json"

DEFAULT = {
    "version": 1,
    "updated_at": "",
    "excluded_companies": [],
    "business_lines": {},
    "verdicts": {},
    "importance": {},
    "proposed_companies": [],
}


def load(path: Path | str | None = None) -> dict:
    path = Path(path) if path is not None else CONFIG_PATH
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return dict(DEFAULT)
    if not isinstance(payload, dict):
        return dict(DEFAULT)
    return {**DEFAULT, **payload}


def excluded_names(config: dict | None = None) -> set[str]:
    config = config or load()
    return {str(name).strip() for name in config.get("excluded_companies", []) if str(name).strip()}


def verdict_for(name: str, config: dict | None = None) -> dict:
    config = config or load()
    key = str(name or "").strip().lower()
    verdicts = config.get("verdicts") or {}
    for canonical, value in verdicts.items():
        if canonical.lower() == key:
            return value if isinstance(value, dict) else {"verdict": str(value)}
    return {"verdict": "unverified", "evidence": "No recorded company verdict yet."}


def business_line(name: str, config: dict | None = None) -> str:
    config = config or load()
    key = str(name or "").strip().lower()
    for canonical, value in (config.get("business_lines") or {}).items():
        if canonical.lower() == key:
            return str(value)
    return "unverified"


def requires_role_check(name: str, config: dict | None = None) -> bool:
    verdict = verdict_for(name, config)
    text = " ".join(str(verdict.get(k, "")) for k in ("verdict", "business_line", "evidence"))
    return business_line(name, config) == "mixed" or "mixed" in text.lower()


def importance(name: str, config: dict | None = None) -> int:
    config = config or load()
    scores = config.get("importance") or {}
    for canonical, value in scores.items():
        if canonical.lower() == str(name or "").strip().lower():
            try:
                return int(value)
            except (TypeError, ValueError):
                return 0
    return 0


def proposals(config: dict | None = None) -> list[dict]:
    config = config or load()
    rows = config.get("proposed_companies") or []
    return [row for row in rows if isinstance(row, dict)]
