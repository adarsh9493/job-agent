"""Job preference services stored in profile.json plus the approved-company list."""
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
EMPLOYMENT_TYPE_PREFERENCE_VALUES = ("full_time", "contract", "either")
_CANONICAL_EMPLOYMENT_TYPES = frozenset({
    "full_time", "part_time", "contract", "temporary", "internship",
})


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

COMPANIES_TEMPLATE = (
    "# Target Companies\n\n"
    "| # | Company | Sector | Careers URL | ATS |\n"
    "|---|---|---|---|---|\n"
)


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
    """Idempotently add an empty preferences object and header-only company list if missing.

    Existing profile.json content is never modified here; preferences become editable only
    through explicit ``save_preferences``/``update_preferences`` calls.
    """
    preferences_created = False
    if not profile_service.profile_exists(root):
        init = profile_service.initialize_profile(root)
        if not init.get("ok"):
            return init
        preferences_created = bool(init.get("profile_created"))
    else:
        _, error = _load_profile_required(root)
        if error:
            return error
    profile = profile_service.load_profile(root, default={}) or {}
    if "preferences" not in profile:
        # Leave the existing file byte-for-byte untouched; empty preferences are read as {}.
        preferences_created = False

    companies_file = profile_paths.companies_md(root)
    companies_created = False
    if not companies_file.exists():
        companies_file.parent.mkdir(parents=True, exist_ok=True)
        companies_file.write_text(COMPANIES_TEMPLATE, encoding="utf-8", newline="\n")
        companies_created = True
    return {
        "ok": True,
        "preferences_created": preferences_created,
        "companies_md_created": companies_created,
        "preferences_path": str(profile_paths.profile_json(root)),
        "companies_md": str(companies_file),
    }


def load_preferences(root=None) -> dict:
    profile = profile_service.load_profile(root, default={}) or {}
    preferences = profile.get("preferences")
    return dict(preferences) if isinstance(preferences, dict) else {}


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
    path = profile_paths.profile_json(root)
    if not path.is_file():
        init = profile_service.initialize_profile(root)
        if not init.get("ok"):
            return init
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
    try:
        from . import unified_answer_service
        unified_answer_service.reconcile_profile_fact_approvals(root=root)
    except Exception:
        pass
    return {"ok": True, "path": str(path), "status": validation["status"],
            "preferences": dict(write_preferences), "warnings": validation["warnings"]}


def update_preferences(patch: dict, root=None) -> dict:
    if not isinstance(patch, dict):
        return {"ok": False, "error": "preference patch must be an object"}
    path = profile_paths.profile_json(root)
    if not path.is_file():
        init = profile_service.initialize_profile(root)
        if not init.get("ok"):
            return init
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
    try:
        from . import unified_answer_service
        unified_answer_service.reconcile_profile_fact_approvals(root=root)
    except Exception:
        pass
    return {"ok": True, "path": str(path), "status": validation["status"],
            "preferences": dict(written), "warnings": validation["warnings"]}


def approved_companies(root=None) -> list[str]:
    """Return approved company names in list order from companies.json or companies.md."""
    md = profile_paths.companies_md(root)
    js = profile_paths.companies_json(root)
    names: list[str] = []
    if js.is_file():
        data = storage.read_json(js, default=None)
        if isinstance(data, dict) and isinstance(data.get("companies"), list):
            for row in data["companies"]:
                if isinstance(row, dict) and row.get("name"):
                    names.append(str(row["name"]).strip())
    if not names and md.is_file():
        try:
            with open(md, encoding="utf-8-sig") as handle:
                for line in handle:
                    stripped = line.strip()
                    if not stripped.startswith("|"):
                        continue
                    cells = [cell.strip() for cell in stripped.strip("|").split("|")]
                    if (len(cells) >= 2 and re.fullmatch(r"\d+", cells[0]) and cells[1]
                            and set(cells[1]) != {"-"}):
                        names.append(cells[1])
        except OSError:
            return []
    out = []
    seen = set()
    for name in names:
        key = re.sub(r"[^a-z0-9]", "", name.lower())
        if key and key not in seen:
            seen.add(key)
            out.append(name)
    return out


def _company_norm(name: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(name or "").lower())


def _companies_md_rows(md: Path) -> list[list[str]]:
    rows = []
    if not md.is_file():
        return rows
    try:
        text = md.read_text(encoding="utf-8-sig")
    except OSError:
        return rows
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped.startswith("|"):
            continue
        cells = [cell.strip() for cell in stripped.strip("|").split("|")]
        if (len(cells) >= 2 and re.fullmatch(r"\d+", cells[0]) and cells[1]
                and set(cells[1]) != {"-"}):
            rows.append(cells)
    return rows


def _write_companies_md(md: Path, rows: list[list[str]]) -> None:
    lines = [
        "# Target Companies",
        "",
        "| # | Company | Sector | Careers URL | ATS |",
        "|---|---|---|---|---|",
    ]
    for index, cells in enumerate(rows, start=1):
        padded = (list(cells) + ["", "", "", "", ""])[:5]
        padded[0] = str(index)
        lines.append("| " + " | ".join(padded) + " |")
    storage.write_text(md, "\n".join(lines) + "\n")


