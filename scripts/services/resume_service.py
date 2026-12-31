"""Resume extraction and review-before-save onboarding services.

Extraction is pure: it reads the source resume and returns structured fields without touching
profile.json. ``create_review_artifact`` preserves the original master resume and writes a
review artifact; only an explicit ``confirm_review(..., approve=True)`` merges extracted fields
into profile.json. Sensitive eligibility fields are never inferred.
"""
from __future__ import annotations

import copy
import hashlib
import re
import shutil
import sys
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path
from xml.etree import ElementTree

_RUNTIME = Path(__file__).resolve().parents[1] / "runtime"
if str(_RUNTIME) not in sys.path:
    sys.path.insert(0, str(_RUNTIME))

import profile_paths  # noqa: E402
from . import experience_model, privacy, profile_service, storage  # noqa: E402

SUPPORTED_EXTENSIONS = (".pdf", ".docx", ".txt", ".md")
NOT_INFERRED = (
    "work_authorization",
    "sponsorship",
    "immigration_status",
    "salary_expectations",
    "legal_declarations",
)

_EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_PHONE_RE = re.compile(
    r"(?<!\d)(?:\+?\d{1,3}[\s.-]?)?(?:\(\d{3}\)|\d{3})[\s.-]?\d{3}[\s.-]?\d{4}(?!\d)"
)
_LINKEDIN_RE = re.compile(
    r"(?:https?://)?(?:www\.)?linkedin\.com/in/[A-Za-z0-9_%\-/]+", re.IGNORECASE
)
_URL_RE = re.compile(r"(?:https?://|www\.)[^\s|,;]+", re.IGNORECASE)
_LOCATION_RE = re.compile(r"\b([A-Z][A-Za-z.'-]+(?:\s+[A-Z][A-Za-z.'-]+)*,\s*"
                           r"(?:[A-Z]{2}|[A-Z][a-z]+(?:\s+[A-Z][a-z]+)?))\b")
_MONTH_NAME = (
    r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|Jun(?:e)?|"
    r"Jul(?:y)?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|Oct(?:ober)?|Nov(?:ember)?|"
    r"Dec(?:ember)?)"
)
_DATE_TOKEN = (
    rf"(?:{_MONTH_NAME}\.?\s+(?:(?:\d{{1,2}})(?:st|nd|rd|th)?,?\s+)?(?:19|20)\d{{2}}"
    rf"|\d{{1,2}}/\d{{4}}|(?:19|20)\d{{2}})"
)
_DATE_END = rf"(?:{_DATE_TOKEN}|Present|Current|Now|Ongoing)"
_DATE_RANGE_RE = re.compile(
    rf"{_DATE_TOKEN}\s*(?:-|–|—|to)\s*{_DATE_END}",
    re.IGNORECASE,
)
_DETAIL_START_RE = re.compile(
    r"^(?:ran|run|built|build|developed|led|analyzed|analysed|created|managed|"
    r"designed|implemented|validated|verified|tested|supported|collaborated|delivered|"
    r"performed|worked|responsible|conducted|executed|maintained|improved|reduced|"
    r"increased|migrated|automated|coordinated|owned|drove|helped|assisted|documented|"
    r"logged|reviewed|defined|architected|deployed|configured|integrated|debugged|"
    r"resolved|optimized|optimised|planned|established|provided|ensured|facilitated|"
    r"generated|prepared|presented|reported|tracked|utilized|used|wrote|authored|"
    r"trained|mentored|participated|served|spearheaded|streamlined|orchestrated|"
    r"engineered|programmed|scripted|collected|measured|recorded|monitored|remediated)\b",
    re.IGNORECASE,
)
_PROJECT_LITERAL_RE = re.compile(
    r"^(?:project|program)\s*[:\-–—]\s*", re.IGNORECASE
)
_PROJECT_CODE_RE = re.compile(
    r"(?:/|\b[A-Z]{2,}[A-Z0-9.]*\b|\b[A-Z]{1,3}\d+[A-Z0-9.]*\b)"
)
_SECTION_ALIASES = {
    "summary": {"summary", "professional summary", "profile", "about", "objective"},
    "skills": {"skills", "technical skills", "core skills", "competencies", "key skills"},
    "experience": {"experience", "professional experience", "work experience", "employment",
                   "employment history", "work history"},
    "education": {"education", "academic background", "academics"},
    "projects": {"projects", "key projects", "selected projects", "personal projects"},
    "certifications": {"certifications", "certificates", "licenses",
                       "licenses certifications", "licenses and certifications"},
}
_TITLE_WORDS = re.compile(
    r"\b(engineer|developer|analyst|specialist|technician|intern|manager|lead|consultant|"
    r"designer|scientist|architect|coordinator|director|associate|assistant|test|validation|"
    r"software|hardware|systems?|programmer|administrator|supervisor)\b",
    re.IGNORECASE,
)
_COMPANY_WORDS = re.compile(
    r"\b(inc|llc|corp|corporation|ltd|company|group|motors|technologies|technology|systems|"
    r"labs|solutions|automotive|industries|university|college)\b",
    re.IGNORECASE,
)


def _clean_line(line: str) -> str:
    line = line.replace("\u2022", " ").replace("\u25cf", " ").replace("\uf0b7", " ")
    line = line.replace("\t", " ").strip()
    line = re.sub(r"^[-*–—•·]\s*", "", line).strip()
    return re.sub(r"\s+", " ", line)


def _read_pdf(path: Path) -> str:
    from pypdf import PdfReader

    reader = PdfReader(str(path))
    return "\n".join((page.extract_text() or "") for page in reader.pages)


