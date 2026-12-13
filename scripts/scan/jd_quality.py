#!/usr/bin/env python
"""JD text quality: does this text look like a real job description?

Pure function over the configured markers. Used by the JD provider before any text is
reported as `fetched`, and by the extractor after each extraction method.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CONFIG_PATH = ROOT / "config" / "search-profile.json"
_CACHE: dict = {"key": None, "scan": {}}


def scan_config() -> dict:
    """The `scan` block, re-read when the file changes (tests swap config freely)."""
    try:
        stat = CONFIG_PATH.stat()
        key = (stat.st_mtime_ns, stat.st_size)
    except OSError:
        return {}
    if _CACHE["key"] != key:
        try:
            payload = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        scan = payload.get("scan") if isinstance(payload, dict) else {}
        _CACHE["scan"] = scan if isinstance(scan, dict) else {}
        _CACHE["key"] = key
    return _CACHE["scan"]


def long_sentences(text: str) -> int:
    """Sentences (or bullet lines) with at least 8 words."""
    parts = [part.strip() for part in re.split(r"(?<=[.!?])\s+|\n+", str(text or ""))
             if part.strip()]
    return sum(1 for part in parts if len(part.split()) >= 8)


def jd_quality(text: str) -> tuple[bool, list[str]]:
    """(ok, reasons). SUSPECT when the text is short, chrome-heavy, or has no sections.

    (a) at least two distinct boilerplate markers in the first 300 characters; or
    (b) no section marker anywhere and fewer than six sentences of 8+ words.
    Short text (below scan.min_jd_chars) is always suspect.
    """
    scan = scan_config()
    body = str(text or "").strip()
    reasons: list[str] = []
    min_chars = int(scan.get("min_jd_chars", 400) or 0)
    if len(body) < min_chars:
        reasons.append(f"shorter than min_jd_chars ({len(body)} < {min_chars})")

    head = body[:300].lower()
    markers = [str(marker) for marker in scan.get("jd_boilerplate_markers") or []]
    head_hits: list[str] = []
    for marker in markers:
        if marker and marker.lower() in head and marker not in head_hits:
            head_hits.append(marker)
    if len(head_hits) >= 2:
        reasons.append("boilerplate:" + ",".join(head_hits))

    lowered = body.lower()
    sections = [marker for marker in scan.get("jd_section_markers") or []
                if marker and str(marker).lower() in lowered]
    count = long_sentences(body)
    if not sections and count < 6:
        reasons.append(f"no sections, {count} long sentences")
    return (not reasons, reasons)


def main(argv=None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("file", help="text file with one JD")
    args = parser.parse_args(argv)
    text = Path(args.file).read_text(encoding="utf-8")
    ok, reasons = jd_quality(text)
    print(json.dumps({"ok": ok, "reasons": reasons, "chars": len(text.strip())}))
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
