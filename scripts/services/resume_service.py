"""Resume extraction and review-before-save onboarding services.

Extraction is pure: it reads the source resume and returns structured fields without touching
profile.json. ``create_review_artifact`` preserves the original master resume and writes a
review artifact; only an explicit ``confirm_review(..., approve=True)`` merges extracted fields
into profile.json. Sensitive eligibility fields are never inferred.
"""
from __future__ import annotations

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
from . import privacy, profile_service, storage  # noqa: E402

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
_DATE_RANGE_RE = re.compile(
    r"((?:(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\.?\s*)?"
    r"(?:19|20)\d{2})\s*(?:-|–|—|to)\s*"
    r"((?:(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Sept|Oct|Nov|Dec)[a-z]*\.?\s*)?"
    r"(?:19|20)\d{2}|Present|Current|Now)",
    re.IGNORECASE,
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


def _split_sections(lines: list[str]):
    sections = {"header": []}
    current = "header"
    for line in lines:
        cleaned = _clean_line(line)
        if not cleaned:
            if sections[current]:
                sections[current].append("")
            continue
        key = _heading_key(cleaned)
        if key:
            current = key
            sections.setdefault(current, [])
            continue
        sections.setdefault(current, []).append(cleaned)
    return {key: [line for line in value if line] for key, value in sections.items()}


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


def _parse_experience(lines: list[str]) -> list[dict]:
    blocks: list[list[str]] = []
    current: list[str] = []
    for raw in lines:
        cleaned = _clean_line(raw)
        if not cleaned:
            if current:
                blocks.append(current)
                current = []
            continue
        if current and _DATE_RANGE_RE.search(cleaned) and _DATE_RANGE_RE.search(" ".join(current)) \
                and len(current) >= 2:
            blocks.append(current)
            current = []
        current.append(cleaned)
    if current:
        blocks.append(current)

    entries = []
    for block in blocks:
        if not block:
            continue
        dates = ""
        date_index = None
        for index, line in enumerate(block):
            match = _DATE_RANGE_RE.search(line)
            if match:
                dates = match.group(0).strip()
                date_index = index
                break
        title = ""
        employer = ""
        detail_lines = []
        for index, line in enumerate(block):
            if index == date_index:
                remainder = _DATE_RANGE_RE.sub("", line)
                remainder = remainder.strip(" |–—-,")
                if not remainder:
                    continue
                line = remainder
            if " at " in line.lower():
                left, right = re.split(r"\bat\b", line, maxsplit=1, flags=re.IGNORECASE)
                if not title:
                    title = left.strip(" |–—-,")
                if not employer:
                    employer = right.strip(" |–—-,")
                continue
            parts = [part.strip() for part in re.split(r"\s*[|–—]\s*|\s+-\s+", line)
                     if part.strip()]
            parts = [part for part in parts if not _DATE_RANGE_RE.fullmatch(part)]
            if parts and len(parts) >= 2 and not detail_lines:
                text_joined = " | ".join(parts)
                if _TITLE_WORDS.search(text_joined) or _COMPANY_WORDS.search(text_joined):
                    title_part = next((p for p in parts if _TITLE_WORDS.search(p)), parts[0])
                    other = next((p for p in parts if p != title_part), "")
                    if not title:
                        title = title_part.strip(" ,")
                    if not employer and other:
                        employer = other.strip(" ,")
                    continue
            if not detail_lines and (index <= 1 or not _looks_like_section_item(line)):
                if not title and _TITLE_WORDS.search(line):
                    title = line.strip(" ,")
                    continue
                if not employer and (_COMPANY_WORDS.search(line) or (title and len(line) <= 80)):
                    employer = line.strip(" ,")
                    continue
            detail_lines.append(line)
        if not title and not employer and not detail_lines:
            continue
        entries.append({"title": title, "employer": employer, "dates": dates,
                        "details": detail_lines})
    return entries


def parse_resume_text(text: str) -> dict:
    """Conservatively extract resume content. Missing fields stay empty; nothing is invented."""
    lines = [line.rstrip() for line in str(text or "").replace("\r\n", "\n").splitlines()]
    sections = _split_sections(lines)
    header = sections.get("header", [])
    identity = _extract_identity(header)
    skills = _split_list(sections.get("skills", []))
    education = _line_items(sections.get("education", []))
    projects = _line_items(sections.get("projects", []))
    certifications = _line_items(sections.get("certifications", []))
    experience = _parse_experience(sections.get("experience", []))
    employers = []
    titles = []
    dates = []
    for entry in experience:
        if entry.get("employer") and entry["employer"] not in employers:
            employers.append(entry["employer"])
        if entry.get("title") and entry["title"] not in titles:
            titles.append(entry["title"])
        if entry.get("dates") and entry["dates"] not in dates:
            dates.append(entry["dates"])
    professional_experience = [
        " | ".join(part for part in (entry.get("title"), entry.get("employer"),
                                     entry.get("dates")) if part)
        for entry in experience
    ]
    missing_sections = [key for key in ("skills", "experience", "education", "projects",
                                        "certifications")
                        if not sections.get(key)]
    return {
        "identity": identity,
        "education": education,
        "experience": experience,
        "employers": employers,
        "job_titles": titles,
        "employment_dates": dates,
        "skills": skills,
        "projects": projects,
        "certifications": certifications,
        "professional_experience": professional_experience,
        "missing_sections": missing_sections,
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
    *_REVIEW_EXTRA_LISTS,
}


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
    for section in _REVIEW_LIST_FIELDS + _REVIEW_EXTRA_LISTS:
        value = extracted.get(section, [])
        if value is None:
            value = []
        if not isinstance(value, list):
            return {"ok": False, "error": f"{section} must be a list"}
        if section == "experience":
            entries = []
            for index, item in enumerate(value):
                if isinstance(item, str):
                    entries.append({"title": item.strip(), "employer": "", "dates": "",
                                    "details": []})
                    continue
                if not isinstance(item, dict):
                    return {"ok": False,
                            "error": f"experience[{index}] must be an object or string"}
                unknown_entry = sorted(set(item) - {"title", "employer", "dates", "details"})
                if unknown_entry:
                    return {"ok": False, "error": "unexpected experience fields: " +
                                                  ", ".join(unknown_entry)}
                details = item.get("details") or []
                if isinstance(details, str):
                    details = [line.strip() for line in details.splitlines() if line.strip()]
                if not isinstance(details, list) or any(
                        not isinstance(line, str) for line in details):
                    return {"ok": False,
                            "error": f"experience[{index}].details must be a list"}
                entries.append({
                    "title": str(item.get("title") or "").strip(),
                    "employer": str(item.get("employer") or "").strip(),
                    "dates": str(item.get("dates") or "").strip(),
                    "details": [line.strip() for line in details if line.strip()],
                })
            cleaned[section] = entries
        else:
            if any(not isinstance(item, str) for item in value):
                return {"ok": False, "error": f"{section} entries must be strings"}
            cleaned[section] = [item.strip() for item in value if item.strip()]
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
        init = profile_service.initialize_profile(root)
        if not init["ok"]:
            return privacy.redact_sensitive(init, root=redaction_root)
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
