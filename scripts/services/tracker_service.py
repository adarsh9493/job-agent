"""Excel tracker onboarding service: explicit initialization and schema validation.

All workbook creation/operations still delegate to the existing ``scripts/runtime/tracker.py``
implementation so the schema, formatting, validations, and status behavior stay in one place.
"""
from __future__ import annotations

import sys
from pathlib import Path

_RUNTIME = Path(__file__).resolve().parents[1] / "runtime"
if str(_RUNTIME) not in sys.path:
    sys.path.insert(0, str(_RUNTIME))

import profile_paths  # noqa: E402
from . import privacy  # noqa: E402


def _tracker_module():
    import tracker  # noqa: E402  (runtime directory is on sys.path above)
    return tracker


def initialize_tracker(root=None) -> dict:
    """Explicitly create the empty tracker if missing; never overwrite an existing workbook."""
    path = profile_paths.tracker_path(root)
    tracker = _tracker_module()
    result = tracker.initialize(path)
    result = dict(result)
    if result.get("error"):
        result["error"] = privacy.redact_text(
            str(result["error"]), root=profile_paths.profile_root(root)
        )
    result["path"] = str(path)
    return result


def validate_tracker(root=None) -> dict:
    """Validate workbook presence and fixed schema without exposing any row content."""
    path = profile_paths.tracker_path(root)
    if not path.is_file():
        return {
            "status": "Missing",
            "exists": False,
            "valid": False,
            "path": str(path),
            "errors": [],
            "message": "tracker is missing; run tracker init to create an empty workbook",
        }
    import openpyxl

    tracker = _tracker_module()
    columns = tuple(tracker.COLUMNS)
    try:
        workbook = openpyxl.load_workbook(path, read_only=True, data_only=True)
    except Exception:
        return {
            "status": "Invalid",
            "exists": True,
            "valid": False,
            "path": str(path),
            "errors": ["tracker workbook is unreadable; left untouched"],
        }
    try:
        sheets = list(workbook.sheetnames)
        errors = []
        if "Applications" not in sheets or "Legend" not in sheets:
            errors.append("workbook must contain Applications and Legend sheets")
        else:
            applications = workbook["Applications"]
            header = next(applications.iter_rows(min_row=1, max_row=1, values_only=True), ())
            if tuple(header) != columns:
                errors.append("Applications header does not match the fixed 12-column schema")
            legend = workbook["Legend"]
            legend_header = next(legend.iter_rows(min_row=1, max_row=1, values_only=True), ())
            if tuple(legend_header) != ("Status", "Fill", "Font", "Bold"):
                errors.append("Legend header does not match the tracker schema")
    finally:
        workbook.close()
    if errors:
        return {"status": "Invalid", "exists": True, "valid": False, "path": str(path),
                "errors": errors}
    return {"status": "Ready", "exists": True, "valid": True, "path": str(path), "errors": []}


def _missing_tracker(path: Path, root=None) -> dict:
    safe_path = privacy.redact_text(str(path), root=profile_paths.profile_root(root))
    return {
        "ok": False,
        "status": "Missing",
        "error": f"tracker is missing at {safe_path}; run tracker init first",
        "path": str(path),
    }


def has_applied(company: str, job_id=None, url=None, title=None, root=None) -> dict:
    """Duplicate check via the shared tracker implementation; missing workbook is non-fatal."""
    path = profile_paths.tracker_path(root)
    if not path.is_file():
        safe_path = privacy.redact_text(str(path), root=profile_paths.profile_root(root))
        return {"applied": False, "tracker_missing": True, "status": "Missing",
                "message": f"tracker is missing at {safe_path}; run tracker init first"}
    return _tracker_module().has_applied(
        company, job_id=job_id, url=url, title=title, path=path
    )


def add_application(company: str, title: str, root=None, **fields) -> dict:
    """Append one application row using the shared tracker schema/formatting."""
    path = profile_paths.tracker_path(root)
    if not path.is_file():
        return _missing_tracker(path, root=root)
    return _tracker_module().add(company, title, path=path, **fields)


def update_application(company: str, job_id=None, url=None, title=None, status=None,
                       match=None, note=None, root=None) -> dict:
    """Update an existing tracker row using the shared tracker implementation."""
    path = profile_paths.tracker_path(root)
    if not path.is_file():
        return _missing_tracker(path, root=root)
    return _tracker_module().update(
        company, job_id=job_id, url=url, title=title, status=status, match=match,
        note=note, path=path,
    )


def valid_statuses() -> list[str]:
    """Supported tracker status values from the shared tracker implementation."""
    return list(_tracker_module().STATUS_COLORS)


_TRACKER_FIELDS = {
    "Date Applied": "date_applied",
    "Company": "company",
    "Job Title": "job_title",
    "Job ID": "job_id",
    "Job URL": "job_url",
    "Location": "location",
    "Posted Date": "posted_date",
    "Fit Score": "fit_score",
    "Portal/ATS": "portal_ats",
    "Status": "status",
    "Notes": "notes",
    "Match %": "match_percent",
}


def _json_value(value):
    if value is None:
        return ""
    if hasattr(value, "strftime"):
        try:
            if hasattr(value, "date") and callable(value.date):
                return value.date().isoformat()
            return value.isoformat()
        except Exception:
            return str(value)
    return value


def list_applications(root=None) -> dict:
    """Read-only application rows from the fixed tracker schema; missing workbook is non-fatal."""
    path = profile_paths.tracker_path(root)
    if not path.is_file():
        return {**_missing_tracker(path, root=root), "applications": [], "count": 0}
    try:
        rows = _tracker_module().applications(path=path)
    except Exception as error:
        return {"ok": False, "status": "Error", "applications": [], "count": 0,
                "error": privacy.redact_text(
                    f"tracker workbook could not be read: {error}",
                    root=profile_paths.profile_root(root),
                )}
    applications = []
    for row in rows:
        item = {output: _json_value(row.get(column))
                for column, output in _TRACKER_FIELDS.items()}
        applications.append(item)
    return {"ok": True, "status": "Ready", "applications": applications,
            "count": len(applications)}


def summary(root=None) -> dict:
    """Structured tracker summary; missing workbook returns Missing without creating one."""
    path = profile_paths.tracker_path(root)
    if not path.is_file():
        return _missing_tracker(path, root=root)
    result = _tracker_module().summary(path=path)
    return {"ok": True, "status": "Ready", **result}
