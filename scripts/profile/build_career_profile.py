#!/usr/bin/env python
"""Build data/profile/career-profile.json from the master resume.

    python scripts/profile/build_career_profile.py

Reads the master resume (docx or pdf) in data/master/, extracts skills, tools, protocols,
languages, domains and titles, derives the years/seniority band, adds the user's career
direction, and merges data/profile/career-profile.overrides.json on top.

The extraction is mechanical: sections by heading, skills split on separators, and
acronym/tool tokens from experience bullets. The agent may only group terms into themes and
propose weights (THEMES below); every extracted term must appear verbatim in the resume text
or it is dropped and logged.
"""
from __future__ import annotations

import argparse
import html
import json
import re
import sys
import zipfile
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "runtime"))

from paths import DATA  # noqa: E402

MASTER_DIR = DATA / "master"
PROFILE_PATH = DATA / "profile" / "career-profile.json"
OVERRIDES_PATH = DATA / "profile" / "career-profile.overrides.json"
REVIEW_PATH = ROOT / "docs" / "audits" / "CAREER_PROFILE_REVIEW.md"
SCHEMA_VERSION = 1

SECTION_NAMES = {
    "PROFESSIONAL SUMMARY": "summary",
    "SUMMARY": "summary",
    "CORE COMPETENCIES": "competencies",
    "TECHNICAL SKILLS": "skills",
    "SKILLS": "skills",
    "PROFESSIONAL EXPERIENCE": "experience",
    "EXPERIENCE": "experience",
    "WORK EXPERIENCE": "experience",
    "EDUCATION": "education",
    "CERTIFICATIONS": "certifications",
}

KIND = {
    "protocol": {"CAN", "CAN-FD", "LIN", "SOME/IP", "DDS", "UDS", "DoIP", "AUTOSAR",
                 "automotive ethernet", "Bluetooth", "ara :: com", "CAN FD"},
    "language": {"Python", "MATLAB", "CNC", "LabVIEW", "SQL"},
    "tool": {"CANoe", "CANalyzer", "Vehicle Spy", "VN-1630", "ValueCAN", "Rad-Galaxy",
             "Radmoon", "TestRail", "JAMA", "IBM DOORS", "DOORS", "JIRA", "Confluence",
             "Jenkins", "JFrog", "Nexus", "Git", "GitBash", "PyCharm", "Figma", "Appium",
             "Gherkin", "Simulink", "Mx-Suite", "MxVDev", "WatchDog", "Harmony", "OpenCode",
             "GitHub Copilot", "VS Code", "Slash", "Arduino IDE", "Arduino", "LabVIEW"},
    "domain": {"ADAS", "HIL", "SIL", "V&V", "ISO 26262", "SDV", "QNX", "Android AOSP",
               "AOSP", "Infotainment", "IVI", "Localization", "SLAM", "Automotive",
               "Diagnostics", "Functional Safety"},
}

STOPWORDS = {
    "MI", "VS", "GM", "LG", "IBM", "AI", "OR", "AND", "The", "This", "That", "And", "For",
    "With", "From", "Performed", "Developed", "Led",
    "Validated", "Executed", "Configured", "Utilized", "Managed", "Built", "Collaborated",
    "Partnered", "Standardized", "Authored", "Designed", "Designed", "Includes", "Using",
    "Across", "During", "Supporting", "Including", "Maintained", "Improved", "Automotive",
    "Software", "Validation", "Engineer", "Engineering", "Team", "Teams", "System",
    "Systems", "Vehicle", "Test", "Testing", "Component", "Level", "Project", "Program",
    "OEM", "Supplier", "Quality", "Data", "Analysis", "Reports", "Report",
}

USER_TARGET_TERMS = [
    "ADAS", "advanced driver assistance", "autonomous vehicle", "autonomous driving", "AV",
    "perception", "SLAM", "localization", "ROS", "HIL", "SIL", "validation", "verification",
    "V&V", "integration", "test automation",
]

# Agent-proposed grouping/weights only. "suggested" terms are not used for scoring until the
# user promotes them to "user" in data/profile/career-profile.json or its overrides file.
SUGGESTED_TARGET_TERMS = [
    "sensor fusion", "radar", "lidar", "scenario-based testing", "ISO 26262", "SOTIF",
    "functional safety",
]