def _validate_company_name(name) -> str:
    if not isinstance(name, str):
        raise ValueError("company name must be a string")
    cleaned = " ".join(name.strip().split())
    if not cleaned:
        raise ValueError("company name is required")
    if len(cleaned) > 120:
        raise ValueError("company name is too long (maximum 120 characters)")
    if any(ord(character) < 32 for character in cleaned):
        raise ValueError("company name contains invalid control characters")
    return cleaned


def add_approved_company(name: str, root=None) -> dict:
    """Explicitly add one company to the approved list; never duplicates an existing name."""
    try:
        cleaned = _validate_company_name(name)
    except ValueError as error:
        return {"ok": False, "error": str(error)}
    target = _company_norm(cleaned)
    current = approved_companies(root)
    if target and any(_company_norm(existing) == target for existing in current):
        return {"ok": True, "added": False, "duplicate": True, "companies": current}
    js = profile_paths.companies_json(root)
    data = storage.read_json(js, default=None) if js.is_file() else None
    rows = None
    if (isinstance(data, dict) and isinstance(data.get("companies"), list)
            and any(isinstance(row, dict) and row.get("name") for row in data["companies"])):
        rows = [dict(row) for row in data["companies"]
                if isinstance(row, dict) and row.get("name")]
    if rows is not None:
        rows.append({"name": cleaned})
        payload = dict(data)
        payload["companies"] = rows
        storage.write_json(js, payload)
    else:
        md = profile_paths.companies_md(root)
        md_rows = _companies_md_rows(md)
        md_rows.append([str(len(md_rows) + 1), cleaned, "", "", ""])
        _write_companies_md(md, md_rows)
    return {"ok": True, "added": True, "duplicate": False,
            "companies": approved_companies(root)}


def remove_approved_company(name: str, root=None) -> dict:
    """Explicitly remove one company from the approved list; validates exact normalized match."""
    try:
        cleaned = _validate_company_name(name)
    except ValueError as error:
        return {"ok": False, "error": str(error)}
    target = _company_norm(cleaned)
    js = profile_paths.companies_json(root)
    data = storage.read_json(js, default=None) if js.is_file() else None
    if (isinstance(data, dict) and isinstance(data.get("companies"), list)
            and any(isinstance(row, dict) and row.get("name") for row in data["companies"])):
        existing = [row for row in data["companies"]
                    if isinstance(row, dict) and row.get("name")]
        remaining = [row for row in existing if _company_norm(row.get("name")) != target]
        if len(remaining) == len(existing):
            return {"ok": False, "error": "company not found in approved list"}
        payload = dict(data)
        payload["companies"] = remaining
        storage.write_json(js, payload)
        return {"ok": True, "removed": True, "companies": approved_companies(root)}
    md = profile_paths.companies_md(root)
    md_rows = _companies_md_rows(md)
    remaining = [cells for cells in md_rows if _company_norm(cells[1]) != target]
    if len(remaining) == len(md_rows):
        return {"ok": False, "error": "company not found in approved list"}
    _write_companies_md(md, remaining)
    return {"ok": True, "removed": True, "companies": approved_companies(root)}


def companies_status(root=None) -> dict:
    """Inspect the approved-company preference list without exposing personal data."""
    md = profile_paths.companies_md(root)
    js = profile_paths.companies_json(root)
    count = 0
    source = None
    if js.is_file():
        data = storage.read_json(js, default=None)
        if isinstance(data, dict) and isinstance(data.get("companies"), list):
            count = sum(1 for row in data["companies"]
                        if isinstance(row, dict) and row.get("name"))
            if count:
                source = str(js)
        elif data is None:
            return {"status": "Invalid", "exists": True, "valid": False,
                    "company_count": 0, "path": str(js),
                    "error": "companies.json is not a readable JSON object"}
    if not count and md.is_file():
        names = []
        try:
            with open(md, encoding="utf-8-sig") as handle:
                for line in handle:
                    stripped = line.strip()
                    if not stripped.startswith("|"):
                        continue
                    cells = [cell.strip() for cell in stripped.strip("|").split("|")]
                    if (len(cells) >= 2 and re.fullmatch(r"\d+", cells[0]) and cells[1]
                            and set(cells[1]) != {"-"}):
                        names.append(cells[1])
        except OSError:
            return {"status": "Invalid", "exists": True, "valid": False,
                    "company_count": 0, "path": str(md),
                    "error": "companies.md could not be read"}
        count = len(names)
        if count:
            source = str(md)
    if not count:
        return {"status": "Missing", "exists": md.exists() or js.exists(), "valid": True,
                "company_count": 0, "path": str(md),
                "message": "no approved companies yet; complete company research or add entries "
                           "to career/preferences/companies.md"}
    return {"status": "Ready", "exists": True, "valid": True, "company_count": count,
            "path": source}
