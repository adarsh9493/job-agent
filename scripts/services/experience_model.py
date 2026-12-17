"""Canonical employment/project experience helpers shared by services and generators.

Schema version 1 profiles keep the legacy flat shape (string entries or dicts with
``title``/``employer``/``dates``/``details``) and may optionally add a ``projects`` list:
each project has ``name``, ``dates``, and ``details``. Unknown optional metadata is preserved
by callers that edit raw records; normalization helpers here are read-only and tolerate missing
or malformed optional fields without inventing values.
"""
from __future__ import annotations

import copy

EXPERIENCE_FIELDS = ("title", "employer", "dates", "details", "projects")
PROJECT_FIELDS = ("name", "dates", "details")


def _clean_text(value) -> str:
    return value.strip() if isinstance(value, str) else ""


def normalize_details(value) -> list[str]:
    if isinstance(value, str):
        return [line.strip() for line in value.splitlines() if line.strip()]
    if isinstance(value, list):
        return [item.strip() for item in value
                if isinstance(item, str) and item.strip()]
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


def copy_experience_records(experience) -> list[dict]:
    """Normalized deep copy for evidence/brief consumers."""
    return copy.deepcopy(normalize_experience_records(experience))
