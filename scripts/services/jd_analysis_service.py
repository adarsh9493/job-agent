"""Deterministic full job-description analysis for the matching engine.

The analyser extracts role metadata, mandatory versus preferred qualifications, responsibilities,
and explicit constraints. It never invents requirements: empty or missing sections stay empty and
the result records analysis completeness so a missing JD is not mistaken for a weak match.
"""
from __future__ import annotations

import copy
import hashlib
import re
from datetime import date

SCHEMA_VERSION = 1

# Reuse the existing technical vocabulary where useful, minus generic words that are not evidence
# of a tool/technology. Domain and responsibility terms are handled separately.
_LEGACY_VOCAB = (
    "simulink", "matlab", "stateflow", "targetlink", "dspace", "control desk", "automation desk",
    "hil", "sil", "mil", "hardware-in-the-loop", "software-in-the-loop", "model-in-the-loop",
    "ecu", "embedded", "firmware", "microcontroller", "can", "can fd", "canfd", "lin", "flexray",
    "ethernet", "j1939", "uds", "doip", "diagnostics", "canalyzer", "canoe", "vehicle spy",
    "canape", "inca", "etas", "vector", "vn-1630", "valuecan", "labview", "python", "c++", "c#",
    "scripting", "sql", "linux", "git", "jenkins", "ci/cd", "docker", "jira", "confluence",
    "agile", "scrum", "sprint", "sae", "iso 26262", "asil", "aspice", "autosar", "mcal",
    "bootloader", "bsw", "calibration", "validation", "verification", "test plan", "test case",
    "regression", "requirements", "traceability", "doors", "polarion", "jama", "fmea", "dfmea",
    "pfmea", "8d", "spc", "root cause", "quality", "capa", "apqp", "ppap", "msa", "harness",
    "wiring", "connector", "pcb", "pcba", "schematic", "cad", "catia", "solidworks", "creo", "nx",
    "thermal", "nvh", "emc", "electrical", "electronic", "battery", "bms", "inverter", "motor",
    "powertrain", "hybrid", "ev", "electric vehicle", "charging", "high voltage", "adas",
    "autonomous", "autonomy", "sensor", "lidar", "radar", "camera", "perception", "fusion",
    "localization", "vehicle dynamics", "chassis", "brake", "steering", "suspension", "interior",
    "seating", "airbag", "restraint", "fmvss", "crash", "occupant", "safety", "data analysis",
    "pandas", "numpy", "hardware validation", "system integration", "integration", "subsystem",
)
GENERIC_TERMS = {
    "validation", "verification", "test plan", "test case", "regression", "requirements",
    "quality", "review", "documentation", "integration", "subsystem", "system integration",
    "can",
}
_EXTRA_TECH_TERMS = (
    "can bus", "can fd", "functional safety", "test automation", "kubernetes", "terraform",
    "ansible", "docker", "aws", "azure", "gcp", "java", "javascript", "typescript", "react",
    "node.js", "go", "rust", "pytest", "robot framework", "gitlab", "github", "bitbucket",
    "ros", "ros2", "opencv", "tensorflow", "pytorch", "computer vision", "machine learning",
    "control theory", "system safety", "hazard analysis", "fault injection", "ethernet",
    "someip", "adaptive autosar", "cybersecurity", "secure boot", "hypervisor", "qnx",
    "embedded linux", "rtos", "freertos", "python", "c++", "c#",
)
TECH_TERMS = tuple(dict.fromkeys(
    [term for term in _LEGACY_VOCAB if term not in GENERIC_TERMS] + list(_EXTRA_TECH_TERMS)
))
TOOL_TERMS = frozenset({
    "simulink", "matlab", "stateflow", "targetlink", "dspace", "control desk", "automation desk",
    "canoe", "canalyzer", "vehicle spy", "canape", "inca", "etas", "vector", "vn-1630",
    "valuecan", "labview", "python", "c++", "c#", "sql", "linux", "git", "jenkins", "ci/cd",
    "docker", "jira", "confluence", "doors", "polarion", "jama", "catia", "solidworks", "creo",
    "nx", "pandas", "numpy", "kubernetes", "terraform", "ansible", "aws", "azure", "gcp",
    "java", "javascript", "typescript", "react", "node.js", "go", "rust", "pytest",
    "robot framework", "gitlab", "github", "bitbucket", "ros", "ros2", "opencv",
})
DOMAIN_TERMS = frozenset({
    "adas", "advanced driver assistance", "autonomous", "autonomy", "perception", "sensor",
    "sensor fusion", "fusion", "lidar", "radar", "camera", "localization", "planning", "control",
    "vehicle dynamics", "automotive", "automotive industry", "validation", "verification",
    "hardware-in-the-loop", "software-in-the-loop", "model-in-the-loop", "hil", "sil", "mil",
    "test automation", "simulation", "adas validation", "adas test", "driving validation",
    "safety", "iso 26262", "asil", "aspice",
})
INDUSTRY_TERMS = frozenset({
    "automotive", "automotive industry", "automaker", "oem", "tier 1", "tier-1", "vehicle",
    "vehicle program", "passenger vehicle", "commercial vehicle", "adas", "autonomous vehicle",
})
RESPONSIBILITY_VERBS = re.compile(
    r"\b(develop|design|build|test|validate|verify|integrate|maintain|support|lead|own|"
    r"perform|execute|create|review|analyze|investigate|troubleshoot|document|coordinate|"
    r"plan|manage|drive|improve|ensure|define|implement|run|operate|debug|automate|"
    r"collaborate|communicate|report|deploy|release)\b",
    re.IGNORECASE,
)
EDUCATION_RE = re.compile(
    r"\b(bachelor|master|phd|doctorate|degree|b\.s\.|m\.s\.|bs\b|ms\b|associate|"
    r"university|college)\b",
    re.IGNORECASE,
)
CERT_RE = re.compile(r"\b(certif(?:ication|ied|icate)|license|licence|credential)\b",
                     re.IGNORECASE)
