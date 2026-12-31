"""Job preference services.

Target job titles are authoritative in
``my_profile/user_preferences/user_preferences.md`` (the single onboarding-managed
preferences file); other preferences remain in ``profile.json``.

There is no approved-company whitelist: discovery scans every registered
automotive board and filters only by configured target titles, nationwide
US location, freshness, exclusions, and duplicates. A legacy
``companies.md``/``companies.json`` file in a profile is left untouched and
ignored by runtime discovery.
"""
from __future__ import annotations

import copy
import json
import re
import sys
from pathlib import Path

_RUNTIME = Path(__file__).resolve().parents[1] / "runtime"
if str(_RUNTIME) not in sys.path:
    sys.path.insert(0, str(_RUNTIME))

import profile_paths  # noqa: E402
from . import profile_service, storage  # noqa: E402

# Known preference keys and their expected shapes. Unknown keys are preserved with a warning so
# newer UI fields do not break older services. No defaults are invented.
LIST_KEYS = ("target_titles", "locations", "work_modes", "employment_types", "exclusions",
             "hard_exclusions")
STRING_KEYS = ("notice_period", "start_date", "cover_letter_tone")
BOOL_OR_NULL_KEYS = ("relocation", "willing_to_relocate")
SCALAR_OR_NULL_KEYS = ("salary_floor", "salary_expectations")
SINGLE_SELECT_KEYS = ("employment_type_preference",)
STANDING_AUTH_KEY = "standing_submission_authorization"
STANDING_AUTH_STATUSES = ("disabled", "enabled", "paused", "revoked")
EMPLOYMENT_TYPE_PREFERENCE_VALUES = ("full_time", "contract", "either")
_CANONICAL_EMPLOYMENT_TYPES = frozenset({
    "full_time", "part_time", "contract", "temporary", "internship",
})


def _md_section_items(text: str, heading: str) -> list[str]:
    items = []
    in_section = False
    for line in str(text or "").splitlines():
        if re.match(r"^##\s+", line):
            in_section = line[2:].strip().casefold() == heading.casefold()
            continue
        if in_section:
            m = re.match(r"^\s*-\s+(.+?)\s*$", line)
            if m:
                items.append(m.group(1).strip())
    return items


def load_target_titles(root=None) -> list[str]:
    """Approved target titles from user_preferences.md (authoritative).

    Falls back to profile.json preferences only when the preferences file
    does not exist yet (pre-onboarding transition).
    """
    path = profile_paths.user_preferences_path(root)
    if path.is_file():
        return _md_section_items(path.read_text(encoding="utf-8"),
                                 "Target Job Titles")
    profile = profile_service.load_profile(root, default={}) or {}
    prefs = profile.get("preferences")
    prefs = prefs if isinstance(prefs, dict) else {}
    return [str(t).strip() for t in (prefs.get("target_titles") or [])
            if str(t).strip()]


def _write_md_target_titles(root, titles) -> None:
    path = profile_paths.user_preferences_path(root)
    path.parent.mkdir(parents=True, exist_ok=True)
    bullets = [str(t).strip() for t in (titles or []) if str(t).strip()]
    block = "\n".join(["## Target Job Titles"]
                      + [f"- {t}" for t in bullets] + [""])
    if not path.is_file():
        path.write_text("# User Job Search Preferences\n\n" + block,
                        encoding="utf-8")
        return
    text = path.read_text(encoding="utf-8")
    pattern = re.compile(r"^## Target Job Titles\s*$.*?^(?=## |\Z)",
                         re.MULTILINE | re.DOTALL)
    if pattern.search(text):
        new_text = pattern.sub(lambda _m: block + "\n", text, count=1)
    else:
        new_text = text.rstrip() + "\n\n" + block
    path.write_text(new_text, encoding="utf-8")


def _ensure_minimal_profile(root=None) -> bool:
    """Create profile.json from the empty skeleton when missing."""
    path = profile_paths.profile_json(root)
    if path.is_file():
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    storage.write_json(path, profile_service.empty_profile())
    return True


def _employment_type_key(value) -> str:
    """Normalize case/whitespace/hyphen/underscore variants for comparison only."""
    return re.sub(r"[\s\-]+", "_", str(value or "").strip().lower())


def normalize_employment_type(value) -> str:
    """Map known legacy spellings to canonical tokens while preserving custom values."""
    text = str(value or "").strip()
    if not text:
        return ""
    key = _employment_type_key(text)
    if key in _CANONICAL_EMPLOYMENT_TYPES or key == "either":
        return key
    return text


