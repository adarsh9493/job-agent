"""Profile initialization, load/save, validation, and completeness services."""
from __future__ import annotations

import copy
import shutil
import sys
from pathlib import Path

_RUNTIME = Path(__file__).resolve().parents[1] / "runtime"
if str(_RUNTIME) not in sys.path:
    sys.path.insert(0, str(_RUNTIME))

import profile_paths  # noqa: E402
from . import experience_model, privacy, storage  # noqa: E402

SCHEMA_VERSION = 1

_JOB_APPLICATION_GUIDE_SOURCE = (
    Path(__file__).resolve().parents[2] / "docs" / "JOB_APPLICATION_GUIDE.md"
)


def install_job_application_guide(root=None, source=None) -> dict:
    """Copy the shared guide into the profile job_search dir when missing.

    Never overwrites an existing private guide. A missing/unreadable shared
    guide yields a warning result and never fails profile initialization.
    """
    destination = profile_paths.job_application_guide_path(root)
    result = {
        "path": str(destination),
        "created": False,
        "preserved": destination.is_file(),
        "warning": None,
    }
    if destination.is_file():
        return result
    source_path = Path(source) if source is not None else _JOB_APPLICATION_GUIDE_SOURCE
    if not source_path.is_file():
        result["warning"] = (
            f"shared job application guide not found at {source_path}; "
            "skipping guide installation (profile initialization unaffected)"
        )
        return result
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source_path, destination)
    except OSError as error:
        result["warning"] = (
            f"could not install job application guide to {destination}: {error}"
        )
        result["preserved"] = destination.is_file()
        return result
    result["created"] = True
    result["preserved"] = False
    result["source"] = str(source_path)
    return result

REQUIRED_IDENTITY_FIELDS = ("legal_name", "email", "phone")
OPTIONAL_IDENTITY_FIELDS = ("location", "linkedin", "portfolio")
LIST_SECTIONS = ("education", "experience", "skills", "projects", "certifications")


def empty_profile() -> dict:
    """A blank profile skeleton with no invented personal information."""
    return {
        "schema_version": SCHEMA_VERSION,
        "identity": {},
        "work_authorization": {},
        "preferences": {},
        "education": [],
        "experience": [],
        "skills": [],
        "projects": [],
        "certifications": [],
    }


def profile_directories(root=None) -> list[Path]:
    """The agreed simplified profile layout, in creation order."""
    return [
        profile_paths.profile_root(root),
        profile_paths.secrets_dir(root),
        profile_paths.resume_dir(root),
        profile_paths.preferences_dir(root),
        profile_paths.job_search_dir(root),
        profile_paths.job_search_current_dir(root),
        profile_paths.job_search_rejected_dir(root),
        profile_paths.job_search_archive_dir(root),
        profile_paths.tracker_dir(root),
        profile_paths.runtime_dir(root),
    ]


def initialize_profile(root=None) -> dict:
    """Create the profile tree and an empty profile.json if missing; idempotent, non-overwriting."""
    base = Path(profile_root_path := profile_paths.profile_root(root))
    created_dirs = []
    existing_dirs = []
    for directory in profile_directories(root):
        if directory.exists():
            existing_dirs.append(str(directory.relative_to(profile_root_path))
                                  if directory != profile_root_path else ".")
            continue
        directory.mkdir(parents=True, exist_ok=True)
        created_dirs.append(str(directory.relative_to(profile_root_path))
                            if directory != profile_root_path else ".")
    profile_file = profile_paths.profile_json(root)
    profile_created = False
    preserved = False
    try:
        with storage.file_lock(profile_file):
            if profile_file.exists():
                preserved = True
            else:
                storage.write_json(profile_file, empty_profile())
                profile_created = True
    except storage.LockTimeoutError as error:
        return {"ok": False, "code": "lock_timeout", "error": str(error),
                "root": str(base)}
    guide = install_job_application_guide(root)
    warnings = [guide["warning"]] if guide.get("warning") else []
    return {
        "ok": True,
        "root": str(base),
        "created_dirs": created_dirs,
        "existing_dirs": len(existing_dirs),
        "profile_created": profile_created,
        "profile_preserved": preserved,
        "profile_path": str(profile_file),
        "job_application_guide": guide,
        "warnings": warnings,
    }


def profile_exists(root=None) -> bool:
    return profile_paths.profile_json(root).is_file()


def load_profile(root=None, default=None):
    """Return the stored profile dict, or ``default`` when missing/unreadable."""
    data = storage.read_json(profile_paths.profile_json(root), default=None)
    return data if isinstance(data, dict) else default


def _notify_questionnaire_conditions(root=None) -> dict:
    from . import questionnaire_service
    return questionnaire_service.invalidate_unavailable_conditional_answers(root=root)