def _read_docx(path: Path) -> str:
    try:
        with zipfile.ZipFile(path) as archive:
            document = archive.read("word/document.xml")
    except (zipfile.BadZipFile, KeyError) as error:
        raise ValueError("DOCX file is unreadable or missing word/document.xml") from error
    try:
        root = ElementTree.fromstring(document)
    except ElementTree.ParseError as error:
        raise ValueError("DOCX document.xml is not valid XML") from error
    paragraphs = []
    for paragraph in root.iter():
        if not paragraph.tag.endswith("}p"):
            continue
        parts = []
        for node in paragraph.iter():
            tag = node.tag.rsplit("}", 1)[-1]
            if tag == "t" and node.text:
                parts.append(node.text)
            elif tag == "tab":
                parts.append(" ")
            elif tag in ("br", "cr"):
                parts.append(" ")
        paragraphs.append("".join(parts))
    return "\n".join(paragraphs)


def _redaction_root(root=None):
    try:
        return profile_paths.profile_root(root)
    except Exception:  # noqa: BLE001
        return root


def extract_text(path, root=None) -> str:
    """Extract plain text from a supported resume format (PDF, DOCX, TXT, MD)."""
    path = Path(path)
    redaction_root = _redaction_root(root)
    if not path.is_file():
        raise ValueError(
            privacy.redact_text(f"resume file not found: {path}", root=redaction_root)
        )
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        try:
            return _read_pdf(path)
        except Exception as error:
            raise ValueError(
                privacy.redact_text(
                    f"could not extract text from PDF: {error}", root=redaction_root
                )
            ) from error
    if suffix == ".docx":
        return _read_docx(path)
    if suffix in (".txt", ".md"):
        return path.read_text(encoding="utf-8-sig", errors="replace")
    raise ValueError(f"unsupported resume format {suffix!r}; supported: PDF, DOCX, TXT, MD")