EXPERIENCE_RE = re.compile(
    r"\b(\d+\s*\+?\s*(?:years?|yrs?)|at least\s+\d+\s*(?:years?|yrs?)|"
    r"experience\s+(?:with|in|using)|prior\s+experience)\b",
    re.IGNORECASE,
)
SALARY_RE = re.compile(
    r"\$\s*(\d[\d,]*(?:\.\d+)?)\s*(?:-|–|—|to)\s*\$?\s*(\d[\d,]*(?:\.\d+)?)",
    re.IGNORECASE,
)
LOCATION_RE = re.compile(
    r"\b([A-Z][A-Za-z.'-]+(?:\s+[A-Z][A-Za-z.'-]+)*,\s*"
    r"(?:[A-Z]{2}|[A-Z][a-z]+(?:\s+[A-Z][a-z]+)?))\b"
)

_HEADING_ALIASES = {
    "responsibilities": {
        "responsibilities", "responsibility", "what you'll do", "what you will do",
        "what you'll be doing", "the role", "about the role", "job description", "duties",
        "key responsibilities", "your responsibilities", "day to day", "day-to-day",
        "roles and responsibilities", "you will", "in this role you will",
    },
    "required": {
        "requirements", "required", "required qualifications", "qualifications",
        "minimum qualifications", "basic qualifications", "what you'll need",
        "what you will need", "must have", "must-have", "required skills",
        "required experience", "education requirements", "what we're looking for",
        "what we are looking for", "who you are", "skills and experience",
        "what you'll bring", "what you bring", "your background", "background",
        "basic requirements",
    },
    "preferred": {
        "preferred", "preferred qualifications", "preferred skills", "nice to have",
        "nice-to-have", "bonus", "bonus points", "plus", "desired", "desired qualifications",
        "additional qualifications", "additional skills",
    },
    "about": {
        "about", "about us", "company", "company overview", "benefits", "perks",
        "compensation", "what we offer", "why join us", "equal opportunity", "eeo",
        "legal", "privacy", "how to apply", "location", "the team",
    },
}

CONSTRAINT_PATTERNS = {
    "work_authorization": re.compile(
        r"\b(authori[sz]ed\s+to\s+work|right\s+to\s+work|work\s+authori[sz]ation|"
        r"eligible\s+to\s+work|employment\s+eligibility)\b", re.IGNORECASE),
    "sponsorship": re.compile(
        r"\b(sponsor(?:ship|ed|ing)?|visa|h[\s-]?1[\s-]?b|immigration|work\s+permit)\b",
        re.IGNORECASE),
    "clearance": re.compile(
        r"\b(security\s+clearance|clearance|itar|export\s+control|controlled\s+technology)\b",
        re.IGNORECASE),
    "location": re.compile(
        r"\b(must\s+be\s+located|must\s+reside|reside\s+in|commutable|relocat(?:e|ion)|"
        r"on-?site|in[- ]office|work\s+from\s+(?:the\s+)?office|hybrid|remote)\b",
        re.IGNORECASE),
    "travel": re.compile(r"\b(travel|travel\s+up\s+to|%?\s*travel)\b", re.IGNORECASE),
    "employment_type": re.compile(
        r"\b(full[- ]time|part[- ]time|contract|temporary|internship|co-?op|"
        r"fixed[- ]term|permanent)\b", re.IGNORECASE),
}


