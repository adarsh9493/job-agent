"""Canonical employment/project experience helpers shared by services and generators.

Schema version 1 profiles keep the legacy flat shape (string entries or dicts with
``title``/``employer``/``dates``/``details``) and may optionally add a ``projects`` list:
each project has ``name``, ``dates``, and ``details``. Unknown optional metadata is preserved
by callers that edit raw records; normalization helpers here are read-only and tolerate missing
or malformed optional fields without inventing values.
"""
from __future__ import annotations

import copy
import re

EXPERIENCE_FIELDS = ("title", "employer", "dates", "details", "projects")
PROJECT_FIELDS = ("name", "dates", "details")


def _clean_text(value) -> str:
    return value.strip() if isinstance(value, str) else ""


_BULLET_MARKER_RE = re.compile(r"^\s*[•·●▪◦\-*–—]\s+")
_TERMINAL_RE = re.compile(r"""[.!?]["')\]]*\s*$""")


def _logical_bullets(fragments) -> list[str]:
    """Join wrapped line fragments back into complete logical bullets.

    Confirmed profile details store one logical bullet as marker-started
    first lines plus wrapped continuation fragments. When the list uses
    bullet markers, every markerless fragment continues the current bullet
    (even when it starts with an acronym/proper noun such as "ECU/..." or
    "Magna,..."). In markerless lists (synthetic/legacy units), a
    lowercase-start fragment continues the current bullet and an
    uppercase-start fragment begins a new one. Bullet markers are stripped
    because HTML rendering supplies its own markers.
    """
    cleaned_fragments = [str(raw or "").strip() for raw in fragments]
    cleaned_fragments = [fragment for fragment in cleaned_fragments if fragment]
    uses_markers = any(_BULLET_MARKER_RE.match(fragment) for fragment in cleaned_fragments)
    bullets: list[str] = []
    for fragment in cleaned_fragments:
        has_marker = bool(_BULLET_MARKER_RE.match(fragment))
        text = _BULLET_MARKER_RE.sub("", fragment, count=1).strip()
        if not text:
            continue
        starts_sentence = bool(text[:1].isupper() or text[:1].isdigit()
                               or text[:1] in "\"'(")
        if bullets and not has_marker and (uses_markers or not starts_sentence):
            previous = bullets[-1]
            if uses_markers and _TERMINAL_RE.search(previous):
                bullets.append(text)
                continue
            if previous.endswith("-") and text[:1].islower():
                bullets[-1] = previous + text
            else:
                bullets[-1] = previous + " " + text
            continue
        bullets.append(text)
    return [bullet for bullet in bullets if bullet]


def normalize_details(value) -> list[str]:
    if isinstance(value, str):
        return _logical_bullets(value.splitlines())
    if isinstance(value, list):
        fragments = []
        for item in value:
            if isinstance(item, str) and item.strip():
                fragments.extend(item.splitlines())
        return _logical_bullets(fragments)
    return []


def normalize_project(project) -> dict | None:
    """Return a safe project dict or None for malformed/non-object entries."""
    if isinstance(project, str):
        name = project.strip()
        return {"name": name, "dates": "", "details": []} if name else None
    if not isinstance(project, dict):
        return None
    return {
        "name": _clean_text(project.get("name")),
        "dates": _clean_text(project.get("dates")),
        "details": normalize_details(project.get("details")),
    }


def normalize_experience_entry(entry) -> dict | None:
    """Return one read-only normalized experience record (with projects list)."""
    if isinstance(entry, str):
        title = entry.strip()
        if not title:
            return None
        return {"title": title, "employer": "", "dates": "", "details": [], "projects": []}
    if not isinstance(entry, dict):
        return None
    projects = []
    raw_projects = entry.get("projects")
    if isinstance(raw_projects, list):
        for project in raw_projects:
            normalized = normalize_project(project)
            if normalized is not None:
                projects.append(normalized)
    return {
        "title": _clean_text(entry.get("title")),
        "employer": _clean_text(entry.get("employer")),
        "dates": _clean_text(entry.get("dates")),
        "details": normalize_details(entry.get("details")),
        "projects": projects,
    }


def normalize_experience_records(experience) -> list[dict]:
    if not isinstance(experience, list):
        return []
    records = []
    for entry in experience:
        normalized = normalize_experience_entry(entry)
        if normalized is None:
            continue
        # Drop completely empty records so malformed optional data never becomes a phantom role.
        if not (normalized["title"] or normalized["employer"] or normalized["dates"]
                or normalized["details"] or normalized["projects"]):
            continue
        records.append(normalized)
    return records


