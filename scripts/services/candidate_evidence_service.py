"""Build verified candidate evidence from the confirmed profile and approved answers.

The builder never reads the resume-review artifact (unconfirmed extraction), legacy data, or
unapproved Answer Bank content. It treats missing information as missing evidence, not as proof
that the candidate lacks a skill.
"""
from __future__ import annotations

import hashlib
import re
import sys
from pathlib import Path

_RUNTIME = Path(__file__).resolve().parents[1] / "runtime"
if str(_RUNTIME) not in sys.path:
    sys.path.insert(0, str(_RUNTIME))
import profile_paths  # noqa: E402

from . import answer_bank_service, experience_model, jd_analysis_service, profile_service, storage  # noqa: E402
from .jd_analysis_service import DOMAIN_TERMS, TECH_TERMS, terms_in  # noqa: E402

SCHEMA_VERSION = 1


def _string_list(value) -> list[str]:
    if not isinstance(value, list):
        return []
    return [str(item).strip() for item in value if str(item).strip()]


_SKILL_LABEL_RE = re.compile(r"^([A-Za-z][A-Za-z\s&\-\u2013\u2014/]{1,48}?):\s+(.+)$")


def parse_skill_groups(skills) -> list:
    """Reconstruct ordered [label, items] skill groups from flattened fragments.

    Confirmed profiles store the master Core Skills section as a flat fragment
    list where each category label is attached to its first item
    ("Validation tools: CANoe", then following fragments until the next
    label). Grouping by those labels preserves the full master inventory
    and category order without inventing or dropping entries.
    """
    groups: list = []
    current = None
    for raw in skills or []:
        fragment = str(raw or "").strip()
        if not fragment:
            continue
        match = _SKILL_LABEL_RE.match(fragment)
        label = match.group(1).strip() if match else ""
        if match and 1 <= len(label.split()) <= 5 and not any(ch.isdigit() for ch in label):
            current = [label, []]
            groups.append(current)
            first = match.group(2).strip(" ,;")
            if first:
                current[1].append(first)
            continue
        if current is None:
            current = ["Skills", []]
            groups.append(current)
        current[1].append(fragment.strip(" ,;"))
    return [[label, items] for label, items in groups if items]


def extract_professional_summary(text: str) -> str:
    """Extract the Professional Summary section from confirmed resume text."""
    if not text:
        return ""
    match = re.search(r"professional\s+summary", text, re.I)
    if not match:
        return ""
    rest = text[match.end():]
    end = re.search(
        r"\b(core\s+skills|technical\s+skills|professional\s+experience|key\s+projects)\b",
        rest, re.I,
    )
    section = rest[:end.start()] if end else rest
    return " ".join(section.split()).strip(" -:|")


def _experience_text(profile: dict) -> str:
    pieces = []
    flattened = experience_model.flatten_experience_text(profile.get("experience"))
    if flattened:
        pieces.append(flattened)
    for key in ("projects", "education", "certifications", "skills"):
        value = profile.get(key)
        if isinstance(value, list):
            for item in value:
                if isinstance(item, dict):
                    for field in ("name", "title", "meta", "description", "desc"):
                        nested = item.get(field)
                        if isinstance(nested, str) and nested.strip():
                            pieces.append(nested.strip())
                    nested_details = item.get("details")
                    if isinstance(nested_details, str) and nested_details.strip():
                        pieces.append(nested_details.strip())
                    elif isinstance(nested_details, list):
                        pieces.extend(str(detail).strip() for detail in nested_details
                                      if str(detail).strip())
                else:
                    text = str(item).strip()
                    if text:
                        pieces.append(text)
        elif isinstance(value, str) and value.strip():
            pieces.append(value.strip())
    return "\n".join(pieces)


def _confirmed_master_resume_text(root=None) -> str:
    """Text of the confirmed master resume PDF, or "" when not confirmed.

    Fails closed: the review artifact must be confirmed, the preserved master
    file must exist, and its SHA-256 must match the reviewed source when one
    was recorded. Unconfirmed review artifacts are never read for content.
    """
    artifact = storage.read_json(profile_paths.resume_review_artifact(root), default=None)
    if not isinstance(artifact, dict) or artifact.get("confirmed") is not True:
        return ""
    source = artifact.get("source_resume") if isinstance(artifact.get("source_resume"), dict) else {}
    candidates = []
    master_value = str(source.get("master_resume") or "").strip()
    if master_value:
        candidates.append(Path(master_value))
    filename = str(source.get("filename") or "").strip()
    if filename:
        candidates.append(profile_paths.resume_dir(root) / Path(filename).name)
    candidates.extend(sorted(profile_paths.resume_dir(root).glob("*.pdf")))
    path = next((candidate for candidate in candidates if candidate.is_file()), None)
    if path is None:
        return ""
    expected_sha = str(source.get("sha256") or "").strip().lower()
    if expected_sha:
        try:
            actual_sha = hashlib.sha256(path.read_bytes()).hexdigest()
        except OSError:
            return ""
        if actual_sha != expected_sha:
            return ""
    try:
        try:
            from pypdf import PdfReader
        except ImportError:  # pragma: no cover - dependency present in venv
            from PyPDF2 import PdfReader  # type: ignore
        reader = PdfReader(str(path))
        pages = [page.extract_text() or "" for page in list(reader.pages)[:12]]
    except Exception:
        return ""
    return "\n".join(pages)[:300000]