def _apply_conditional_invalidation_locked(root, path: Path, old_raw) -> dict | None:
    """Call conditional invalidation while the profile lock is held; roll back on failure."""
    try:
        result = _notify_questionnaire_conditions(root=root)
    except Exception as error:
        result = {"ok": False, "code": "conditional_invalidation_failed",
                  "error": str(error), "invalidated": [], "failed": []}
    if isinstance(result, dict) and result.get("ok") is False:
        if isinstance(old_raw, dict):
            storage.write_json(path, old_raw)
        elif Path(path).exists():
            Path(path).unlink()
        return {
            "ok": False,
            "code": result.get("code") or "conditional_invalidation_failed",
            "error": result.get("error") or "conditional approval invalidation failed",
            "invalidated": list(result.get("invalidated") or []),
            "failed": list(result.get("failed") or []),
        }
    return None


def save_profile(profile: dict, root=None) -> dict:
    """Validate and atomically write profile.json (only after explicit confirmation)."""
    validation = validate_profile(profile)
    if not validation["valid"]:
        return {"ok": False, "error": "profile validation failed",
                "errors": validation["errors"], "path": str(profile_paths.profile_json(root))}
    payload = dict(profile)
    payload.setdefault("schema_version", SCHEMA_VERSION)
    payload["updated_at"] = storage.today()
    path = profile_paths.profile_json(root)
    try:
        with storage.file_lock(path):
            old_raw = storage.read_json(path, default=None) if path.is_file() else None
            storage.write_json(path, payload)
            invalidation_error = _apply_conditional_invalidation_locked(root, path, old_raw)
            if invalidation_error is not None:
                return invalidation_error
    except storage.LockTimeoutError as error:
        return {"ok": False, "code": "lock_timeout", "error": str(error)}
    try:
        from . import unified_answer_service
        unified_answer_service.reconcile_profile_fact_approvals(root=root)
    except Exception:
        pass
    return {"ok": True, "path": str(path), "profile": payload}


def update_profile(mutator, root=None) -> dict:
    """Locked read-modify-write of profile.json so concurrent unrelated fields are preserved."""
    if not callable(mutator):
        return {"ok": False, "error": "profile mutator must be callable"}
    path = profile_paths.profile_json(root)
    try:
        with storage.file_lock(path):
            if not path.is_file():
                return {"ok": False, "code": "profile_missing",
                        "error": "profile.json is missing; run onboarding init"}
            raw = storage.read_json(path, default=None)
            if not isinstance(raw, dict):
                return {"ok": False, "code": "profile_invalid",
                        "error": "profile.json is not a readable JSON object"}
            old_raw = copy.deepcopy(raw)
            candidate = mutator(copy.deepcopy(raw))
            if candidate is None:
                candidate = raw
            if not isinstance(candidate, dict):
                return {"ok": False, "code": "profile_invalid",
                        "error": "profile update must produce a JSON object"}
            validation = validate_profile(candidate)
            if not validation["valid"]:
                return {"ok": False, "error": "profile validation failed",
                        "errors": validation["errors"], "path": str(path)}
            payload = dict(candidate)
            payload.setdefault("schema_version", SCHEMA_VERSION)
            payload["updated_at"] = storage.today()
            storage.write_json(path, payload)
            invalidation_error = _apply_conditional_invalidation_locked(root, path, old_raw)
            if invalidation_error is not None:
                return invalidation_error
    except storage.LockTimeoutError as error:
        return {"ok": False, "code": "lock_timeout", "error": str(error)}
    try:
        from . import unified_answer_service
        unified_answer_service.reconcile_profile_fact_approvals(root=root)
    except Exception:
        pass
    return {"ok": True, "path": str(path), "profile": payload}


def validate_profile(profile=None, root=None) -> dict:
    """Validate profile structure and safety rules without echoing values."""
    if profile is None:
        path = profile_paths.profile_json(root)
        if not path.is_file():
            return {"valid": False, "status": "Missing", "errors": [], "warnings": [],
                    "path": str(path), "message": "profile.json is missing; run onboarding init"}
        raw = storage.read_json(path, default=None)
        if not isinstance(raw, dict):
            return {"valid": False, "status": "Invalid",
                    "errors": ["profile.json is not a readable JSON object"],
                    "warnings": [], "path": str(path)}
        profile = raw
        used_path = str(path)
    else:
        used_path = str(profile_paths.profile_json(root))

    errors: list[str] = []
    warnings: list[str] = []
    if not isinstance(profile, dict):
        return {"valid": False, "status": "Invalid",
                "errors": ["profile must be a JSON object"], "warnings": [],
                "path": used_path}
    version = profile.get("schema_version")
    if version is None:
        warnings.append("schema_version is missing")
    elif version != SCHEMA_VERSION:
        errors.append(f"unsupported schema_version: {version!r}")

    forbidden = privacy.find_forbidden_keys(profile)
    if forbidden:
        errors.append("forbidden sensitive identifier fields present: " + ", ".join(forbidden))

    identity = profile.get("identity")
    if identity is not None and not isinstance(identity, dict):
        errors.append("identity must be an object")
    elif isinstance(identity, dict):
        for key, value in identity.items():
            if not isinstance(value, str):
                errors.append(f"identity.{key} must be a string")
        if "legal_name" in identity and not identity["legal_name"].strip():
            warnings.append("identity.legal_name is empty")

    work = profile.get("work_authorization")
    if work is not None and not isinstance(work, dict):
        errors.append("work_authorization must be an object")

    preferences = profile.get("preferences")
    if preferences is not None and not isinstance(preferences, dict):
        errors.append("preferences must be an object")

    for section in LIST_SECTIONS:
        if section not in profile:
            continue
        value = profile[section]
        if not isinstance(value, list):
            errors.append(f"{section} must be a list")
            continue
        if section == "skills":
            for index, item in enumerate(value):
                if not isinstance(item, str):
                    errors.append(f"skills[{index}] must be a string")
        elif section == "experience":
            errors.extend(experience_model.validate_experience_list(value))
    if errors:
        return {"valid": False, "status": "Invalid", "errors": errors, "warnings": warnings,
                "path": used_path}
    return {"valid": True, "status": "Valid", "errors": [], "warnings": warnings,
            "path": used_path}