def _heading_key(line: str):
    cleaned = _clean_line(line).strip(":# ").strip().lower()
    cleaned = re.sub(r"[^a-z ]", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    for key, aliases in _SECTION_ALIASES.items():
        if cleaned in aliases:
            return key
    return None


def _raw_line_is_bullet(raw: str) -> bool:
    stripped = str(raw or "").strip()
    return bool(re.match(r"^(?:[-*]|[\u2022\u25cf\u25aa\u25e6]|\d+[.)])(?:\s+|$)", stripped))


def _line_entry(raw) -> dict:
    raw_text = str(raw or "").rstrip()
    return {
        "raw": raw_text,
        "text": _clean_line(raw_text),
        "bullet": _raw_line_is_bullet(raw_text),
        "blank_before": False,
        "indented": bool(re.match(r"^\s+", raw_text)),
    }


def _split_sections_detailed(lines: list[str]):
    sections = {"header": []}
    current = "header"
    pending_blank = False
    for line in lines:
        cleaned = _clean_line(line)
        if not cleaned:
            pending_blank = True
            continue
        key = _heading_key(cleaned)
        if key:
            current = key
            sections.setdefault(current, [])
            pending_blank = False
            continue
        entry = _line_entry(line)
        entry["text"] = cleaned
        entry["blank_before"] = pending_blank
        sections.setdefault(current, []).append(entry)
        pending_blank = False
    return sections


def _split_sections(lines: list[str]):
    detailed = _split_sections_detailed(lines)
    return {key: [entry["text"] for entry in value] for key, value in detailed.items()}


def _extract_identity(header_lines: list[str]) -> dict:
    identity = {"legal_name": "", "email": "", "phone": "", "location": "",
                "linkedin": "", "portfolio": ""}
    header_text = "\n".join(header_lines)
    email = _EMAIL_RE.search(header_text)
    if email:
        identity["email"] = email.group(0)
    phone = _PHONE_RE.search(header_text)
    if phone:
        identity["phone"] = phone.group(0).strip()
    linkedin = _LINKEDIN_RE.search(header_text)
    if linkedin:
        identity["linkedin"] = linkedin.group(0).rstrip(".,;)")
    for match in _URL_RE.finditer(header_text):
        url = match.group(0).rstrip(".,;)")
        if "linkedin.com" in url.lower() or url == identity["linkedin"]:
            continue
        identity["portfolio"] = url
        break
    location = _LOCATION_RE.search("\n".join(header_lines[:8]))
    if location:
        identity["location"] = location.group(1).strip()
    for raw in header_lines[:8]:
        line = _clean_line(raw)
        if not line or len(line) > 80:
            continue
        if _EMAIL_RE.search(line) or _URL_RE.search(line) or _PHONE_RE.search(line):
            continue
        if line.lower() in ("resume", "curriculum vitae", "cv"):
            continue
        words = line.split()
        if not (1 <= len(words) <= 6):
            continue
        if any(char.isdigit() for char in line):
            continue
        if not re.fullmatch(r"[A-Za-z][A-Za-z.'’\- ]+", line):
            continue
        identity["legal_name"] = line
        break
    return identity


def _split_list(lines: list[str]) -> list[str]:
    items = []
    seen = set()
    for line in lines:
        cleaned = _clean_line(line)
        if not cleaned:
            continue
        for part in re.split(r"[,;|]", cleaned):
            item = part.strip(" -–—")
            if item and item.lower() not in seen:
                seen.add(item.lower())
                items.append(item)
    return items


def _line_items(lines: list[str]) -> list[str]:
    return [_clean_line(line) for line in lines if _clean_line(line)]


def _looks_like_section_item(line: str) -> bool:
    return bool(re.search(r"\b(19|20)\d{2}\b", line)) or _TITLE_WORDS.search(line) \
        or _COMPANY_WORDS.search(line)


def _strip_heading_delimiters(value: str) -> str:
    text = str(value or "").strip()
    text = _PROJECT_LITERAL_RE.sub("", text).strip()
    text = re.sub(r"^[\s|–—,\-:;]+", "", text)
    text = re.sub(r"[\s|–—,\-:;]+$", "", text)
    return text.strip()


def _heading_date_parts(text: str) -> tuple[str, str, bool]:
    """Split a heading line into (name/remainder, date range, usable_flag)."""
    text = _clean_line(text)
    matches = list(_DATE_RANGE_RE.finditer(text))
    if not matches:
        return text, "", False
    match = matches[-1]
    prefix = text[:match.start()].rstrip()
    suffix = text[match.end():].strip()
    date_text = match.group(0).strip()
    paired = {")": "(", "]": "[", "}": "{"}
    if suffix and suffix[0] in paired and prefix.endswith(paired[suffix[0]]):
        prefix = prefix[:-1].rstrip()
        suffix = suffix[1:].strip()
    suffix_is_delimiter = not suffix or bool(
        re.fullmatch(r"[)\]}\.,;:\s|–—-]*", suffix)
    )
    if suffix and not suffix_is_delimiter:
        if prefix:
            return text, "", False
        remainder = _strip_heading_delimiters(suffix)
        return remainder, date_text, True
    remainder = _strip_heading_delimiters((prefix + " " + suffix).strip())
    return remainder, date_text, True


def _looks_like_detail_line(text: str, bullet: bool = False) -> bool:
    if bullet:
        return True
    if not text:
        return True
    if text.endswith((".", ";")):
        return True
    if _DETAIL_START_RE.match(text):
        return True
    if len(text.split()) > 18:
        return True
    return False


def _looks_like_title_text(text: str) -> bool:
    if not text or _looks_like_detail_line(text, False):
        return False
    if len(text.split()) > 10:
        return False
    return bool(_TITLE_WORDS.search(text))


def _looks_like_company_text(text: str) -> bool:
    if not text:
        return False
    return bool(_COMPANY_WORDS.search(text))


def _looks_like_project_text(text: str, literal: bool = False) -> bool:
    if not text:
        return False
    if literal or _PROJECT_LITERAL_RE.match(text):
        return True
    if _PROJECT_CODE_RE.search(text):
        return True
    if len(text.split()) <= 8 and not _looks_like_title_text(text) \
            and not _looks_like_company_text(text):
        return True
    return False


def _split_heading_parts(text: str) -> list[str]:
    parts = [part.strip() for part in re.split(r"\s*[|–—]\s*|\s+-\s+", text)
             if part.strip()]
    return parts or ([text.strip()] if text.strip() else [])


def _next_line_suggests_role(entries: list[dict], index: int) -> bool:
    for next_index in range(index + 1, min(index + 3, len(entries))):
        entry = entries[next_index]
        text = _clean_line(entry.get("text", ""))
        if not text:
            continue
        if entry.get("bullet") or _looks_like_detail_line(text, False):
            return False
        remainder, dates, has_date = _heading_date_parts(text)
        if has_date:
            if not remainder:
                return True
            if _PROJECT_LITERAL_RE.match(text):
                return False
            return bool(_looks_like_company_text(remainder)
                        or _looks_like_title_text(remainder))
        if _PROJECT_LITERAL_RE.match(text) or _looks_like_project_text(text):
            return False
        return bool(_looks_like_title_text(text) or _looks_like_company_text(text))
    return False


def _parse_experience_with_meta(entries: list[dict]) -> tuple[list[dict], list[str], list[str]]:
    roles: list[dict] = []
    flags: list[str] = []
    unassigned: list[str] = []
    current_role: dict | None = None
    current_project: dict | None = None

    def flag(message: str) -> None:
        if message and message not in flags:
            flags.append(message)

    def add_unassigned(text: str, reason: str) -> None:
        if text and text not in unassigned:
            unassigned.append(text)
        flag(f"{reason}: {text}")

    def start_role(title: str = "", employer: str = "", dates: str = "") -> dict:
        nonlocal current_role, current_project
        role = {"title": title.strip(), "employer": employer.strip(),
                "dates": dates.strip(), "details": [], "projects": []}
        roles.append(role)
        current_role = role
        current_project = None
        return role

    def add_detail(text: str) -> None:
        if current_project is not None:
            current_project["details"].append(text)
        elif current_role is not None:
            current_role["details"].append(text)
        else:
            add_unassigned(text, "Experience content could not be attached to an employment record")

    def start_project(name: str, dates: str = "") -> None:
        nonlocal current_project
        if current_role is None:
            add_unassigned(name or dates,
                           "Project line could not be attached to an employment record")
            return
        project = {"name": name.strip(), "dates": dates.strip(), "details": []}
        current_role.setdefault("projects", []).append(project)
        current_project = project

    def role_has_content(role: dict | None) -> bool:
        if role is None:
            return False
        return bool(role.get("title") or role.get("employer") or role.get("dates")
                    or role.get("details") or role.get("projects"))

    index = 0
    while index < len(entries):
        entry = entries[index]
        text = _clean_line(entry.get("text", ""))
        if not text:
            index += 1
            continue
        bullet = bool(entry.get("bullet"))
        if bullet or _looks_like_detail_line(text, False):
            add_detail(text)
            index += 1
            continue

        literal_project = bool(_PROJECT_LITERAL_RE.match(text))
        work_text = _PROJECT_LITERAL_RE.sub("", text).strip() if literal_project else text
        remainder, dates, has_date = _heading_date_parts(text)
        if not has_date and _DATE_RANGE_RE.search(text):
            # A date range inside a non-heading line is description text, not a timeline.
            add_detail(text)
            index += 1
            continue

        if has_date:
            if not remainder:
                if current_project is not None and not current_project.get("dates"):
                    current_project["dates"] = dates
                elif current_role is not None and not current_role.get("dates"):
                    current_role["dates"] = dates
                else:
                    add_unassigned(text, "Ambiguous date-only experience line")
                index += 1
                continue

            parts = _split_heading_parts(remainder)
            title_candidate = ""
            employer_candidate = ""
            if " at " in remainder.lower() and len(parts) == 1:
                left, right = re.split(r"\bat\b", remainder, maxsplit=1, flags=re.IGNORECASE)
                left = _strip_heading_delimiters(left)
                right = _strip_heading_delimiters(right)
                if _looks_like_title_text(left):
                    title_candidate = left
                if _looks_like_company_text(right) or right:
                    employer_candidate = right
            else:
                title_parts = [part for part in parts if _looks_like_title_text(part)]
                company_parts = [part for part in parts if _looks_like_company_text(part)]
                if len(parts) >= 2:
                    if title_parts:
                        title_candidate = title_parts[0]
                    elif _looks_like_title_text(parts[0]):
                        title_candidate = parts[0]
                    others = [part for part in parts if part != title_candidate]
                    if company_parts:
                        company_others = [part for part in company_parts
                                          if part != title_candidate]
                        employer_candidate = company_others[0] if company_others else ""
                    if not employer_candidate and others:
                        employer_candidate = others[0]
                else:
                    if _looks_like_company_text(remainder) and not _looks_like_title_text(remainder):
                        employer_candidate = remainder
                    elif _looks_like_title_text(remainder):
                        title_candidate = remainder
                    elif _looks_like_company_text(remainder):
                        employer_candidate = remainder
                    else:
                        employer_candidate = ""

            project_signal = literal_project or (
                _looks_like_project_text(remainder, literal_project)
                and not employer_candidate
                and not (title_candidate and len(parts) >= 2)
            )
            if project_signal and current_role is not None:
                start_project(remainder, dates)
                index += 1
                continue
            if not title_candidate and not employer_candidate:
                if current_role is not None and project_signal:
                    start_project(remainder, dates)
                else:
                    add_unassigned(text, "Employment heading with dates could not be classified confidently")
                index += 1
                continue

            # Fill an open two-line role header when appropriate.
            if current_role is not None and not current_role.get("dates"):
                same_title = (title_candidate and current_role.get("title")
                              and title_candidate.casefold() == current_role["title"].casefold())
                can_fill = (
                    (same_title and not employer_candidate and not current_role.get("employer"))
                    or (employer_candidate and not title_candidate
                        and not current_role.get("employer")
                        and bool(current_role.get("title")))
                    or (title_candidate and not current_role.get("title")
                        and not current_role.get("employer"))
                )
                if can_fill:
                    if title_candidate and not current_role.get("title"):
                        current_role["title"] = title_candidate
                    if employer_candidate and not current_role.get("employer"):
                        current_role["employer"] = employer_candidate
                    current_role["dates"] = dates
                    index += 1
                    continue

            role = start_role(title_candidate, employer_candidate, dates)
            if not role.get("title") or not role.get("employer"):
                flag("Employment entry is missing a recognized title or employer; review extracted fields")
            index += 1
            continue

        # Lines without a date range.
        if literal_project:
            if current_role is None:
                add_unassigned(text, "Project heading could not be attached to an employment record")
            else:
                start_project(work_text)
            index += 1
            continue

        title_like = _looks_like_title_text(text)
        company_like = _looks_like_company_text(text)
        project_like = _looks_like_project_text(text)
        if current_role is None:
            if title_like and _next_line_suggests_role(entries, index):
                start_role(title=text)
            elif company_like:
                start_role(employer=text)
                flag("Employment entry is missing a recognized title; review extracted fields")
            elif title_like:
                start_role(title=text)
                flag("Employment entry may be missing employer/date details; review extracted fields")
            else:
                add_unassigned(text, "Experience content could not be classified confidently")
            index += 1
            continue

        if title_like:
            if not current_role.get("title"):
                current_role["title"] = text
            elif _next_line_suggests_role(entries, index):
                start_role(title=text)
            elif project_like or current_role.get("dates"):
                # Likely a project heading containing a role keyword; kept under the role.
                start_project(text)
            else:
                current_role["title"] = text
            index += 1
            continue
        if company_like:
            if not current_role.get("employer"):
                current_role["employer"] = text
            elif not current_role.get("title"):
                start_role(employer=text)
            else:
                # A new role may begin with an employer line without a title; only start it when
                # a following line carries a date range, otherwise retain as role details.
                next_entry = entries[index + 1] if index + 1 < len(entries) else None
                next_text = _clean_line(next_entry.get("text", "")) if next_entry else ""
                next_remainder, next_dates, next_has_date = (
                    _heading_date_parts(next_text) if next_text else ("", "", False)
                )
                if next_has_date and not next_remainder and next_dates:
                    start_role(employer=text)
                    flag("Employment entry is missing a recognized title; review extracted fields")
                else:
                    add_detail(text)
            index += 1
            continue
        if project_like or not role_has_content(current_role):
            if current_role.get("title") or current_role.get("employer"):
                start_project(work_text)
            else:
                add_unassigned(text, "Experience content could not be classified confidently")
            index += 1
            continue
        # Non-bullet descriptive line without a detail verb: retain with the nearest record.
        add_detail(text)
        flag("Unclassified experience line retained for review")
        index += 1

    entries_out = []
    for role in roles:
        if not (role.get("title") or role.get("employer") or role.get("dates")
                or role.get("details") or role.get("projects")):
            continue
        entry = {
            "title": role.get("title", "").strip(),
            "employer": role.get("employer", "").strip(),
            "dates": role.get("dates", "").strip(),
            "details": [line for line in role.get("details", []) if line],
        }
        projects = []
        for project in role.get("projects", []):
            if not (project.get("name") or project.get("dates") or project.get("details")):
                continue
            projects.append({
                "name": str(project.get("name") or "").strip(),
                "dates": str(project.get("dates") or "").strip(),
                "details": [line for line in project.get("details", []) if line],
            })
        if projects:
            entry["projects"] = projects
        entries_out.append(entry)
    return entries_out, flags, unassigned


def _parse_experience(lines: list[str]) -> list[dict]:
    entries = []
    for raw in lines:
        text = _clean_line(raw)
        if not text:
            continue
        entries.append({
            "raw": str(raw),
            "text": text,
            "bullet": _raw_line_is_bullet(raw),
            "blank_before": False,
            "indented": bool(re.match(r"^\s+", str(raw))),
        })
    return _parse_experience_with_meta(entries)[0]


def parse_resume_text(text: str) -> dict:
    """Conservatively extract resume content. Missing fields stay empty; nothing is invented."""
    lines = [line.rstrip() for line in str(text or "").replace("\r\n", "\n").splitlines()]
    detailed = _split_sections_detailed(lines)
    sections = {key: [entry["text"] for entry in value] for key, value in detailed.items()}
    header = sections.get("header", [])
    identity = _extract_identity(header)
    skills = _split_list(sections.get("skills", []))
    education = _line_items(sections.get("education", []))
    projects = _line_items(sections.get("projects", []))
    certifications = _line_items(sections.get("certifications", []))
    experience, review_flags, unassigned_experience = _parse_experience_with_meta(
        detailed.get("experience", [])
    )
    derived = experience_model.derive_experience_arrays(experience)
    missing_sections = [key for key in ("skills", "experience", "education", "projects",
                                        "certifications")
                        if not sections.get(key)]
    return {
        "identity": identity,
        "education": education,
        "experience": experience,
        "employers": derived["employers"],
        "job_titles": derived["job_titles"],
        "employment_dates": derived["employment_dates"],
        "skills": skills,
        "projects": projects,
        "certifications": certifications,
        "professional_experience": derived["professional_experience"],
        "missing_sections": missing_sections,
        "review_flags": review_flags,
        "unassigned_experience": unassigned_experience,
    }


def extract_resume(path, root=None) -> dict:
    """Pure extraction service; never writes files or profile data.

    Diagnostic/error strings are root-aware redacted. The success ``source`` field remains the
    resolved operational path required by internal callers; external API/CLI boundaries redact it.
    """
    source = Path(path)
    redaction_root = _redaction_root(root)
    if not source.is_file():
        return {
            "ok": False,
            "error": privacy.redact_text(
                f"resume file not found: {source}", root=redaction_root
            ),
        }
    if source.suffix.lower() not in SUPPORTED_EXTENSIONS:
        return {"ok": False, "error": f"unsupported resume format {source.suffix.lower()!r}; "
                                      "supported: PDF, DOCX, TXT, MD"}
    try:
        text = extract_text(source, root=root)
    except ValueError as error:
        return {"ok": False,
                "error": privacy.redact_text(str(error), root=redaction_root)}
    extracted = parse_resume_text(text)
    return {
        "ok": True,
        "source": str(source),
        "format": source.suffix.lower().lstrip("."),
        "text_chars": len(text.strip()),
        "extracted": extracted,
        "not_inferred": list(NOT_INFERRED),
        "requires_review": True,
        "confirmed": False,
    }


def _is_cover_name(name: str) -> bool:
    return "cover" in name.lower()


def _is_auxiliary_name(name: str) -> bool:
    lower = name.lower()
    return (lower.startswith("resume-review") or lower.startswith("tailoring-")
            or lower.endswith(".json"))


def list_master_resumes(root=None) -> list[Path]:
    directory = profile_paths.resume_dir(root)
    if not directory.is_dir():
        return []
    found = []
    for path in sorted(directory.iterdir()):
        if not path.is_file() or path.suffix.lower() not in SUPPORTED_EXTENSIONS:
            continue
        if path.name.startswith(".") or _is_cover_name(path.name) or _is_auxiliary_name(path.name):
            continue
        found.append(path)
    # The resume referenced in user_preferences.md is current; list it first.
    try:
        prefs_path = profile_paths.user_preferences_path(root)
        if prefs_path.is_file():
            m = re.search(r"Current resume:\s*(.+)",
                          prefs_path.read_text(encoding="utf-8"))
            if m:
                wanted = Path(m.group(1).strip()).name
                found.sort(key=lambda p: 0 if p.name == wanted else 1)
    except Exception:
        pass
    return found


def _preserve_master_resume(source: Path, root=None) -> dict:
    resume_dir = profile_paths.resume_dir(root)
    existing = list_master_resumes(root)
    try:
        source_resolved = source.resolve()
    except OSError:
        source_resolved = source
    if existing:
        same = False
        for path in existing:
            try:
                if path.resolve() == source_resolved:
                    same = True
                    break
            except OSError:
                pass
        if same:
            return {"ok": True, "path": str(source_resolved), "created": False,
                    "preserved": True, "existing": True}
        return {
            "ok": False,
            "error": "existing master resume preserved; not overwritten",
            "preserved": True,
            "master_resume": str(existing[0]),
            "existing": True,
        }
    resume_dir.mkdir(parents=True, exist_ok=True)
    destination = resume_dir / source.name
    if destination.exists():
        return {"ok": False, "error": "existing master resume preserved; not overwritten",
                "preserved": True, "master_resume": str(destination)}
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="wb", dir=resume_dir,
                                         prefix=f".{source.name}.", suffix=".tmp",
                                         delete=False) as handle:
            temporary = Path(handle.name)
            with source.open("rb") as original:
                shutil.copyfileobj(original, handle)
        if destination.exists():
            return {"ok": False, "error": "existing master resume preserved; not overwritten",
                    "preserved": True, "master_resume": str(destination)}
        temporary.replace(destination)
        temporary = None
        return {"ok": True, "path": str(destination), "created": True, "preserved": True,
                "existing": False}
    finally:
        if temporary is not None and temporary.exists():
            temporary.unlink()