def _clean(line: str) -> str:
    line = line.replace("\u2022", " ").replace("\u25cf", " ").replace("\uf0b7", " ")
    line = line.replace("\t", " ").strip()
    line = re.sub(r"^#{1,6}\s*", "", line)
    line = re.sub(r"^[-*–—•·]\s*", "", line)
    line = re.sub(r"^\d+[.)]\s*", "", line)
    return re.sub(r"\s+", " ", line).strip()


def _heading_key(line: str):
    value = _clean(line).strip(":").strip().lower()
    value = re.sub(r"[^a-z0-9&/+' -]", " ", value)
    value = re.sub(r"\s+", " ", value).strip()
    for key, aliases in _HEADING_ALIASES.items():
        if value in aliases:
            return key
    return None


def _sentences(lines: list[str]) -> list[str]:
    out = []
    for line in lines:
        cleaned = _clean(line)
        if not cleaned:
            continue
        if len(cleaned) <= 240:
            out.append(cleaned)
            continue
        for piece in re.split(r"(?<=[.!?])\s+", cleaned):
            piece = piece.strip()
            if piece:
                out.append(piece)
    return out


def _unique(items) -> list:
    seen = set()
    out = []
    for item in items:
        key = str(item).lower().strip()
        if key and key not in seen:
            seen.add(key)
            out.append(item)
    return out


def terms_in(text: str, terms) -> list[str]:
    """Return known terms present in text, once each and in vocabulary order."""
    lowered = str(text or "").lower()
    found = []
    for term in terms:
        if re.search(r"(?<![a-z0-9])" + re.escape(term) + r"(?![a-z0-9])", lowered):
            found.append(term)
    return found


def _section_lines(text: str) -> dict[str, list[str]]:
    sections = {"header": [], "general": []}
    current = "header"
    for raw in str(text or "").replace("\r\n", "\n").splitlines():
        cleaned = _clean(raw)
        if not cleaned:
            continue
        key = _heading_key(cleaned)
        if key:
            current = key
            sections.setdefault(current, [])
            continue
        sections.setdefault(current, []).append(cleaned)
    return sections


def _classify_item(text: str, section: str) -> dict:
    lowered = text.lower()
    kind = "responsibility" if section == "responsibilities" else "other"
    if CONSTRAINT_PATTERNS["work_authorization"].search(text) or \
            CONSTRAINT_PATTERNS["sponsorship"].search(text) or \
            CONSTRAINT_PATTERNS["clearance"].search(text):
        kind = "constraint"
    elif EDUCATION_RE.search(text):
        kind = "education"
    elif CERT_RE.search(text):
        kind = "certification"
    elif EXPERIENCE_RE.search(text):
        kind = "experience"
    else:
        found = terms_in(text, TECH_TERMS)
        if found:
            kind = "skill"
        elif terms_in(text, DOMAIN_TERMS):
            kind = "domain"
        elif RESPONSIBILITY_VERBS.search(text):
            kind = "responsibility"
    return {
        "text": text,
        "kind": kind,
        "terms": _unique(terms_in(text, TECH_TERMS)),
        "domain_terms": _unique(terms_in(text, DOMAIN_TERMS)),
        "industry_terms": _unique(terms_in(text, INDUSTRY_TERMS)),
        "years": _years_required(text),
        "section": section,
    }


def _years_required(text: str):
    match = EXPERIENCE_RE.search(text)
    if not match:
        return None
    numbers = re.search(r"(\d+)\s*\+?", match.group(0))
    return int(numbers.group(1)) if numbers else None


