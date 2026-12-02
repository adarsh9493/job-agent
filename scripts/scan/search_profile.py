#!/usr/bin/env python
"""Single source of truth for scan focus options, includes and exclusions."""
from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PATH = ROOT / "config" / "search-profile.json"


def load() -> dict:
    try:
        payload = json.loads(PATH.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {"default_focus": "adas", "focuses": [], "include_keywords": [],
                "exclude_keywords": [], "legacy_aliases": {}}
    return payload if isinstance(payload, dict) else {}


DATA = load()
FOCUSES = [row for row in DATA.get("focuses") or [] if isinstance(row, dict)]
KEYS = [str(row.get("key")) for row in FOCUSES if row.get("key")]
DEFAULT = str(DATA.get("default_focus") or (KEYS[0] if KEYS else "adas"))
ALIASES = DATA.get("legacy_aliases") if isinstance(DATA.get("legacy_aliases"), dict) else {}
EXCLUDES = [str(word) for word in DATA.get("exclude_keywords") or [] if str(word).strip()]
INCLUDES = [str(word) for word in DATA.get("include_keywords") or [] if str(word).strip()]


def labels() -> dict:
    return {str(row.get("key")): str(row.get("label") or row.get("key")) for row in FOCUSES}


def focus(key: str) -> dict | None:
    key = ALIASES.get(key, key)
    return next((row for row in FOCUSES if str(row.get("key")) == key), None)


def allowed(include_aliases: bool = True) -> tuple[str, ...]:
    keys = list(KEYS)
    if include_aliases:
        keys.extend(str(key) for key in ALIASES)
    return tuple(keys)


def pattern(key: str) -> re.Pattern | None:
    row = focus(key)
    if row is None:
        return None
    terms = list(row.get("titles") or []) + list(row.get("keywords") or [])
    terms = [re.escape(str(term)) for term in terms if str(term).strip()]
    return re.compile("(" + "|".join(terms) + ")", re.I) if terms else None


def excluded(title: str) -> str:
    text = str(title or "")
    for word in EXCLUDES:
        if word.strip() and re.search(r"(?<![a-z0-9])" + re.escape(word.strip())
                                      + r"(?![a-z0-9])", text, re.I):
            return word.strip()
    return ""


def match_reason(title: str, key: str) -> tuple[int, str]:
    """Cheap title score: focus matches plus include-keyword hits, minus exclusions."""
    text = str(title or "")
    words = excluded(text)
    if words:
        return 0, f"excluded:{words}"
    row = focus(key)
    if row is None:
        return 0, "invalid-focus"
    focus_hits = [term for term in list(row.get("titles") or []) + list(row.get("keywords") or [])
                  if str(term).strip() and re.search(re.escape(str(term)), text, re.I)]
    include_hits = [term for term in INCLUDES
                    if re.search(r"(?<![a-z0-9])" + re.escape(term) + r"(?![a-z0-9])",
                                 text, re.I)]
    score = min(100, 40 + 15 * len(focus_hits) + 5 * len(include_hits))
    reason = ", ".join((focus_hits + include_hits)[:4]) or "title match"
    return score, reason