def _review_master_names(artifact: dict) -> set[str]:
    source = artifact.get("source_resume") if isinstance(artifact.get("source_resume"), dict) else {}
    names = set()
    for key in ("master_resume", "filename"):
        value = source.get(key)
        if isinstance(value, str) and value.strip():
            names.add(Path(value).name)
    return names


def _stage_pending_replacement(source: Path, artifact: dict, root=None) -> dict:
    """Replace the master file of an unconfirmed review; rollback data is returned."""
    resume_dir = profile_paths.resume_dir(root)
    existing = list_master_resumes(root)
    if len(existing) > 1:
        return {
            "ok": False,
            "error": "existing master resumes preserved; pending replacement is ambiguous",
            "preserved": True,
            "master_resume": str(existing[0]),
        }
    old_path = existing[0] if existing else None
    if old_path is not None:
        allowed = _review_master_names(artifact)
        if old_path.name not in allowed:
            return {
                "ok": False,
                "error": "existing master resume preserved; not overwritten",
                "preserved": True,
                "master_resume": str(old_path),
            }
    destination = resume_dir / source.name
    if destination.exists() and (old_path is None or destination != old_path):
        return {
            "ok": False,
            "error": "existing master resume preserved; not overwritten",
            "preserved": True,
            "master_resume": str(destination),
        }
    resume_dir.mkdir(parents=True, exist_ok=True)
    staged = None
    backup = None
    try:
        with tempfile.NamedTemporaryFile(mode="wb", dir=resume_dir,
                                         prefix=f".{source.name}.", suffix=".tmp",
                                         delete=False) as handle:
            staged = Path(handle.name)
            with source.open("rb") as original:
                shutil.copyfileobj(original, handle)
        if old_path is not None and old_path.exists():
            with tempfile.NamedTemporaryFile(dir=resume_dir, prefix=".pending-backup-",
                                             suffix=".tmp", delete=False) as handle:
                backup = Path(handle.name)
            old_path.replace(backup)
        staged.replace(destination)
        staged = None
        return {
            "ok": True,
            "path": str(destination),
            "created": old_path is None,
            "preserved": True,
            "replaced_pending": True,
            "previous_master": str(old_path) if old_path is not None else "",
            "backup": str(backup) if backup is not None else "",
            "destination": str(destination),
        }
    except OSError:
        if staged is not None and staged.exists():
            try:
                staged.unlink()
            except OSError:
                pass
        if backup is not None and backup.exists():
            if old_path is not None and not old_path.exists():
                try:
                    backup.replace(old_path)
                except OSError:
                    pass
            if backup.exists():
                try:
                    backup.unlink()
                except OSError:
                    pass
        return {
            "ok": False,
            "error": "could not replace pending resume; previous resume preserved",
            "preserved": True,
        }