THEMES = [
    {
        "name": "ADAS/AV validation",
        "core": ["ADAS", "advanced driver assistance", "autonomous vehicle",
                 "autonomous driving", "AV", "perception", "sensor fusion", "SLAM",
                 "localization"],
        "supporting": ["radar", "lidar", "scenario-based testing", "functional safety",
                       "SOTIF", "ISO 26262", "robotaxi", "self-driving"],
    },
    {
        "name": "HIL/SIL",
        "core": ["HIL", "SIL", "hardware-in-the-loop", "software-in-the-loop"],
        "supporting": ["MIL", "model-in-the-loop", "bench", "test bench", "Mx-Suite",
                       "dSPACE", "LabVIEW", "CANoe"],
    },
    {
        "name": "test automation",
        "core": ["test automation", "automation", "Python", "CANoe", "CAPL"],
        "supporting": ["LabVIEW", "ROS", "ROS2", "pytest", "Jenkins", "CI", "Gherkin",
                       "Appium", "Slash"],
    },
    {
        "name": "validation-led integration",
        "core": ["validation", "verification", "V&V", "integration", "requirements traceability",
                 "verification and validation"],
        "supporting": ["ISO 26262", "systems integration", "vehicle integration",
                       "requirements", "traceability", "RCA", "root cause"],
    },
]

NEGATIVE_VOCAB = ["powertrain", "battery", "EV charging", "charging", "manufacturing",
                  "assembly line", "mechanical", "engine", "transmission", "chassis"]

ALIASES = {
    "CAN FD": "CAN-FD",
    "CANFD": "CAN-FD",
    "can fd": "CAN-FD",
    "V and V": "V&V",
    "verification & validation": "V&V",
    "verification and validation": "V&V",
    "advanced driver assistance systems": "ADAS",
    "advanced driver assistance": "ADAS",
    "autonomous vehicles": "autonomous vehicle",
    "self driving": "self-driving",
    "hardware in the loop": "hardware-in-the-loop",
    "software in the loop": "software-in-the-loop",
    "model in the loop": "model-in-the-loop",
}

WANT = {
    "current": (
        "Software validation engineer in automotive: about 90% infotainment (IVI) validation and "
        "about 10% ADAS. Full STLC: requirements, traceability, test case creation, scripts, "
        "reporting. HIL, CAN/CAN-FD, Python scripting. Currently learning ROS, ADAS, SLAM, "
        "localization."
    ),
    "next_4_years": (
        "Stay on the validation side, move toward ADAS and autonomous vehicle (AV) validation "
        "and validation-led integration, land a good job there, grow to senior, then move to "
        "higher-level roles at traditional OEMs."
    ),
    "excluded_roles": ["architect", "pure integration with no test/validation", "powertrain",
                       "battery", "EV charging", "manufacturing testing", "intern",
                       "technician", "sales", "manager", "director", "non-US"],
    "seniority_rule": ("years derived from the resume; band engineer through senior engineer; "
                       "exclude principal, staff, lead, manager, director; keep senior"),
    "source": "user",
}

TOKEN = re.compile(r"\b(?:[A-Z]{2,}(?:[-/][A-Za-z0-9]+)*|[A-Za-z]+[-/][A-Za-z0-9]+|"
                   r"[A-Za-z]*\d[A-Za-z0-9.\-]*)\b")
DATE_RANGE = re.compile(r"([A-Z][a-z]{2})\s+(\d{4})\s*[–-]\s*([A-Z][a-z]{2})\s+(\d{4})", re.I)
DATE_OPEN = re.compile(r"([A-Z][a-z]{2})\s+(\d{4})\s*[–-]\s*Present", re.I)
TITLE_WORD = re.compile(r"\b(engineer|developer|analyst|specialist|consultant|manager|lead|intern)\b",
                        re.I)
BULLET_VERB = re.compile(r"^(Led|Developed|Performed|Validated|Executed|Configured|Utilized|Managed|"
                         r"Built|Collaborated|Partnered|Standardized|Authored|Designed|Maintained|"
                         r"Improved|Created|Supported|Analyzed|Monitored|Coordinated|Owned|Drove)\b")