def normalize_employment_types(values) -> list[str]:
    """Return normalized employment type values without dropping custom entries."""
    if not isinstance(values, list):
        return []
    normalized: list[str] = []
    for item in values:
        if not isinstance(item, str) or not item.strip():
            continue
        mapped = normalize_employment_type(item)
        if mapped and mapped not in normalized:
            normalized.append(mapped)
    return normalized


def merge_catalog_employment_types(existing, selected, *, clearing: bool = False) -> list[str]:
    """Apply catalog-supported employment type choices while preserving custom/legacy values.

    Catalog values and recognized legacy spellings (for example ``full-time``/``full time``)
    belong to the catalog-controlled selection. Unknown/custom values and legacy ``either``
    stay in the stored list untouched and are never silently removed by catalog save or clear.
    """
    existing_list = existing if isinstance(existing, list) else []
    selected_values: list[str] = []
    if not clearing and isinstance(selected, list):
        for item in selected:
            mapped = normalize_employment_type(item) if isinstance(item, str) else ""
            if mapped in _CANONICAL_EMPLOYMENT_TYPES and mapped not in selected_values:
                selected_values.append(mapped)
    selected_set = set(selected_values)
    output: list = []
    emitted: set[str] = set()
    for item in existing_list:
        if isinstance(item, str):
            mapped = normalize_employment_type(item)
            if mapped in _CANONICAL_EMPLOYMENT_TYPES:
                if mapped in selected_set and mapped not in emitted:
                    output.append(item)
                    emitted.add(mapped)
                continue
        # Unknown/custom entries (including legacy 'either') are preserved verbatim.
        output.append(item)
    for mapped in selected_values:
        if mapped not in emitted:
            output.append(mapped)
            emitted.add(mapped)
    return output


def normalize_employment_type_preference(value):
    """Return canonical employment_type_preference or None when unset/invalid."""
    if value is None or not isinstance(value, str) or not value.strip():
        return None
    key = _employment_type_key(value)
    return key if key in EMPLOYMENT_TYPE_PREFERENCE_VALUES else None


def _employment_type_preference_valid(value) -> bool:
    if value is None:
        return True
    if not isinstance(value, str):
        return False
    if not value.strip():
        return True
    return _employment_type_key(value) in EMPLOYMENT_TYPE_PREFERENCE_VALUES


def employment_type_review_warnings(preferences: dict) -> list[str]:
    """Surface explicit review guidance for legacy ambiguous employment type values."""
    warnings: list[str] = []
    if not isinstance(preferences, dict):
        return warnings
    values = preferences.get("employment_types")
    if isinstance(values, list) and any(
        isinstance(item, str) and _employment_type_key(item) == "either"
        for item in values
    ):
        warnings.append(
            "preferences.employment_types contains legacy value 'either'; review "
            "employment types and set the separate employment_type_preference explicitly "
            "(existing preference preserved; not rewritten or removed)"
        )
    return warnings


def _normalized_write_preferences(preferences: dict, *, keys=None) -> dict:
    """Normalize only explicitly written employment_type_preference; never migrate lists."""
    cleaned = copy.deepcopy(preferences)
    if not isinstance(cleaned, dict):
        return cleaned
    if "employment_type_preference" not in cleaned:
        return cleaned
    if keys is not None and "employment_type_preference" not in keys:
        return cleaned
    cleaned["employment_type_preference"] = normalize_employment_type_preference(
        cleaned.get("employment_type_preference")
    )
    return cleaned

def _load_profile_required(root=None) -> tuple[dict | None, dict | None]:
    """Return (profile, error_result); validates existing files without rewriting them."""
    read = profile_service.read_profile(root)
    if not read["exists"]:
        return None, None
    if not read["valid"]:
        return None, {"ok": False, "error": "profile.json is invalid; left untouched",
                      "errors": read["errors"], "path": read["path"]}
    return read["profile"], None


def initialize_preferences(root=None) -> dict:
    """Idempotently ensure a profile exists; never creates a company list.

    Existing profile.json content is never modified here; preferences become editable only
    through explicit ``save_preferences``/``update_preferences`` calls. A legacy
    ``companies.md`` is preserved untouched and is not a discovery filter.
    """
    preferences_created = False
    if not profile_service.profile_exists(root):
        preferences_created = _ensure_minimal_profile(root)
    else:
        _, error = _load_profile_required(root)
        if error:
            return error
    profile = profile_service.load_profile(root, default={}) or {}
    if "preferences" not in profile:
        # Leave the existing file byte-for-byte untouched; empty preferences are read as {}.
        preferences_created = False

    companies_file = profile_paths.companies_md(root)
    return {
        "ok": True,
        "preferences_created": preferences_created,
        "companies_md_created": False,
        "preferences_path": str(profile_paths.profile_json(root)),
        "companies_md": str(companies_file),
    }