def _rollback_pending_replacement(replacement: dict) -> None:
    destination = replacement.get("destination") or replacement.get("path")
    backup = replacement.get("backup")
    previous = replacement.get("previous_master")
    try:
        if destination and Path(destination).exists():
            Path(destination).unlink()
    except OSError:
        pass
    try:
        if backup and Path(backup).exists():
            if previous and not Path(previous).exists():
                Path(backup).replace(Path(previous))
            else:
                Path(backup).unlink()
    except OSError:
        pass


def _finalize_pending_replacement(replacement: dict) -> None:
    backup = replacement.get("backup")
    if backup:
        try:
            path = Path(backup)
            if path.exists():
                path.unlink()
        except OSError:
            pass


def create_review_artifact(path, root=None) -> dict:
    """Preserve the original resume and write a structured review artifact; not profile data.

    An unconfirmed pending upload may be safely replaced by a newer upload. A confirmed master
    resume is never overwritten; a separate explicit replacement process is required.
    """
    artifact_path = profile_paths.resume_review_artifact(root)
    existing = storage.read_json(artifact_path, default=None)
    if isinstance(existing, dict) and existing.get("confirmed") is True:
        return {
            "ok": False,
            "error": "a confirmed resume review already exists; master resume preserved; "
                     "a separate explicit replacement process is required",
            "artifact": str(artifact_path),
            "confirmed": True,
        }
    source = Path(path)
    extraction = extract_resume(source, root=root)
    if not extraction.get("ok"):
        return extraction
    pending_upload = (
        isinstance(existing, dict)
        and existing.get("confirmed") is not True
        and isinstance(existing.get("extracted"), dict)
    )
    if pending_upload:
        preserved = _stage_pending_replacement(source, existing, root)
    else:
        preserved = _preserve_master_resume(source, root)
    if not preserved.get("ok"):
        return preserved
    digest = hashlib.sha256(source.read_bytes()).hexdigest()
    artifact = {
        "schema_version": 1,
        "status": "needs_review",
        "confirmed": False,
        "created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "source_resume": {
            "filename": source.name,
            "format": extraction["format"],
            "sha256": digest,
            "master_resume": preserved["path"],
        },
        "extracted": extraction["extracted"],
        "not_inferred": list(NOT_INFERRED),
        "instructions": (
            "Review the extracted fields, edit this artifact if needed, then run "
            "onboarding confirm-resume --approve to save them to profile.json."
        ),
    }
    try:
        storage.write_json(artifact_path, artifact)
    except OSError:
        if preserved.get("replaced_pending"):
            _rollback_pending_replacement(preserved)
        elif preserved.get("created") and preserved.get("path"):
            try:
                Path(preserved["path"]).unlink()
            except OSError:
                pass
        return {
            "ok": False,
            "error": "could not save resume review artifact; previous resume preserved",
            "preserved": True,
        }
    replaced_pending = bool(preserved.get("replaced_pending"))
    if replaced_pending:
        _finalize_pending_replacement(preserved)
    return {
        "ok": True,
        "artifact": str(artifact_path),
        "master_resume": preserved["path"],
        "master_resume_created": preserved.get("created", False),
        "requires_review": True,
        "confirmed": False,
        "review_required": True,
        "replaced_pending": replaced_pending,
        "extracted": extraction["extracted"],
    }