def _categorize(items: list[dict]) -> dict:
    categorized = {
        "items": items,
        "skills": [], "tools": [], "experience": [], "domain_knowledge": [],
        "education": [], "certifications": [], "responsibilities": [],
        "industry_experience": [],
    }
    for item in items:
        if item["kind"] == "constraint":
            continue
        for term in item["terms"]:
            categorized["skills"].append(term)
            if term in TOOL_TERMS:
                categorized["tools"].append(term)
        categorized["domain_knowledge"].extend(item["domain_terms"])
        categorized["industry_experience"].extend(item["industry_terms"])
        if item["kind"] == "experience":
            categorized["experience"].append(item["text"])
        elif item["kind"] == "education":
            categorized["education"].append(item["text"])
        elif item["kind"] == "certification":
            categorized["certifications"].append(item["text"])
        elif item["kind"] == "responsibility":
            categorized["responsibilities"].append(item["text"])
    for key, value in categorized.items():
        if key != "items":
            categorized[key] = _unique(value)
    return categorized


def _constraints(sections: dict[str, list[str]]) -> tuple[dict, list[dict]]:
    constraints = {key: [] for key in CONSTRAINT_PATTERNS}
    items = []
    seen = set()
    for section, lines in sections.items():
        for line in lines:
            for key, pattern in CONSTRAINT_PATTERNS.items():
                if not pattern.search(line):
                    continue
                constraints[key].append(line)
                marker = (key, line.lower(), section)
                if marker not in seen:
                    seen.add(marker)
                    items.append({"category": key, "text": line, "section": section})
    for key, value in constraints.items():
        constraints[key] = _unique(value)
    return constraints, items


def _role_metadata(text: str, title="", company="", location="", url="", job_id="",
                   employment_type="") -> dict:
    body = str(text or "")
    lowered = body.lower()
    mode_hits = set()
    if re.search(r"\bhybrid\b", lowered):
        mode_hits.add("hybrid")
    if re.search(r"\bremote\b", lowered):
        mode_hits.add("remote")
    if re.search(r"\b(on-?site|onsite|in[- ]office|work\s+from\s+(?:the\s+)?office)\b",
                 lowered):
        mode_hits.add("onsite")
    if len(mode_hits) == 1:
        work_mode = next(iter(mode_hits))
    elif "hybrid" in mode_hits:
        work_mode = "hybrid"
    elif mode_hits:
        work_mode = "unknown"
    else:
        work_mode = "unknown"
    if not location:
        match = re.search(
            r"(?:location|based in|located in|must be located in|must reside in|"
            r"reside in)\s*(?:[:\-]\s*)?([A-Za-z0-9 .'(),/+-]{2,80})",
            body,
            re.IGNORECASE,
        )
        if match:
            location = match.group(1).strip().rstrip(".")
        else:
            header = "\n".join(str(text or "").splitlines()[:10])
            location_match = LOCATION_RE.search(header)
            if location_match:
                location = location_match.group(1).strip()
    employment_type = employment_type or ""
    for value in ("full-time", "full time", "part-time", "contract", "temporary",
                  "internship", "co-op", "permanent"):
        if re.search(r"\b" + re.escape(value) + r"\b", lowered):
            employment_type = value
            break
    seniority = ""
    for value in ("intern", "co-op", "entry level", "junior", "senior", "staff",
                  "principal", "lead", "manager", "director", "vp", "chief"):
        if re.search(r"\b" + re.escape(value) + r"\b", (title or "").lower()):
            seniority = value
            break
    if not seniority:
        for value in ("senior", "staff", "principal", "lead", "junior", "entry level"):
            if re.search(r"\b" + re.escape(value) + r"\b", lowered):
                seniority = value
                break
    return {
        "title": str(title or "").strip(),
        "company": str(company or "").strip(),
        "location": str(location or "").strip(),
        "url": str(url or "").strip(),
        "job_id": str(job_id or "").strip(),
        "work_mode": work_mode,
        "employment_type": employment_type or "unknown",
        "seniority": seniority or "unknown",
    }


def _cache_key(text: str, metadata: dict) -> str:
    raw = repr((str(text or ""), sorted(metadata.items())))
    return hashlib.sha256(raw.encode("utf-8", "replace")).hexdigest()


_ANALYSIS_CACHE: dict[str, dict] = {}