def load_preferences(root=None) -> dict:
    profile = profile_service.load_profile(root, default={}) or {}
    preferences = profile.get("preferences")
    result = dict(preferences) if isinstance(preferences, dict) else {}
    # user_preferences.md is the single authoritative source for target
    # titles once the onboarding preferences file exists.
    if profile_paths.user_preferences_path(root).is_file():
        result["target_titles"] = load_target_titles(root)
    return result


def validate_preferences(preferences=None, root=None) -> dict:
    if preferences is None:
        preferences = load_preferences(root)
    if not isinstance(preferences, dict):
        return {"valid": False, "status": "Invalid", "errors": ["preferences must be an object"],
                "warnings": [], "empty": False}
    errors: list[str] = []
    warnings: list[str] = []
    for key, value in preferences.items():
        if key in LIST_KEYS:
            if not isinstance(value, list):
                errors.append(f"preferences.{key} must be a list")
            elif any(not isinstance(item, str) for item in value):
                errors.append(f"preferences.{key} entries must be strings")
        elif key in STRING_KEYS:
            if value is not None and not isinstance(value, str):
                errors.append(f"preferences.{key} must be a string")
        elif key in SINGLE_SELECT_KEYS:
            if not _employment_type_preference_valid(value):
                errors.append(
                    "preferences.employment_type_preference must be one of "
                    "full_time, contract, either, or null/unset"
                )
        elif key in BOOL_OR_NULL_KEYS:
            if value is not None and not isinstance(value, bool):
                errors.append(f"preferences.{key} must be true, false, or null")
        elif key in SCALAR_OR_NULL_KEYS:
            if value is not None and (isinstance(value, bool)
                                      or not isinstance(value, (int, float, str))):
                errors.append(f"preferences.{key} must be a number, string, or null")
        elif key == STANDING_AUTH_KEY:
            if value is not None and not isinstance(value, dict):
                errors.append(f"preferences.{key} must be an object or null")
            elif isinstance(value, dict):
                if "enabled" in value and not isinstance(value.get("enabled"), bool):
                    errors.append(f"preferences.{key}.enabled must be true or false")
                if ("status" in value
                        and value.get("status") not in STANDING_AUTH_STATUSES):
                    errors.append(
                        f"preferences.{key}.status must be one of "
                        + ", ".join(STANDING_AUTH_STATUSES)
                    )
        else:
            warnings.append(f"unknown preference key preserved: {key}")
    warnings.extend(employment_type_review_warnings(preferences))
    if errors:
        return {"valid": False, "status": "Invalid", "errors": errors, "warnings": warnings,
                "empty": not bool(preferences)}
    if not preferences:
        return {"valid": True, "status": "Optional", "errors": [], "warnings": warnings,
                "empty": True, "message": "no job preferences set yet; add target titles, "
                                           "locations, work modes, or salary floor when ready"}
    return {"valid": True, "status": "Ready", "errors": [], "warnings": warnings, "empty": False}


def save_preferences(preferences: dict, root=None) -> dict:
    validation = validate_preferences(preferences)
    if not validation["valid"]:
        return {"ok": False, "error": "invalid preferences",
                "errors": validation["errors"], "warnings": validation["warnings"]}
    write_preferences = _normalized_write_preferences(preferences)
    md_titles = write_preferences.pop("target_titles", None)
    path = profile_paths.profile_json(root)
    if not path.is_file():
        _ensure_minimal_profile(root)
    try:
        with storage.file_lock(path):
            raw = storage.read_json(path, default=None)
            if not isinstance(raw, dict):
                return {"ok": False, "error": "profile.json is invalid; left untouched",
                        "errors": ["profile.json is not a readable JSON object"],
                        "path": str(path)}
            old_raw = copy.deepcopy(raw)
            payload = copy.deepcopy(raw)
            payload["preferences"] = dict(write_preferences)
            profile_validation = profile_service.validate_profile(payload)
            if not profile_validation["valid"]:
                return {"ok": False, "error": "profile validation failed",
                        "errors": profile_validation["errors"], "path": str(path)}
            payload.setdefault("schema_version", 1)
            payload["updated_at"] = storage.today()
            storage.write_json(path, payload)
            invalidation_error = profile_service._apply_conditional_invalidation_locked(
                root, path, old_raw
            )
            if invalidation_error is not None:
                return invalidation_error
    except storage.LockTimeoutError as error:
        return {"ok": False, "code": "lock_timeout", "error": str(error)}
    if md_titles is not None:
        try:
            _write_md_target_titles(root, md_titles)
        except Exception:
            pass
    try:
        from . import unified_answer_service
        unified_answer_service.reconcile_profile_fact_approvals(root=root)
    except Exception:
        pass
    out_preferences = dict(write_preferences)
    if md_titles is not None:
        out_preferences["target_titles"] = md_titles
    return {"ok": True, "path": str(path), "status": validation["status"],
            "preferences": out_preferences, "warnings": validation["warnings"]}