def load_review_artifact(root=None) -> dict | None:
    artifact = storage.read_json(profile_paths.resume_review_artifact(root), default=None)
    return artifact if isinstance(artifact, dict) else None


_REVIEW_IDENTITY_FIELDS = (
    "legal_name", "email", "phone", "location", "linkedin", "portfolio",
)
_REVIEW_LIST_FIELDS = ("education", "skills", "projects", "certifications")
_REVIEW_EXTRA_LISTS = ("employers", "job_titles", "employment_dates",
                       "professional_experience")
_ALLOWED_REVIEW_KEYS = {
    "identity", "experience", "missing_sections", *_REVIEW_LIST_FIELDS,
    *_REVIEW_EXTRA_LISTS, "review_flags", "unassigned_experience",
}
_REVIEW_EXPERIENCE_KNOWN = {"title", "employer", "dates", "details", "projects"}
_REVIEW_PROJECT_KNOWN = {"name", "dates", "details"}


def _clean_review_details(value, field_name: str):
    if value is None:
        return []
    if isinstance(value, str):
        return [line.strip() for line in value.splitlines() if line.strip()]
    if not isinstance(value, list) or any(not isinstance(line, str) for line in value):
        return None
    return [line.strip() for line in value if line.strip()]


def _clean_review_experience(value):
    if not isinstance(value, list):
        return None, "experience must be a list"
    entries = []
    for index, item in enumerate(value):
        if isinstance(item, str):
            entries.append({"title": item.strip(), "employer": "", "dates": "",
                            "details": []})
            continue
        if not isinstance(item, dict):
            return None, f"experience[{index}] must be an object or string"
        entry = {key: copy.deepcopy(val) for key, val in item.items()
                 if key not in _REVIEW_EXPERIENCE_KNOWN}
        for field in ("title", "employer", "dates"):
            field_value = item.get(field, "")
            if field_value is None:
                field_value = ""
            if not isinstance(field_value, str):
                return None, f"experience[{index}].{field} must be a string"
            entry[field] = field_value.strip()
        details = _clean_review_details(item.get("details"), f"experience[{index}].details")
        if details is None:
            return None, f"experience[{index}].details must be a list"
        entry["details"] = details
        if "projects" in item:
            raw_projects = item.get("projects")
            if raw_projects is None:
                raw_projects = []
            if not isinstance(raw_projects, list):
                return None, f"experience[{index}].projects must be a list"
            projects = []
            for project_index, project in enumerate(raw_projects):
                if not isinstance(project, dict):
                    return None, (f"experience[{index}].projects[{project_index}] "
                                  "must be an object")
                cleaned_project = {key: copy.deepcopy(val) for key, val in project.items()
                                   if key not in _REVIEW_PROJECT_KNOWN}
                for field in ("name", "dates"):
                    field_value = project.get(field, "")
                    if field_value is None:
                        field_value = ""
                    if not isinstance(field_value, str):
                        return None, (f"experience[{index}].projects[{project_index}].{field} "
                                      "must be a string")
                    cleaned_project[field] = field_value.strip()
                project_details = _clean_review_details(
                    project.get("details"),
                    f"experience[{index}].projects[{project_index}].details",
                )
                if project_details is None:
                    return None, (f"experience[{index}].projects[{project_index}].details "
                                  "must be a list")
                cleaned_project["details"] = project_details
                projects.append(cleaned_project)
            entry["projects"] = projects
        entries.append(entry)
    return entries, ""