def completeness(profile=None, root=None) -> dict:
    """Field/section completeness using Ready, Missing, Optional, Invalid statuses."""
    if profile is None:
        validation = validate_profile(root=root)
        if not validation["valid"]:
            return {"status": validation["status"], "fields": {}, "sections": {},
                    "missing_required": [], "optional_missing": [],
                    "errors": validation["errors"]}
        profile = load_profile(root, default={}) or {}
    validation = validate_profile(profile)
    if not validation["valid"]:
        return {"status": "Invalid", "fields": {}, "sections": {},
                "missing_required": [], "optional_missing": [],
                "errors": validation["errors"]}

    identity = profile.get("identity") if isinstance(profile.get("identity"), dict) else {}
    fields: dict[str, dict] = {}
    missing_required: list[str] = []
    optional_missing: list[str] = []
    for name in REQUIRED_IDENTITY_FIELDS:
        value = str(identity.get(name) or "").strip()
        state = "Ready" if value else "Missing"
        fields[f"identity.{name}"] = {"status": state, "required": True}
        if not value:
            missing_required.append(f"identity.{name}")
    for name in OPTIONAL_IDENTITY_FIELDS:
        value = str(identity.get(name) or "").strip()
        state = "Ready" if value else "Optional"
        fields[f"identity.{name}"] = {"status": state, "required": False}
        if not value:
            optional_missing.append(f"identity.{name}")

    work = profile.get("work_authorization") if isinstance(
        profile.get("work_authorization"), dict) else {}
    work_status = str(work.get("status") or "").strip()
    fields["work_authorization.status"] = {
        "status": "Ready" if work_status else "Missing",
        "required": True,
        "sensitive": True,
        "note": "must be entered explicitly by the user; never inferred from a resume",
    }
    if not work_status:
        missing_required.append("work_authorization.status")

    sections: dict[str, dict] = {}
    for section in LIST_SECTIONS:
        value = profile.get(section)
        count = len(value) if isinstance(value, list) else 0
        required = section in ("education", "experience", "skills")
        if count:
            state = "Ready"
        elif required:
            state = "Missing"
            missing_required.append(section)
        else:
            state = "Optional"
        sections[section] = {"status": state, "count": count, "required": required}
    prefs = profile.get("preferences") if isinstance(profile.get("preferences"), dict) else {}
    sections["preferences"] = {
        "status": "Ready" if prefs else "Optional", "required": False, "count": len(prefs),
    }
    if not prefs:
        optional_missing.append("preferences")

    if "Missing" in [item["status"] for item in fields.values()] or any(
            item["status"] == "Missing" for item in sections.values()):
        overall = "Missing"
    elif "Optional" in [item["status"] for item in fields.values()] or any(
            item["status"] == "Optional" for item in sections.values()):
        overall = "Optional"
    else:
        overall = "Ready"
    return {
        "status": overall,
        "fields": fields,
        "sections": sections,
        "missing_required": missing_required,
        "optional_missing": optional_missing,
        "errors": [],
    }


def read_profile(root=None) -> dict:
    """Structured profile read result used by readiness and future UI layers."""
    path = profile_paths.profile_json(root)
    if not path.is_file():
        return {"exists": False, "valid": False, "status": "Missing", "profile": None,
                "errors": [], "warnings": [], "path": str(path)}
    raw = storage.read_json(path, default=None)
    if not isinstance(raw, dict):
        return {"exists": True, "valid": False, "status": "Invalid", "profile": None,
                "errors": ["profile.json is not a readable JSON object"], "warnings": [],
                "path": str(path)}
    validation = validate_profile(raw, root=root)
    return {
        "exists": True,
        "valid": validation["valid"],
        "status": validation["status"],
        "profile": raw if validation["valid"] else None,
        "errors": validation["errors"],
        "warnings": validation["warnings"],
        "path": str(path),
    }