def _profile_is_usable(profile: dict) -> bool:
    if not isinstance(profile, dict):
        return False
    if experience_model.normalize_experience_records(profile.get("experience")):
        return True
    raw_experience = profile.get("experience")
    if isinstance(raw_experience, str) and raw_experience.strip():
        return True
    for key in ("skills", "projects", "education", "certifications"):
        value = profile.get(key)
        if isinstance(value, list) and any(str(item).strip() for item in value):
            return True
    return False


def build_candidate_evidence(profile: dict | None, *, resume_text: str = "",
                               approved_answers=None, root=None) -> dict:
    """Return structured candidate evidence from confirmed profile/approved answers."""
    if not isinstance(profile, dict):
        profile = {}
    approved_answers = approved_answers or []
    answer_values = []
    for answer in approved_answers:
        if isinstance(answer, dict):
            value = answer.get("answer")
        else:
            value = answer
        if isinstance(value, str) and value.strip():
            answer_values.append(value.strip())

    text_parts = [_experience_text(profile)]
    if resume_text and str(resume_text).strip():
        text_parts.append(str(resume_text))
    if answer_values:
        text_parts.append("\n".join(answer_values))
    text = "\n".join(part for part in text_parts if part)
    professional_summary = extract_professional_summary(str(resume_text or ""))
    skills = _string_list(profile.get("skills"))
    education = _string_list(profile.get("education"))
    projects = _string_list(profile.get("projects"))
    certifications = _string_list(profile.get("certifications"))
    experience = experience_model.copy_experience_records(profile.get("experience"))
    titles = [entry["title"] for entry in experience if entry.get("title")]
    employers = [entry["employer"] for entry in experience if entry.get("employer")]
    titles = list(dict.fromkeys(titles))
    employers = list(dict.fromkeys(employers))
    found_terms = terms_in(text, TECH_TERMS)
    domain_found = terms_in(text, DOMAIN_TERMS)
    tokens = set(re.findall(r"[a-z][a-z0-9+#/.\-]{2,}", text.lower()))
    warnings = []
    if not profile:
        warnings.append("confirmed profile is missing or empty")
    elif not _profile_is_usable(profile):
        warnings.append("confirmed profile has no usable professional evidence")
    if approved_answers:
        warnings.append("approved answer-bank content included as supporting evidence")
    if not resume_text:
        warnings.append("no confirmed master-resume text supplied; profile sections only")
    years = _explicit_years(profile)
    if years is None:
        warnings.append("no explicit total years of experience in the confirmed profile")
    return {
        "schema_version": SCHEMA_VERSION,
        "ok": bool(profile) and _profile_is_usable(profile),
        "usable": bool(profile) and _profile_is_usable(profile),
        "text": text,
        "normalized_text": " ".join(text.lower().split()),
        "terms": found_terms,
        "domain_terms": domain_found,
        "tokens": sorted(tokens),
        "skills": skills,
        "skill_groups": parse_skill_groups(skills),
        "professional_summary": professional_summary,
        "titles": titles,
        "employers": employers,
        "education": education,
        "certifications": certifications,
        "projects": projects,
        "experience": experience,
        "experience_years": years,
        "approved_answer_count": len(answer_values),
        "sources": {
            "profile": bool(profile),
            "resume_text": bool(resume_text and str(resume_text).strip()),
            "approved_answers": len(answer_values),
        },
        "warnings": warnings,
    }


def _explicit_years(profile: dict):
    for key in ("years_experience", "total_experience_years", "experience_years"):
        value = profile.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return float(value)
    return None


def load_candidate_evidence(root=None, resume_text: str = "",
                            include_approved_answers: bool = True) -> dict:
    """Load a candidate from the resolved profile; unconfirmed review artifacts are ignored."""
    read = profile_service.read_profile(root)
    if not read["exists"]:
        result = build_candidate_evidence({}, resume_text=resume_text, root=root)
        result["warnings"].append("run onboarding init and confirm profile details first")
        return result
    if not read["valid"]:
        result = build_candidate_evidence({}, resume_text=resume_text, root=root)
        result["warnings"].append("profile.json is invalid; matching uses no unverified data")
        return result
    approved = []
    if include_approved_answers:
        approved = answer_bank_service.list_answers(root=root, status="approved",
                                                    include_answers=True)
    if not resume_text:
        resume_text = _confirmed_master_resume_text(root)
    return build_candidate_evidence(read["profile"], resume_text=resume_text,
                                    approved_answers=approved, root=root)
