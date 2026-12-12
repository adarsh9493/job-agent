#!/usr/bin/env python
"""JD-only gates that run after the cheap title/freshness/company gates.

Sponsorship is a pass when the posting is silent. Salary blocks only when a
stated maximum is below the profile floor. Unknown legal facts are returned as
legal blockers so the application pauses without guessing.
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RUNTIME = ROOT / "scripts" / "runtime"
if str(RUNTIME) not in sys.path:
    sys.path.append(str(RUNTIME))
from _common import PROFILE_PATH  # noqa: E402

NO_SPONSOR = re.compile(
    r"(no sponsorship|not.*sponsor|unable to sponsor|cannot sponsor|will not sponsor|"
    r"does not sponsor|sponsorship (?:is )?not (?:available|provided|offered)|"
    r"without sponsorship|no visa sponsorship)", re.I)
SPONSOR_YES = re.compile(r"(sponsorship (?:is )?(?:available|provided|offered)|will sponsor|visa sponsorship)", re.I)
CITIZEN_ONLY = re.compile(
    r"(u\.?s\.? citizens? only|us citizenship|citizenship (?:is )?required|"
    r"must be (?:a )?u\.?s\.? citizen|requires? u\.?s\.? citizenship|"
    r"\bu\.?s\.? person\b|us person only)", re.I)
PERMANENT_RESIDENT = re.compile(
    r"(green card|permanent resident|lawful permanent resident|"
    r"must be a (?:u\.?s\.? )?(?:citizen|green card holder))", re.I)
ITAR = re.compile(
    r"(\bitar\b|export[- ]control(?:led)?|deemed export|"
    r"export restrictions?|u\.?s\.? export)", re.I)
CLEARANCE = re.compile(
    r"(active secret clearance|secret clearance required|top secret clearance|"
    r"security clearance|must (?:possess|hold|obtain) .*clearance|"
    r"clearance (?:is )?required|clearance eligible)", re.I)
SALARY_RANGE = re.compile(
    r"\$\s*(\d[\d,]{2,})\s*(?:-|to|–)\s*\$?\s*(\d[\d,]{2,})", re.I)
SALARY_MAX = re.compile(
    r"(?:up to|maximum(?: salary)?|max(?:imum)? base(?: salary)?|salary range[^\n]{0,40}up to)\s*\$?\s*(\d[\d,]{4,})", re.I)
CONTRACT = re.compile(r"(w2 only|c2c|contract-to-hire|1099 only|staffing agency only)", re.I)
TEST_DUTY = re.compile(
    r"(test(?:ing)?|validat\w*|verif\w*|hil|sil|mil|diagnos\w* (?:test|validation)|"
    r"integration (?:test|validation)|test automation)", re.I)


def salary_floor() -> int:
    """Read only the salary floor from the profile through the runtime path."""
    try:
        result = subprocess.run(
            [sys.executable, "-c",
             f"import json,pathlib;p=pathlib.Path({str(PROFILE_PATH)!r});"
             "d=json.loads(p.read_text(encoding='utf-8-sig'));"
             "print(d.get('logistics',{}).get('salary_floor',0))"],
            cwd=ROOT, capture_output=True, text=True, check=False,
        )
        return int(str(result.stdout.strip() or "0").splitlines()[-1])
    except (TypeError, ValueError, IndexError):
        return 0


def _money(value: str) -> int:
    try:
        return int(value.replace(",", ""))
    except (AttributeError, ValueError):
        return 0


def restriction(text: str) -> str:
    """Return the eligibility restriction that makes a posting unapplyable.

    A restriction is only reported when the posting states it explicitly. Silence is
    never treated as a restriction.
    """
    body = str(text or "")
    if NO_SPONSOR.search(body):
        return "posting says no visa sponsorship"
    if CITIZEN_ONLY.search(body) or PERMANENT_RESIDENT.search(body):
        return "posting requires US citizenship or permanent residency"
    if CLEARANCE.search(body):
        return "posting requires a security clearance"
    if ITAR.search(body):
        return "posting is ITAR/export-control restricted"
    return ""


def visa_sponsorship(text: str) -> str:
    """Normalize the posting's sponsorship answer for Job.md and the tracker.

    Explicit exclusions are skipped; explicit offers are recorded; silence is "Not sure".
    """
    body = str(text or "")
    if restriction(body):
        return "No sponsorship"
    if SPONSOR_YES.search(body):
        return "Available"
    return "Not sure"


def posting_screen(text: str) -> dict:
    """Cheap title/location screen used by the scanner before a full JD fetch."""
    reason = restriction(text)
    return {"pass": not reason, "reason": reason,
            "visa_sponsorship": "No sponsorship" if reason else visa_sponsorship(text)}


def scope_decision(title_bucket: str, text: str) -> dict:
    """Ambiguous titles are accepted only when JD duties are test/validation work."""
    if str(title_bucket or "in") != "ambiguous":
        return {"pass": True, "reason": "title is unambiguous"}
    body = str(text or "")
    match = re.search(r"(responsibilit|what you(?:'|’)?ll do|day to day)", body, re.I)
    duties = body[match.start():match.start() + 2200] if match else body[:2200]
    if not TEST_DUTY.search(duties):
        return {"pass": False, "reason": "JD responsibilities are not primarily test/validation"}
    return {"pass": True, "reason": "JD responsibilities confirm test/validation scope"}


def evaluate(text: str, floor: int | None = None, title_bucket: str = "in") -> dict:
    """Return pass/block/legal-block with evidence for one full JD."""
    body = str(text or "")
    findings: list[dict] = []

    scope = scope_decision(title_bucket, body)
    if not scope["pass"]:
        findings.append({"gate": "jd-scope", "outcome": "block", "reason": scope["reason"]})
    else:
        findings.append({"gate": "jd-scope", "outcome": "pass", "reason": scope["reason"]})

    if NO_SPONSOR.search(body) or CITIZEN_ONLY.search(body) or PERMANENT_RESIDENT.search(body):
        findings.append({"gate": "sponsorship", "outcome": "block",
                         "reason": restriction(body) or "posting excludes sponsorship or non-citizens"})
    else:
        findings.append({"gate": "sponsorship", "outcome": "pass",
                         "reason": "silent or sponsorship-friendly" if not SPONSOR_YES.search(body)
                         else "posting allows sponsorship"})

    if CLEARANCE.search(body):
        findings.append({"gate": "clearance", "outcome": "block",
                         "reason": "clearance requirement makes the posting ineligible"})
    elif ITAR.search(body):
        findings.append({"gate": "clearance", "outcome": "block",
                         "reason": "ITAR/export-control restriction makes the posting ineligible"})
    else:
        findings.append({"gate": "clearance", "outcome": "pass", "reason": "no clearance requirement stated"})

    floor_value = salary_floor() if floor is None else int(floor)
    stated_max = 0
    for match in SALARY_RANGE.finditer(body):
        stated_max = max(stated_max, _money(match.group(2)))
    for match in SALARY_MAX.finditer(body):
        stated_max = max(stated_max, _money(match.group(1)))
    if floor_value and stated_max and stated_max < floor_value:
        findings.append({"gate": "salary", "outcome": "block",
                         "reason": f"stated maximum ${stated_max:,} is below floor ${floor_value:,}"})
    else:
        findings.append({"gate": "salary", "outcome": "pass",
                         "reason": (f"stated maximum ${stated_max:,} meets floor"
                                    if stated_max else "no salary maximum stated")})

    if CONTRACT.search(body):
        findings.append({"gate": "ats-contract", "outcome": "block",
                         "reason": "contract/C2C-only posting"})
    else:
        findings.append({"gate": "ats-contract", "outcome": "pass", "reason": "direct employment not excluded"})

    legal = any(row["outcome"] == "legal-block" for row in findings)
    blocked = any(row["outcome"] == "block" for row in findings)
    reason = next((row["reason"] for row in findings
                   if row["outcome"] in ("block", "legal-block")), "")
    return {
        "pass": not legal and not blocked,
        "legal_block": legal,
        "reason": reason,
        "findings": findings,
        "salary_floor": floor_value,
        "stated_max": stated_max,
        "visa_sponsorship": visa_sponsorship(body),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--text", help="full JD text; omit to read stdin")
    args = parser.parse_args(argv)
    text = args.text if args.text is not None else sys.stdin.read()
    print(json.dumps(evaluate(text), ensure_ascii=False, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