MONTHS = {name.lower(): index for index, name in enumerate(
    ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"], 1)}


def read_text(path: Path) -> str:
    """Plain text from a docx (stdlib zip+xml) or a pdf (pypdf, already a dependency)."""
    if path.suffix.lower() == ".docx":
        with zipfile.ZipFile(path) as archive:
            xml = archive.read("word/document.xml").decode("utf-8", "replace")
        xml = re.sub(r"</w:p>", "\n", xml)
        xml = re.sub(r"<w:tab[^>]*/>", "\t", xml)
        return html.unescape(re.sub(r"<[^>]+>", "", xml))
    if path.suffix.lower() == ".pdf":
        from pypdf import PdfReader  # noqa: PLC0415 - only needed for pdf input

        return "\n".join((page.extract_text() or "") for page in PdfReader(str(path)).pages)
    raise ValueError(f"unsupported resume format: {path.name}")


def master_resume() -> Path:
    candidates = sorted(MASTER_DIR.glob("*")) if MASTER_DIR.is_dir() else []
    for suffix in (".docx", ".pdf"):
        found = [path for path in candidates if path.suffix.lower() == suffix]
        if found:
            return found[0]
    raise FileNotFoundError(f"no resume in {MASTER_DIR}")


def split_sections(lines: list[str]) -> dict[str, list[str]]:
    sections: dict[str, list[str]] = {"header": []}
    current = "header"
    for line in lines:
        key = line.strip().rstrip(":").upper()
        if key in SECTION_NAMES:
            current = SECTION_NAMES[key]
            sections.setdefault(current, [])
            continue
        sections.setdefault(current, []).append(line)
    return sections


def snippet(text: str, limit: int = 25) -> str:
    words = text.split()
    return " ".join(words[:limit])


def split_items(block: str) -> list[str]:
    parts = re.split(r"[,;|•▸\u2022]|\s+-\s+", block)
    return [part.strip(" .\t") for part in parts if part.strip(" .\t")]


def looks_like_tool(token: str) -> bool:
    """Acronyms, digit-bearing tool names and Mixed-Case-Hyphen names only."""
    if re.fullmatch(r"\d+", token) or re.match(r"\d", token):
        return False
    if re.fullmatch(r"[A-Z]{2,6}", token):
        return True
    if re.search(r"\d", token) and re.search(r"[A-Za-z]", token):
        return True
    if re.search(r"[A-Za-z]+-[A-Z][A-Za-z0-9]*", token):
        return True
    return False


def classify(term: str) -> str:
    lowered = term.lower()
    for kind, names in KIND.items():
        if any(lowered == name.lower() for name in names):
            return kind
    if re.fullmatch(r"[A-Z]{2,}(?:[-/][A-Z0-9]+)*", term):
        return "protocol" if lowered in {name.lower() for name in KIND["protocol"]} else "domain"
    if len(term.split()) == 1 and (re.search(r"\d", term) or "-" in term):
        return "tool"
    if term in {"Python", "MATLAB", "CNC", "LabVIEW"}:
        return "language"
    return "skill"


def extract_terms(sections: dict[str, list[str]]) -> list[dict]:
    """Skills items plus acronym/tool tokens from experience; each keeps its section/snippet."""
    items: list[dict] = []
    seen: set[str] = set()

    def add(term: str, section: str, text: str, years: str | None = None) -> None:
        term = re.sub(r"\s+", " ", term).strip(" .\t•▸\u2022-–")
        if not term or len(term) < 2 or term.lower() in seen:
            return
        seen.add(term.lower())
        entry = {"term": term, "kind": classify(term), "section": section,
                 "source_snippet": snippet(text)}
        if years:
            entry["years_hint"] = years
        items.append(entry)

    for section in ("competencies", "skills"):
        block = sections.get(section, [])
        for index, line in enumerate(block):
            has_separator = bool(re.search(r"[,;|•▸\u2022]", line))
            next_has_separator = (index + 1 < len(block)
                                  and bool(re.search(r"[,;|•▸\u2022]", block[index + 1])))
            if not has_separator and next_has_separator:
                continue  # category label such as "Automotive Tools", not a skill
            for item in split_items(line):
                if 1 < len(item) <= 60:
                    add(item, section, line)

    for line in sections.get("experience", []):
        if not line or line.lstrip().startswith(("•", "▸", "-", "\u2022")):
            bullet = line.lstrip("•▸- \u2022")
        else:
            bullet = line
        for token in TOKEN.findall(bullet):
            if len(token) < 2 or token in STOPWORDS or re.fullmatch(r"(19|20)\d{2}", token):
                continue
            if not looks_like_tool(token):
                continue
            add(token, "experience", bullet)

    return items


def keep_present(items: list[dict], text: str) -> tuple[list[dict], list[str]]:
    """Drop any term that is not a case-insensitive substring of the resume text."""
    lowered = text.lower()
    kept, dropped = [], []
    for item in items:
        if item["term"].lower() in lowered:
            kept.append(item)
        else:
            dropped.append(item["term"])
    return kept, dropped


def years_from_experience(sections: dict[str, list[str]]) -> float:
    """Union of the date ranges on the experience company lines, ending today."""
    today = date.today()
    spans: list[tuple[date, date]] = []
    for line in sections.get("experience", []):
        match = DATE_RANGE.search(line)
        open_end = DATE_OPEN.search(line)
        if not match and not open_end:
            continue
        if match:
            start_month, start_year, end_raw, end_year = match.groups()
            end = date(int(end_year), MONTHS.get(end_raw.lower(), 12), 1)
        else:
            start_month, start_year = open_end.group(1), open_end.group(2)
            end = today
        start = date(int(start_year), MONTHS.get(start_month.lower(), 1), 1)
        if end > today:
            end = today
        if end > start:
            spans.append((start, end))
    if not spans:
        return 0.0
    spans.sort()
    merged = [list(spans[0])]
    for start, end in spans[1:]:
        if start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    months = sum((end.year - start.year) * 12 + (end.month - start.month)
                 for start, end in merged)
    return round(months / 12, 1)


def seniority_band(total_years: float) -> str:
    return "senior engineer" if total_years >= 5 else "engineer"


def titles_held(sections: dict[str, list[str]]) -> list[str]:
    titles = []
    for index, line in enumerate(sections.get("experience", [])):
        if DATE_RANGE.search(line) or not line.strip():
            continue
        previous = sections["experience"][index - 1] if index else ""
        dated = bool(DATE_RANGE.search(previous) or DATE_OPEN.search(previous))
        if (dated and len(line) < 80 and TITLE_WORD.search(line)
                and not BULLET_VERB.match(line.strip())
                and not line.lstrip().startswith(("•", "▸", "-"))):
            titles.append(line.strip())
    return titles


def theme_terms_present(themes: list[dict], text: str) -> list[dict]:
    lowered = text.lower()
    return [{**theme,
             "core_present": [term for term in theme["core"] if term.lower() in lowered],
             "supporting_present": [term for term in theme["supporting"] if term.lower() in lowered]}
            for theme in themes]


def deep_merge(base: dict, overrides: dict) -> dict:
    merged = dict(base)
    for key, value in overrides.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def build() -> dict:
    resume = master_resume()
    text = read_text(resume)
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    sections = split_sections(lines)

    items, dropped = keep_present(extract_terms(sections), text)
    total = years_from_experience(sections)
    band = seniority_band(total)

    target_terms = ([{"term": term, "source": "user"} for term in USER_TARGET_TERMS]
                    + [{"term": term, "source": "suggested"} for term in SUGGESTED_TARGET_TERMS])
    try:
        source_resume = str(resume.relative_to(ROOT)).replace("\\", "/")
    except ValueError:  # a resume outside the repo (tests)
        source_resume = str(resume)
    profile = {
        "schema_version": SCHEMA_VERSION,
        "generated_at": date.today().isoformat(),
        "source_resume": source_resume,
        "titles_held": titles_held(sections),
        "total_years": total,
        "seniority_band": band,
        "have": sorted(items, key=lambda row: (row["section"], row["term"].lower())),
        "want": {**WANT, "target_terms": target_terms},
        "vocabulary": {
            "themes": [{"name": theme["name"],
                        "core": [{"term": term, "weight": 3} for term in theme["core"]],
                        "supporting": [{"term": term, "weight": 1}
                                       for term in theme["supporting"]]}
                       for theme in THEMES],
            "negative": list(NEGATIVE_VOCAB),
        },
        "aliases": dict(ALIASES),
    }

    overrides = {}
    if OVERRIDES_PATH.exists():
        try:
            overrides = json.loads(OVERRIDES_PATH.read_text(encoding="utf-8-sig"))
        except ValueError:
            overrides = {}
    merged = deep_merge(profile, overrides if isinstance(overrides, dict) else {})
    # Even an override may not put a skill in "have" that the resume does not contain.
    have, extra_dropped = keep_present(list(merged.get("have") or []), text)
    merged["have"] = have
    return {"profile": merged, "dropped": dropped + extra_dropped, "resume_text": text,
            "sections": sections, "themes_present": theme_terms_present(THEMES, text)}


def write_review(result: dict) -> None:
    profile = result["profile"]
    rows = "\n".join(
        f"| {item['term']} | {item['kind']} | {item['section']} | {item['source_snippet']} |"
        for item in profile["have"])
    user_terms = [row["term"] for row in profile["want"]["target_terms"] if row["source"] == "user"]
    suggested = [row["term"] for row in profile["want"]["target_terms"] if row["source"] == "suggested"]
    theme_rows = "\n".join(
        f"| {theme['name']} | {', '.join(theme['core_present']) or '-'} | "
        f"{', '.join(theme['supporting_present']) or '-'} |"
        for theme in result["themes_present"])
    dropped = "\n".join(f"- {term}" for term in result["dropped"]) or "- none"
    REVIEW_PATH.parent.mkdir(parents=True, exist_ok=True)
    REVIEW_PATH.write_text(f"""# CAREER_PROFILE_REVIEW.md

Generated by `python scripts/profile/build_career_profile.py` on {profile['generated_at']}.
Source resume: `{profile['source_resume']}`. Profile: `data/profile/career-profile.json`
(overrides in `data/profile/career-profile.overrides.json` win on every rebuild).

## Derived seniority

| Field | Value |
|---|---|
| Total years (union of experience date ranges) | {profile['total_years']} |
| Seniority band | {profile['seniority_band']} |
| Titles held | {'; '.join(profile['titles_held']) or '-'} |

## Have (from the resume, verbatim snippets)

| Term | Kind | Section | Source snippet |
|---|---|---|---|
{rows}

## Want

- **Current:** {profile['want']['current']}
- **Next 4 years:** {profile['want']['next_4_years']}
- **Excluded roles:** {', '.join(profile['want']['excluded_roles'])}
- **Seniority rule:** {profile['want']['seniority_rule']}

### Target terms

| Source | Terms |
|---|---|
| user (used for scoring) | {', '.join(user_terms)} |
| suggested (NOT used until promoted to user) | {', '.join(suggested)} |

### Vocabulary themes and resume support

| Theme | Core terms found in the resume | Supporting terms found in the resume |
|---|---|---|
{theme_rows}

Negative vocabulary: {', '.join(profile['vocabulary']['negative'])}.

## Dropped terms

Terms proposed but not found verbatim in the resume text (never enter "have"):

{dropped}
""", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--profile", type=Path, default=PROFILE_PATH)
    parser.add_argument("--review", action="store_true", help="also rewrite the review doc")
    args = parser.parse_args(argv)
    result = build()
    args.profile.parent.mkdir(parents=True, exist_ok=True)
    args.profile.write_text(json.dumps(result["profile"], indent=2, ensure_ascii=False) + "\n",
                            encoding="utf-8")
    if not OVERRIDES_PATH.exists():
        OVERRIDES_PATH.write_text("{}\n", encoding="utf-8")
    if args.review:
        write_review(result)
    for term in result["dropped"]:
        print(f"dropped (not in resume): {term}")
    print(f"wrote {args.profile} ({len(result['profile']['have'])} have terms, "
          f"{result['profile']['total_years']} years, {result['profile']['seniority_band']})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