def update_preferences(patch: dict, root=None) -> dict:
    if not isinstance(patch, dict):
        return {"ok": False, "error": "preference patch must be an object"}
    path = profile_paths.profile_json(root)
    if not path.is_file():
        _ensure_minimal_profile(root)
    try:
        with storage.file_lock(path):
            raw = storage.read_json(path, default=None)
            if not isinstance(raw, dict):
                return {"ok": False, "error": "profile.json is invalid; left untouched",
                        "errors": ["profile.json is not a readable JSON object"],
                        "path": str(path)}
            old_raw = copy.deepcopy(raw)
            current = raw.get("preferences")
            merged = dict(current) if isinstance(current, dict) else {}
            merged.update(patch)
            validation = validate_preferences(merged)
            if not validation["valid"]:
                return {"ok": False, "error": "invalid preferences",
                        "errors": validation["errors"], "warnings": validation["warnings"]}
            written = (dict(_normalized_write_preferences(merged, keys=set(patch)))
                       if "employment_type_preference" in patch else merged)
            md_titles = written.pop("target_titles", None) if isinstance(written, dict) else None
            payload = copy.deepcopy(raw)
            payload["preferences"] = written
            profile_validation = profile_service.validate_profile(payload)
            if not profile_validation["valid"]:
                return {"ok": False, "error": "profile validation failed",
                        "errors": profile_validation["errors"], "path": str(path)}
            payload.setdefault("schema_version", 1)
            payload["updated_at"] = storage.today()
            storage.write_json(path, payload)
            invalidation_error = profile_service._apply_conditional_invalidation_locked(
                root, path, old_raw
            )
            if invalidation_error is not None:
                return invalidation_error
    except storage.LockTimeoutError as error:
        return {"ok": False, "code": "lock_timeout", "error": str(error)}
    if md_titles is not None:
        try:
            _write_md_target_titles(root, md_titles)
        except Exception:
            pass
    try:
        from . import unified_answer_service
        unified_answer_service.reconcile_profile_fact_approvals(root=root)
    except Exception:
        pass
    out_preferences = dict(written)
    if md_titles is not None:
        out_preferences["target_titles"] = md_titles
    return {"ok": True, "path": str(path), "status": validation["status"],
            "preferences": out_preferences, "warnings": validation["warnings"]}


def standing_authorization(root=None) -> dict:
    """Persistent standing submission authorization (disabled by default).

    Separate from Answer Bank answer approval: this only governs whether the
    agent may click Submit on the user's behalf. Anything malformed fails
    closed to disabled.
    """
    raw = load_preferences(root).get(STANDING_AUTH_KEY)
    if not isinstance(raw, dict):
        return {"enabled": False, "status": "disabled"}
    enabled = raw.get("enabled") is True and raw.get("status", "enabled") == "enabled"
    status = raw.get("status") if raw.get("status") in STANDING_AUTH_STATUSES else (
        "enabled" if enabled else "disabled")
    return {"enabled": bool(enabled), "status": status}


def _set_standing_authorization(status: str, root=None) -> dict:
    result = update_preferences(
        {STANDING_AUTH_KEY: {"enabled": status == "enabled", "status": status}},
        root=root,
    )
    if not result.get("ok"):
        return {"ok": False, "error": result.get("error") or "authorization update failed",
                "authorization": standing_authorization(root)}
    return {"ok": True, "authorization": standing_authorization(root)}


def enable_standing_authorization(root=None) -> dict:
    return _set_standing_authorization("enabled", root=root)


def pause_standing_authorization(root=None) -> dict:
    return _set_standing_authorization("paused", root=root)


def revoke_standing_authorization(root=None) -> dict:
    return _set_standing_authorization("revoked", root=root)