def analyze_job_description(text: str, *, title: str = "", company: str = "",
                            location: str = "", url: str = "", job_id: str = "",
                            employment_type: str = "") -> dict:
    """Analyze a complete JD and return a structured, reproducible result.

    Repeated identical JD/metadata inputs are served from a small in-memory cache.
    """
    metadata = {
        "title": title, "company": company, "location": location, "url": url,
        "job_id": job_id, "employment_type": employment_type,
    }
    cache_key = _cache_key(text, metadata)
    if cache_key in _ANALYSIS_CACHE:
        return copy.deepcopy(_ANALYSIS_CACHE[cache_key])

    raw_text = str(text or "").strip()
    sections = _section_lines(raw_text)
    required_lines = list(sections.get("required", []))
    preferred_lines = list(sections.get("preferred", []))
    responsibility_lines = list(sections.get("responsibilities", []))
    general_lines = list(sections.get("general", []))

    # Without headings, explicit "required"/"preferred" wording still classifies a sentence.
    for line in general_lines:
        lowered = line.lower()
        if re.search(r"\b(preferred|nice to have|bonus|plus|desired|a plus)\b", lowered):
            preferred_lines.append(line)
        elif re.search(r"\b(required|must|minimum|at least|need to|needs? to|"
                       r"qualification|who you are)\b", lowered):
            required_lines.append(line)
        elif RESPONSIBILITY_VERBS.search(line):
            responsibility_lines.append(line)
        else:
            # Keep unclassified content explicit instead of pretending it is a requirement.
            sections.setdefault("unspecified", []).append(line)

    required_items = [_classify_item(line, "required") for line in _sentences(required_lines)]
    preferred_items = [_classify_item(line, "preferred") for line in _sentences(preferred_lines)]
    responsibility_items = [
        _classify_item(line, "responsibilities") for line in _sentences(responsibility_lines)
    ]
    # An explicit "preferred" line that appears in a required section must not become mandatory;
    # conversely, an explicit mandatory line in a preferred section stays mandatory.
    for item in required_items:
        if re.search(r"\b(preferred|nice to have|bonus|a plus)\b", item["text"].lower()):
            item["section"] = "preferred"
            preferred_items.append(item)
    for item in preferred_items:
        if re.search(r"\b(required|must|minimum)\b", item["text"].lower()) and \
                not re.search(r"\b(preferred|nice to have|bonus|a plus)\b", item["text"].lower()):
            item["section"] = "required"
            required_items.append(item)
    required_items = [item for item in required_items if item["section"] == "required"]
    preferred_items = [item for item in preferred_items if item["section"] == "preferred"]

    required = _categorize(required_items)
    preferred = _categorize(preferred_items)
    responsibilities = _unique([item["text"] for item in responsibility_items])
    constraints, constraint_items = _constraints(sections)
    constraints_text = _unique([line for values in constraints.values() for line in values])

    notes = []
    completeness = "complete"
    if not raw_text:
        completeness = "missing"
        notes.append("job description text is unavailable")
    elif not required["items"] and not preferred["items"] and not responsibilities:
        completeness = "partial"
        notes.append("no structured requirements or responsibilities were extracted")
    elif len(raw_text) < 80:
        completeness = "partial"
        notes.append("job description is unusually short; review the extracted requirements")
    if sections.get("unspecified"):
        notes.append("some content was not classifiable and is preserved as unspecified")
    if not required["items"]:
        notes.append("no mandatory requirements were identified; do not treat this as a weak match")

    role = _role_metadata(raw_text, title, company, location, url, job_id, employment_type)
    result = {
        "schema_version": SCHEMA_VERSION,
        "role": role,
        "required": required,
        "preferred": preferred,
        "responsibilities": responsibilities,
        "potential_constraints": constraints,
        "constraint_items": constraint_items,
        "constraint_text": constraints_text,
        "unspecified": _unique(sections.get("unspecified", [])),
        "analysis_completeness": completeness,
        "analysis_complete": completeness == "complete",
        "analysis_notes": notes,
        "salary_ranges": _salary_ranges(raw_text),
        "text_chars": len(raw_text),
    }
    _ANALYSIS_CACHE[cache_key] = copy.deepcopy(result)
    return result


def _salary_ranges(text: str) -> list[dict]:
    out = []
    for match in SALARY_RE.finditer(str(text or "")):
        try:
            low = int(float(match.group(1).replace(",", "")))
            high = int(float(match.group(2).replace(",", "")))
        except ValueError:
            continue
        if high < low:
            low, high = high, low
        out.append({"min": low, "max": high, "text": match.group(0)})
    return out


def clear_analysis_cache() -> None:
    _ANALYSIS_CACHE.clear()


def analysis_for_job(job: dict) -> dict:
    """Analyze a job dictionary carrying jd_text and metadata."""
    return analyze_job_description(
        job.get("jd_text", ""),
        title=job.get("title", ""), company=job.get("company", ""),
        location=job.get("location", ""), url=job.get("url", ""),
        job_id=job.get("job_id", ""), employment_type=job.get("employment_type", ""),
    )