def update_review_artifact(extracted: dict, root=None) -> dict:
    """Validate and update the unconfirmed resume review draft; never confirms or invents data."""
    if not isinstance(extracted, dict):
        return {"ok": False, "error": "extracted review data must be an object"}
    unknown = sorted(set(extracted) - _ALLOWED_REVIEW_KEYS)
    if unknown:
        return {"ok": False, "error": "unexpected review fields: " + ", ".join(unknown)}
    forbidden = privacy.find_forbidden_keys(extracted)
    if forbidden:
        return {"ok": False,
                "error": "forbidden sensitive identifier fields: " + ", ".join(forbidden)}
    artifact_path = profile_paths.resume_review_artifact(root)
    artifact = storage.read_json(artifact_path, default=None)
    if not isinstance(artifact, dict) or not isinstance(artifact.get("extracted"), dict):
        return {"ok": False, "error": "no resume review artifact found"}
    if artifact.get("confirmed") is True:
        return {"ok": False, "error": "confirmed resume review cannot be edited"}
    identity = extracted.get("identity", {})
    if identity is None:
        identity = {}
    if not isinstance(identity, dict):
        return {"ok": False, "error": "identity must be an object"}
    extra_identity = sorted(set(identity) - set(_REVIEW_IDENTITY_FIELDS + (
        "address", "website",
    )))
    if extra_identity:
        return {"ok": False,
                "error": "unexpected identity fields: " + ", ".join(extra_identity)}
    cleaned = {"identity": {}}
    for field in _REVIEW_IDENTITY_FIELDS:
        value = identity.get(field, "")
        if value is None:
            value = ""
        if not isinstance(value, str):
            return {"ok": False, "error": f"identity.{field} must be a string"}
        cleaned["identity"][field] = value.strip()
    experience, error = _clean_review_experience(extracted.get("experience", []))
    if experience is None:
        return {"ok": False, "error": error}
    cleaned["experience"] = experience
    for section in _REVIEW_LIST_FIELDS:
        value = extracted.get(section, [])
        if value is None:
            value = []
        if not isinstance(value, list):
            return {"ok": False, "error": f"{section} must be a list"}
        if any(not isinstance(item, str) for item in value):
            return {"ok": False, "error": f"{section} entries must be strings"}
        cleaned[section] = [item.strip() for item in value if item.strip()]
    # Derived review arrays are always recomputed from authoritative structured experience.
    cleaned.update(experience_model.derive_experience_arrays(cleaned["experience"]))
    for key in ("review_flags", "unassigned_experience"):
        if key in extracted:
            value = extracted.get(key)
            if value is None:
                value = []
            if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
                return {"ok": False, "error": f"{key} must be a list of strings"}
            cleaned[key] = [item.strip() for item in value if item.strip()]
        elif isinstance(artifact.get("extracted", {}).get(key), list):
            cleaned[key] = list(artifact["extracted"][key])
    if "missing_sections" in extracted:
        missing = extracted["missing_sections"]
        if not isinstance(missing, list) or any(not isinstance(item, str) for item in missing):
            return {"ok": False, "error": "missing_sections must be a list of strings"}
        cleaned["missing_sections"] = [item.strip() for item in missing if item.strip()]
    artifact = dict(artifact)
    artifact["extracted"] = cleaned
    artifact["status"] = "needs_review"
    artifact["confirmed"] = False
    artifact["updated_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
    storage.write_json(artifact_path, artifact)
    return {"ok": True, "status": "needs_review", "confirmed": False,
            "extracted": cleaned, "updated_at": artifact["updated_at"]}


def confirm_review(root=None, approve: bool = False, review_path=None) -> dict:
    """Persist reviewed resume fields only after explicit approval."""
    path = Path(review_path) if review_path is not None else profile_paths.resume_review_artifact(root)
    if not path.is_file():
        return {"ok": False, "confirmed": False,
                "error": "no resume review artifact found; run onboarding resume <path> first"}
    artifact = storage.read_json(path, default=None)
    if not isinstance(artifact, dict) or not isinstance(artifact.get("extracted"), dict):
        return {"ok": False, "confirmed": False, "error": "resume review artifact is unreadable"}
    if artifact.get("confirmed") is True:
        return {"ok": True, "confirmed": True, "already_confirmed": True, "artifact": str(path)}
    if not approve:
        return {
            "ok": False,
            "confirmed": False,
            "artifact": str(path),
            "error": "explicit approval required: review the artifact, then run with --approve",
        }
    redaction_root = _redaction_root(root)
    extracted = artifact["extracted"]
    if not profile_service.profile_exists(root):
        profile_paths.resume_dir(root).mkdir(parents=True, exist_ok=True)
        storage.write_json(profile_paths.profile_json(root),
                           profile_service.empty_profile())
    current = profile_service.load_profile(root, default=None)
    if not isinstance(current, dict):
        return {"ok": False, "confirmed": False,
                "error": "existing profile.json is unreadable; left untouched"}
    validation = profile_service.validate_profile(current)
    if not validation["valid"]:
        return {"ok": False, "confirmed": False,
                "error": "existing profile.json is invalid; left untouched",
                "errors": validation["errors"]}
    updated = dict(current)
    extracted_identity = extracted.get("identity") if isinstance(extracted.get("identity"), dict) \
        else {}
    identity = dict(current.get("identity")) if isinstance(current.get("identity"), dict) else {}
    for field in ("legal_name", "email", "phone", "location", "linkedin", "portfolio"):
        value = extracted_identity.get(field)
        if isinstance(value, str) and value.strip():
            identity[field] = value.strip()
    if identity:
        updated["identity"] = identity
    saved_sections = []
    for section in ("education", "experience", "skills", "projects", "certifications"):
        value = extracted.get(section)
        if isinstance(value, list) and value:
            updated[section] = value
            saved_sections.append(section)
    if identity:
        saved_sections.insert(0, "identity")
    # Sensitive eligibility/preferences are never written from resume extraction.
    for key in ("work_authorization", "preferences"):
        if key in current:
            updated[key] = current[key]
    saved = profile_service.save_profile(updated, root)
    if not saved["ok"]:
        return {"ok": False, "confirmed": False,
                "error": privacy.redact_text(str(saved.get("error") or ""),
                                             root=_redaction_root(root)),
                "errors": saved.get("errors", [])}
    artifact = dict(artifact)
    artifact["status"] = "confirmed"
    artifact["confirmed"] = True
    artifact["confirmed_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
    storage.write_json(path, artifact)
    return {
        "ok": True,
        "confirmed": True,
        "profile_path": saved["path"],
        "artifact": str(path),
        "saved_sections": saved_sections,
    }


def resume_status(root=None) -> dict:
    resumes = list_master_resumes(root)
    artifact_path = profile_paths.resume_review_artifact(root)
    artifact = storage.read_json(artifact_path, default=None)
    artifact_dict = artifact if isinstance(artifact, dict) else {}
    review_present = bool(isinstance(artifact_dict.get("extracted"), dict))
    review_confirmed = artifact_dict.get("confirmed") is True
    source = artifact_dict.get("source_resume") if isinstance(
        artifact_dict.get("source_resume"), dict) else {}
    review_filename = str(source.get("filename") or "")
    unconfirmed = bool(
        review_present
        and artifact_dict.get("confirmed") is not True
    )
    shared = {
        "review_present": review_present,
        "review_confirmed": review_confirmed,
        "review_filename": review_filename,
        "can_replace_pending_resume": bool(unconfirmed and len(resumes) <= 1),
    }
    if not resumes:
        return {
            "status": "Missing",
            "present": False,
            "valid": True,
            "master_resume_count": 0,
            "unconfirmed_review": unconfirmed,
            "review_pending": unconfirmed,
            **shared,
            "message": "no master resume yet; add one with onboarding resume <path>",
        }
    if unconfirmed:
        return {
            "status": "Needs review",
            "present": True,
            "valid": True,
            "master_resume_count": len(resumes),
            "unconfirmed_review": True,
            "review_pending": True,
            **shared,
            "message": "resume review artifact is not confirmed yet",
        }
    return {
        "status": "Ready",
        "present": True,
        "valid": True,
        "master_resume_count": len(resumes),
        "unconfirmed_review": False,
        "review_pending": False,
        **shared,
    }