def experience_has_structured_projects(experience) -> bool:
    return any(record.get("projects") for record in normalize_experience_records(experience))


def flatten_experience_text(experience) -> str:
    """Flatten role- and project-level content once each (no duplicated details)."""
    if isinstance(experience, str):
        return experience.strip()
    pieces = []
    for record in normalize_experience_records(experience):
        for field in ("title", "employer", "dates"):
            value = record.get(field)
            if value:
                pieces.append(value)
        pieces.extend(record.get("details", []))
        for project in record.get("projects", []):
            for field in ("name", "dates"):
                value = project.get(field)
                if value:
                    pieces.append(value)
            pieces.extend(project.get("details", []))
    return "\n".join(pieces)


def derive_experience_arrays(experience) -> dict:
    """Derive flat review summaries from authoritative roles; never include project dates as jobs."""
    employers = []
    titles = []
    dates = []
    professional = []
    for record in normalize_experience_records(experience):
        employer = record.get("employer", "")
        title = record.get("title", "")
        date = record.get("dates", "")
        if employer and employer not in employers:
            employers.append(employer)
        if title and title not in titles:
            titles.append(title)
        if date and date not in dates:
            dates.append(date)
        line = " | ".join(part for part in (title, employer, date) if part)
        if line:
            professional.append(line)
    return {
        "employers": employers,
        "job_titles": titles,
        "employment_dates": dates,
        "professional_experience": professional,
    }


def validate_experience_list(experience, *, path: str = "experience") -> list[str]:
    """Validate known optional experience/project fields while allowing unknown metadata."""
    errors: list[str] = []
    if not isinstance(experience, list):
        return [f"{path} must be a list"]
    for index, entry in enumerate(experience):
        prefix = f"{path}[{index}]"
        if isinstance(entry, str):
            continue
        if not isinstance(entry, dict):
            errors.append(f"{prefix} must be an object or string")
            continue
        for field in ("title", "employer", "dates"):
            if field in entry and entry[field] is not None and not isinstance(entry[field], str):
                errors.append(f"{prefix}.{field} must be a string")
        details = entry.get("details")
        if details is not None:
            if isinstance(details, str):
                pass
            elif not isinstance(details, list):
                errors.append(f"{prefix}.details must be a list of strings")
            elif any(not isinstance(item, str) for item in details):
                errors.append(f"{prefix}.details must contain only strings")
        projects = entry.get("projects")
        if projects is None:
            continue
        if not isinstance(projects, list):
            errors.append(f"{prefix}.projects must be a list")
            continue
        for project_index, project in enumerate(projects):
            project_prefix = f"{prefix}.projects[{project_index}]"
            if isinstance(project, str):
                continue
            if not isinstance(project, dict):
                errors.append(f"{project_prefix} must be an object")
                continue
            for field in ("name", "dates"):
                if field in project and project[field] is not None and not isinstance(
                        project[field], str):
                    errors.append(f"{project_prefix}.{field} must be a string")
            project_details = project.get("details")
            if project_details is not None:
                if isinstance(project_details, str):
                    pass
                elif not isinstance(project_details, list):
                    errors.append(f"{project_prefix}.details must be a list of strings")
                elif any(not isinstance(item, str) for item in project_details):
                    errors.append(f"{project_prefix}.details must contain only strings")
    return errors


def normalized_project_name(value) -> str:
    """Normalized comparison key for project names (whitespace/case-insensitive)."""
    return re.sub(r"\s+", " ", str(value or "").strip()).casefold()


def dedupe_role_projects(projects) -> list[dict]:
    """Deduplicate normalized nested projects within one role; merge duplicate details safely.

    Project identity is the normalized project name when present (case/whitespace-insensitive),
    so repeated entries with the same name do not render twice while distinct project names are
    preserved. Nameless entries fall back to date/details identity.
    """
    if not isinstance(projects, list):
        return []
    result: list[dict] = []
    index_by_identity: dict[tuple[str, ...], int] = {}
    for raw in projects:
        project = normalize_project(raw)
        if project is None:
            continue
        if not (project["name"] or project["dates"] or project["details"]):
            continue
        name_key = normalized_project_name(project["name"])
        date_key = normalized_project_name(project["dates"])
        if name_key:
            identity = (name_key,)
        else:
            identity = ("", date_key + "|" + "\n".join(project["details"]).casefold())
        if identity in index_by_identity:
            existing = result[index_by_identity[identity]]
            seen_details = {detail.casefold() for detail in existing["details"]}
            for detail in project["details"]:
                if detail.casefold() not in seen_details:
                    seen_details.add(detail.casefold())
                    existing["details"].append(detail)
            if not existing["dates"] and project["dates"]:
                existing["dates"] = project["dates"]
            continue
        index_by_identity[identity] = len(result)
        result.append(project)
    return result


def select_projects_for_roles(roles: list[dict], explicit_names) -> tuple[list[dict], list[str]]:
    """Return role copies with deduped projects and optional global explicit allowlist applied.

    ``explicit_names`` is a global case-insensitive exact-match allowlist of nested project names.
    Empty/omitted selection keeps all projects (default automatic behavior is handled by callers).
    Unknown names are returned separately so callers can fail clearly or warn.
    """
    normalized_roles = []
    for role in roles:
        copy_role = dict(role)
        copy_role["projects"] = dedupe_role_projects(role.get("projects", []))
        normalized_roles.append(copy_role)
    if not isinstance(explicit_names, list):
        return normalized_roles, []
    cleaned: list[str] = []
    seen: set[str] = set()
    for item in explicit_names:
        name = str(item).strip()
        key = normalized_project_name(name)
        if key and key not in seen:
            seen.add(key)
            cleaned.append(name)
    if not cleaned:
        return normalized_roles, []
    known = {
        normalized_project_name(project.get("name", ""))
        for role in normalized_roles for project in role.get("projects", [])
        if normalized_project_name(project.get("name", ""))
    }
    unknown = [name for name in cleaned if normalized_project_name(name) not in known]
    selected_roles = []
    for role in normalized_roles:
        selected = []
        for wanted in cleaned:
            wanted_key = normalized_project_name(wanted)
            for project in role.get("projects", []):
                if (normalized_project_name(project.get("name", "")) == wanted_key
                        and project not in selected):
                    selected.append(project)
                    break
        copy_role = dict(role)
        copy_role["projects"] = selected
        selected_roles.append(copy_role)
    return selected_roles, unknown


_STOP_WORDS = set(
    "the and for with that this from your you will have are our their has been must able who "
    "what when where into such other more than using use used work working role team company "
    "job position candidate experience years year skills ability including across within while "
    "about under over between per plus preferred required requirements responsibilities "
    "qualifications benefits equal opportunity employer please apply application".split()
)


def relevance_tokens(text: str) -> set[str]:
    return {
        word for word in re.findall(r"[a-z][a-z0-9+#/.\-]{2,}", str(text or "").lower())
        if word not in _STOP_WORDS
    }


def order_projects_by_relevance(projects: list[dict], jd_text: str) -> list[dict]:
    if not projects or not jd_text:
        return list(projects)
    jd_tokens = relevance_tokens(jd_text)
    if not jd_tokens:
        return list(projects)
    indexed = list(enumerate(projects))
    indexed.sort(
        key=lambda pair: -len(
            relevance_tokens(
                " ".join([pair[1].get("name", ""), *pair[1].get("details", [])])
            ) & jd_tokens
        )
    )
    return [project for _, project in indexed]


def _order_details_by_relevance(details, jd_tokens: set) -> list:
    """Stable-reorder detail bullets by JD-token overlap (facts unchanged)."""
    indexed = list(enumerate(details or []))
    indexed.sort(
        key=lambda pair: (-len(relevance_tokens(str(pair[1])) & jd_tokens), pair[0])
    )
    return [detail for _, detail in indexed]


def prepare_roles_for_rendering(roles: list[dict], explicit_names=None,
                                jd_text: str = "") -> tuple[list[dict], list[str]]:
    """Apply dedupe, optional global explicit project allowlist, or default relevance ordering.

    With JD text, projects and detail bullets are ordered by JD relevance
    (stable for ties) so the strongest relevant content appears first; no
    content is added or removed by ordering.
    """
    raw_explicit = explicit_names if isinstance(explicit_names, list) else []
    has_explicit = any(str(item).strip() for item in raw_explicit)
    selected_roles, unknown = select_projects_for_roles(
        roles, raw_explicit if has_explicit else []
    )
    if jd_text:
        jd_tokens = relevance_tokens(jd_text)
        if jd_tokens:
            for role in selected_roles:
                role["details"] = _order_details_by_relevance(
                    role.get("details", []), jd_tokens
                )
                for project in role.get("projects", []):
                    project["details"] = _order_details_by_relevance(
                        project.get("details", []), jd_tokens
                    )
    if unknown or has_explicit:
        return selected_roles, unknown
    if jd_text:
        for role in selected_roles:
            role["projects"] = order_projects_by_relevance(
                role.get("projects", []), jd_text
            )
    return selected_roles, []


def copy_experience_records(experience) -> list[dict]:
    """Normalized deep copy for evidence/brief consumers."""
    return copy.deepcopy(normalize_experience_records(experience))
