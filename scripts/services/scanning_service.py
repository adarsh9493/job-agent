"""Scan company career boards using the existing `fresh_scan` adapters.

No network work happens on import. There is no approved-company whitelist:
company selection is either an explicit caller argument or every
built-in/profile-defined board. Legacy ``companies.md``/``companies.json``
files are ignored by scanning. Companies without a scanner adapter are reported as
unsearched rather than silently skipped, and a failure on one company never stops the others.

Each company source keeps bounded request diagnostics and a persisted last-successful-check
record in `<profile>/runtime/scan_status.json` so a temporary board failure does not erase when
the source last worked. No record is fabricated: unknown dates and malformed postings are counted
and skipped instead of being guessed into fresh jobs.
"""
from __future__ import annotations

import copy
import hashlib
import inspect
import json
import os
import re
import sys
import tempfile
import threading
import time
import urllib.parse
from datetime import datetime
from pathlib import Path

_RUNTIME = Path(__file__).resolve().parents[1] / "runtime"
_SCAN = Path(__file__).resolve().parents[1] / "scan"
for _entry in (str(_RUNTIME), str(_SCAN)):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

import profile_paths  # noqa: E402
from . import job_normalization, preferences_service, privacy, storage  # noqa: E402

STATUS_SCHEMA_VERSION = 1
_MAX_DIAGNOSTIC_ITEMS = 10
SCAN_TIME_BUDGET_SECONDS = 120.0


def _fresh_scan():
    import fresh_scan  # noqa: E402
    return fresh_scan


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _company_key(name: str) -> str:
    return job_normalization.company_key(name)


# Profile-defined boards may only use generic token/host adapter types whose
# endpoints are fixed templates in fresh_scan (no arbitrary URL fetching and
# no company-specific cracked APIs).
PROFILE_BOARD_TYPES = {
    "greenhouse": {"token"},
    "lever": {"token"},
    "ashby": {"token"},
    "smartrecruiters": {"token"},
    "workday": {"host", "tenant", "site"},
    "successfactors_rss": {"base"},
}
_TOKEN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._\-]*$")
_HOST_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.\-]*[A-Za-z0-9]$|^[A-Za-z0-9]$")


def _validate_board_spec(company_label: str, spec, warnings: list) -> dict | None:
    prefix = f"job-boards.json: {company_label}"
    if not isinstance(spec, dict):
        warnings.append(f"{prefix}: board spec must be an object; skipped")
        return None
    board_type = str(spec.get("type") or "").strip()
    if board_type not in PROFILE_BOARD_TYPES:
        warnings.append(f"{prefix}: unsupported board type {board_type!r}; skipped")
        return None
    allowed = PROFILE_BOARD_TYPES[board_type] | {"type"}
    unknown_keys = sorted(set(spec) - allowed)
    if unknown_keys:
        warnings.append(f"{prefix}: unsupported spec field(s) {', '.join(unknown_keys)}; skipped")
        return None
    cleaned = {"type": board_type}
    for field in sorted(PROFILE_BOARD_TYPES[board_type]):
        value = spec.get(field)
        if not isinstance(value, str) or not value.strip():
            warnings.append(f"{prefix}: {board_type} spec requires non-empty {field!r}; skipped")
            return None
        value = value.strip()
        if field == "token" and not _TOKEN_RE.fullmatch(value):
            warnings.append(f"{prefix}: invalid token {value!r}; skipped")
            return None
        if field in ("host", "tenant", "site") and not _TOKEN_RE.fullmatch(value.replace(".", "")) \
                and field != "host":
            warnings.append(f"{prefix}: invalid {field} {value!r}; skipped")
            return None
        if field == "host" and not _HOST_RE.fullmatch(value):
            warnings.append(f"{prefix}: invalid host {value!r}; skipped")
            return None
        if field == "base":
            parsed = urllib.parse.urlparse(value)
            if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
                warnings.append(f"{prefix}: base must be an https URL without credentials; skipped")
                return None
            value = value.rstrip("/")
        cleaned[field] = value
    return cleaned


def load_profile_boards(root=None) -> tuple[dict, dict, list]:
    """Load validated profile-defined boards from secrets/preferences/job-boards.json.

    Returns (boards, fixes, warnings) keyed by normalized company key.
    Invalid entries are skipped with warnings; valid siblings still load.
    Registration only makes a board scannable; discovery filtering is by
    configured target titles and nationwide-US location, never by company.
    """
    path = profile_paths.job_boards_path(root)
    if not path.is_file():
        return {}, {}, []
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as error:
        return {}, {}, [f"job-boards.json: could not be read ({error}); ignoring profile boards"]
    if not isinstance(data, dict):
        return {}, {}, ["job-boards.json: top level must be an object; ignoring profile boards"]
    warnings: list[str] = []
    if data.get("version") not in (None, 1):
        warnings.append(
            f"job-boards.json: unsupported version {data.get('version')!r}; ignoring profile boards"
        )
        return {}, {}, warnings

    def _load_section(section_name: str) -> dict:
        section = data.get(section_name) or {}
        if not isinstance(section, dict):
            warnings.append(f"job-boards.json: {section_name!r} must be an object; ignored")
            return {}
        loaded: dict[str, list] = {}
        for company_label in sorted(section, key=str):
            raw_specs = section.get(company_label)
            key = _company_key(str(company_label))
            if not key:
                warnings.append(f"job-boards.json: empty company name in {section_name!r}; skipped")
                continue
            if key in loaded:
                warnings.append(
                    f"job-boards.json: duplicate normalized company {company_label!r} "
                    f"in {section_name!r}; first entry kept"
                )
                continue
            if not isinstance(raw_specs, list) or not raw_specs:
                warnings.append(
                    f"job-boards.json: {company_label}: {section_name} must be a non-empty list; skipped"
                )
                continue
            specs = []
            for spec in raw_specs:
                cleaned = _validate_board_spec(str(company_label), spec, warnings)
                if cleaned is not None:
                    specs.append(cleaned)
            if specs:
                loaded[key] = specs
        return loaded

    boards = _load_section("boards")
    fixes = _load_section("fixes")
    return boards, fixes, warnings


def effective_board_specs(module, company: str, root=None, profile_boards=None) -> tuple[list, list]:
    """Merged specs for one company: profile definitions override built-ins
    per company (boards and fixes separately); built-ins are never mutated."""
    key = _company_key(company)
    warnings: list[str] = []
    if profile_boards is None:
        boards, fixes, warnings = load_profile_boards(root)
    else:
        boards, fixes = profile_boards
    builtin_boards = copy.deepcopy(list(getattr(module, "BOARDS", {}).get(key, []) or []))
    builtin_fixes = copy.deepcopy(list(getattr(module, "BOARD_FIXES", {}).get(key, []) or []))
    primary = copy.deepcopy(boards.get(key)) if key in boards else builtin_boards
    fallback = copy.deepcopy(fixes.get(key)) if key in fixes else builtin_fixes
    return list(primary or []) + list(fallback or []), warnings


def available_board_keys(root=None, scanner=None) -> list[str]:
    """All scannable company keys: built-in registries plus profile-defined boards/fixes.

    Offline registry lookup only (no network). Order: built-ins in registry order,
    then profile-only keys in sorted order. Used for default scans and readiness.
    """
    module = scanner or _fresh_scan()
    keys: list[str] = []
    seen: set[str] = set()
    for key in list(getattr(module, "BOARDS", {}) or {}) \
            + list(getattr(module, "BOARD_FIXES", {}) or {}):
        if key and key not in seen:
            seen.add(key)
            keys.append(str(key))
    boards, fixes, _warnings = load_profile_boards(root)
    for key in sorted([*boards.keys(), *fixes.keys()]):
        if key and key not in seen:
            seen.add(key)
            keys.append(str(key))
    return keys


def _resolve_scan_names(root=None, companies=None, scanner=None):
    """Resolve which companies to scan.

    Returns ``(names, filter_active, error)``. ``filter_active`` is always
    False and ``error`` always None: there is no company whitelist. An
    explicit ``companies`` argument is used verbatim (``[]`` stays empty);
    otherwise every available board is scanned. Legacy company files are
    never consulted.
    """
    if companies is not None:
        names = list(companies)
        return names, False, None
    return available_board_keys(root, scanner=scanner), False, None


def _describe(spec: dict) -> str:
    label = str(spec.get("type") or "board")
    target = (spec.get("token") or spec.get("host") or spec.get("base")
              or spec.get("org") or "")
    return f"{label}:{target}" if target else label


def _status_path(root=None) -> Path:
    return profile_paths.runtime_dir(root) / "scan_status.json"


def _preserve_corrupt_scan_status_locked(path: Path) -> str:
    try:
        raw = Path(path).read_bytes()
        digest = hashlib.sha1(raw).hexdigest()[:8]
        backup = Path(path).with_name(f"{Path(path).stem}.corrupt-{digest}{Path(path).suffix}")
        if backup.exists():
            return str(backup)
        handle, temporary = tempfile.mkstemp(
            dir=str(Path(path).parent), prefix=f".{Path(path).stem}-", suffix=".corrupt.tmp"
        )
        try:
            with os.fdopen(handle, "wb") as stream:
                stream.write(raw)
            os.replace(temporary, backup)
        finally:
            if os.path.exists(temporary):
                os.unlink(temporary)
        return str(backup)
    except OSError:
        return ""


def _read_scan_status(path: Path, *, lock_held: bool = False) -> dict:
    default = {"schema_version": STATUS_SCHEMA_VERSION, "companies": {}}
    data = storage.read_json(path, default=None)
    if isinstance(data, dict) and isinstance(data.get("companies"), dict):
        return data
    if not path.is_file():
        return default
    if lock_held:
        _preserve_corrupt_scan_status_locked(path)
    else:
        with storage.file_lock(path):
            data = storage.read_json(path, default=None)
            if isinstance(data, dict) and isinstance(data.get("companies"), dict):
                return data
            if path.is_file():
                _preserve_corrupt_scan_status_locked(path)
    return default


def load_scan_status(root=None) -> dict:
    """Read persisted per-company scan history without creating files."""
    path = _status_path(root)
    if not path.is_file():
        return {"schema_version": STATUS_SCHEMA_VERSION, "companies": {}}
    return _read_scan_status(path)


def _history_view(stored: dict | None) -> dict:
    stored = stored if isinstance(stored, dict) else {}
    return {
        "last_checked_at": stored.get("last_checked_at", ""),
        "last_scan_state": stored.get("last_scan_state", ""),
        "last_status": stored.get("last_status", ""),
        "last_message": stored.get("last_message", ""),
        "last_error": stored.get("last_error", ""),
        "last_success_at": stored.get("last_success_at", ""),
        "last_success_state": stored.get("last_success_state", ""),
        "last_success_posting_count": stored.get("last_success_posting_count", 0),
        "last_partial_at": stored.get("last_partial_at", ""),
        "last_partial_state": stored.get("last_partial_state", ""),
        "last_partial_posting_count": stored.get("last_partial_posting_count", 0),
        "last_sources": stored.get("sources", {}),
    }


def adapter_info(company: str, scanner=None, history: dict | None = None, root=None) -> dict:
    """Return scanner adapter metadata for one company without network calls."""
    module = scanner or _fresh_scan()
    key = _company_key(company)
    specs, _warnings = effective_board_specs(module, company, root=root)
    stored = history if isinstance(history, dict) else {}
    if isinstance(stored.get("companies"), dict):
        stored = stored["companies"].get(key)
    info = {
        "company": company,
        "company_key": key,
        "adapter": _describe(specs[0]) if specs else "",
        "supported": bool(specs),
        "spec_count": len(specs),
    }
    info.update(_history_view(stored))
    return info


def company_scanner_info(root=None, companies=None, scanner=None) -> list[dict]:
    """Scanner adapter availability + last known source status (no network calls).

    With no explicit ``companies``, every available board is reported.
    """
    names, _filter_active, error = _resolve_scan_names(root, companies, scanner=scanner)
    if error:
        return []
    history = load_scan_status(root) if root is not None else {}
    return [adapter_info(name, scanner=scanner, history=history, root=root) for name in names]


def _fetch_spec(fetch_fn, spec: dict, diag: dict, target_titles=None):
    """Call a board fetcher, forwarding diagnostics/target titles when supported."""
    try:
        parameters = inspect.signature(fetch_fn).parameters
    except (TypeError, ValueError):
        parameters = {}
    kwargs = {}
    if "diagnostics" in parameters:
        kwargs["diagnostics"] = diag
    if "target_titles" in parameters:
        kwargs["target_titles"] = target_titles
    return fetch_fn(spec, **kwargs)


def _attempt_summary(spec: dict, status: str, diag: dict, *, message: str = "",
                     posting_count: int = 0) -> dict:
    last_error = diag.get("last_error") if isinstance(diag.get("last_error"), dict) else {}
    return {
        "adapter": _describe(spec),
        "status": status,
        "message": message,
        "error_type": last_error.get("error_type", ""),
        "error": last_error.get("message", ""),
        "request_count": int(diag.get("request_count") or 0),
        "retry_count": int(diag.get("retry_count") or 0),
        "issues": list(diag.get("issues") or [])[:_MAX_DIAGNOSTIC_ITEMS],
        "warnings": list(diag.get("warnings") or [])[:_MAX_DIAGNOSTIC_ITEMS],
        "partial": bool(diag.get("partial")),
        "posting_count": posting_count,
    }


def _normalize_jobs(jobs, company: str, source: str):
    """Normalize board records, returning (postings, stats). Never invents missing data."""
    postings: list[dict] = []
    malformed = 0
    incomplete = 0
    issue_counts: dict[str, int] = {}
    for raw in jobs:
        if not isinstance(raw, dict):
            malformed += 1
            issue_counts["not_object"] = issue_counts.get("not_object", 0) + 1
            continue
        item, problems = job_normalization.normalize_posting(raw, company=company, source=source)
        if item is None or "missing_title" in problems:
            malformed += 1
            for problem in (problems or ["missing_title"]):
                issue_counts[problem] = issue_counts.get(problem, 0) + 1
            continue
        for problem in problems:
            issue_counts[problem] = issue_counts.get(problem, 0) + 1
        record_incomplete = False
        if not item.get("posted"):
            record_incomplete = True
            issue_counts["missing_posted_date"] = issue_counts.get("missing_posted_date", 0) + 1
        if any(problem in ("missing_url", "invalid_url") for problem in problems):
            record_incomplete = True
        if record_incomplete:
            incomplete += 1
        postings.append(item)
    stats = {
        "malformed_count": malformed,
        "incomplete_count": incomplete,
        "record_issues": issue_counts,
    }
    return postings, stats


def _update_company_history(existing: dict, record: dict, now: str) -> dict:
    """Merge one scan record into persisted history, preserving last successful check."""
    prior = existing if isinstance(existing, dict) else {}
    sources = dict(prior.get("sources") or {}) if isinstance(prior.get("sources"), dict) else {}
    attempts = record.get("attempts") if isinstance(record.get("attempts"), list) else []
    recorded_sources = record.get("_source_updates") or []
    if not recorded_sources and attempts:
        recorded_sources = [{
            "adapter": attempt.get("adapter", ""),
            "status": attempt.get("status", ""),
            "message": attempt.get("error") or attempt.get("message", ""),
            "posting_count": attempt.get("posting_count", 0),
            "checked_at": now,
        } for attempt in attempts]
    for update in recorded_sources:
        adapter = str(update.get("adapter") or "")
        if not adapter:
            continue
        previous = sources.get(adapter) if isinstance(sources.get(adapter), dict) else {}
        source_state = update.get("status", "")
        successful = source_state in ("success", "empty")
        partial = source_state == "partial"
        source_entry = {
            "last_checked_at": now,
            "last_status": source_state,
            "last_message": update.get("message", ""),
            "last_posting_count": int(update.get("posting_count") or 0),
            "last_success_at": now if successful else previous.get("last_success_at", ""),
            "last_success_status": source_state if successful
            else previous.get("last_success_status", ""),
            "last_partial_at": now if partial else previous.get("last_partial_at", ""),
            "last_partial_status": source_state if partial
            else previous.get("last_partial_status", ""),
            "last_partial_posting_count": (
                int(update.get("posting_count") or 0) if partial
                else previous.get("last_partial_posting_count", 0)
            ),
        }
        sources[adapter] = source_entry
    scan_state = record.get("scan_state", "")
    successful_company = scan_state in ("success", "empty")
    partial_company = scan_state == "partial"
    last_success_at = now if successful_company else prior.get("last_success_at", "")
    last_success_state = scan_state if successful_company else prior.get("last_success_state", "")
    last_success_count = (int(record.get("posting_count") or 0)
                          if successful_company else prior.get("last_success_posting_count", 0))
    last_partial_at = now if partial_company else prior.get("last_partial_at", "")
    last_partial_state = scan_state if partial_company else prior.get("last_partial_state", "")
    last_partial_count = (int(record.get("posting_count") or 0)
                          if partial_company else prior.get("last_partial_posting_count", 0))
    last_error = str(record.get("last_error") or "")
    if not last_error and record.get("status") == "unreachable":
        last_error = str(record.get("message") or "source unreachable")
    updated = {
        "company": record.get("company", prior.get("company", "")),
        "company_key": record.get("company_key", prior.get("company_key", "")),
        "last_checked_at": now,
        "last_scan_state": scan_state,
        "last_status": record.get("status", ""),
        "last_message": record.get("message", ""),
        "last_error": last_error,
        "posting_count": int(record.get("posting_count") or 0),
        "last_success_at": last_success_at,
        "last_success_state": last_success_state,
        "last_success_posting_count": int(last_success_count or 0),
        "last_partial_at": last_partial_at,
        "last_partial_state": last_partial_state,
        "last_partial_posting_count": int(last_partial_count or 0),
        "sources": sources,
    }
    return updated


def scan_approved_companies(root=None, companies=None, *, fetcher=None,
                            scanner=None, max_workers: int = 4) -> dict:
    """Fetch postings for each resolved company using the existing board adapters.

    Company selection (see :func:`_resolve_scan_names`): an explicit ``companies``
    argument wins; otherwise every built-in/profile board is scanned. There is
    no company whitelist and legacy company files are ignored.

    ``fetcher(spec)`` may be injected for offline tests and must behave like
    ``fresh_scan.fetch_board``: return a list of posting dicts, ``[]`` for a valid empty board,
    or ``None`` when the source could not be successfully read. Optional keyword ``diagnostics``
    is forwarded when the callable supports it.
    """
    module = scanner or _fresh_scan()
    names, filter_active, _config_error = _resolve_scan_names(
        root, companies, scanner=module)
    fetch = fetcher or module.fetch_board
    try:
        _target_titles = [
            t for t in (preferences_service.load_preferences(root).get("target_titles") or [])
            if str(t).strip()
        ]
    except Exception:
        _target_titles = []
    _profile_boards, _profile_fixes, board_config_warnings = load_profile_boards(root)
    checked_at = _now()
    scan_deadline = time.monotonic() + SCAN_TIME_BUDGET_SECONDS

    def scan_one(company: str):
        info = adapter_info(company, scanner=module, root=root)
        key = info["company_key"]
        specs, _spec_warnings = effective_board_specs(
            module, company, root=root,
            profile_boards=(_profile_boards, _profile_fixes),
        )
        record = {
            "company": company,
            "company_key": key,
            "adapter": info["adapter"],
            "status": "",
            "scan_state": "",
            "posting_count": 0,
            "message": "",
            "checked_at": checked_at,
            "malformed_count": 0,
            "incomplete_count": 0,
            "record_issues": {},
            "attempts": [],
            "warnings": [],
            "last_error": "",
        }
        if not specs:
            record["status"] = "unscanned"
            record["scan_state"] = "unsupported"
            record["message"] = ("no automated scanner adapter; search the official careers "
                                 "portal manually")
            return record, []
        errors: list[str] = []
        attempts: list[dict] = []
        for index, spec in enumerate(specs):
            diag = {
                "issues": [], "warnings": [], "request_count": 0,
                "retry_count": 0, "last_error": None, "partial": False,
                "deadline": scan_deadline,
            }
            if time.monotonic() >= scan_deadline:
                diag["last_error"] = {
                    "error_type": "budget_exceeded",
                    "message": "overall scan time budget exceeded",
                }
                error_message = (f"{_describe(spec)}: overall scan time budget exceeded")
                errors.append(error_message)
                attempts.append(_attempt_summary(spec, "failed", diag,
                                                 message=error_message))
                continue
            try:
                jobs = _fetch_spec(fetch, spec, diag, target_titles=_target_titles)
            except Exception as error:  # one board failing never stops the scan
                safe_error = privacy.redact_text(str(error), root=root)
                diag["last_error"] = {"error_type": "exception", "message": safe_error}
                jobs = None
                error_message = f"{_describe(spec)}: {safe_error}"
            else:
                error_message = ""
            diag = privacy.redact_sensitive(diag, root=root)
            if jobs is None:
                last_error = diag.get("last_error") or {}
                safe_last_error = privacy.redact_text(
                    str(last_error.get("message") or "unreachable"), root=root
                )
                error_message = error_message or (
                    f"{_describe(spec)}: {safe_last_error}")
                errors.append(error_message)
                attempts.append(_attempt_summary(spec, "failed", diag,
                                                 message=error_message))
                continue
            if not isinstance(jobs, (list, tuple)):
                error_message = f"{_describe(spec)}: response was not a list of jobs"
                errors.append(error_message)
                diag["last_error"] = {"error_type": "invalid_response",
                                      "message": "response was not a list of jobs"}
                attempts.append(_attempt_summary(spec, "failed", diag,
                                                 message=error_message))
                continue
            source = f"fresh_scan:{spec.get('type', 'board')}"
            postings, stats = _normalize_jobs(list(jobs), company, source)
            partial = bool(diag.get("partial"))
            if stats["malformed_count"] and not postings and index + 1 < len(specs):
                message = (f"{_describe(spec)}: returned {stats['malformed_count']} malformed "
                           "record(s) and no usable postings")
                errors.append(message)
                attempts.append(_attempt_summary(spec, "malformed", diag, message=message))
                continue
            scan_state = ("success" if postings and not partial
                          else "partial" if postings or partial
                          else "malformed" if stats["malformed_count"] else "empty")
            source_status = "partial" if partial else (
                "success" if postings else "empty" if stats["malformed_count"] == 0
                else "malformed")
            attempts.append(_attempt_summary(spec, source_status, diag,
                                             posting_count=len(postings)))
            record["attempts"] = attempts
            if scan_state == "malformed":
                message = (f"source returned malformed records only "
                           f"({stats['malformed_count']} skipped)")
                record.update({
                    "status": "unreachable",
                    "scan_state": "malformed",
                    "adapter": _describe(spec),
                    "message": message,
                    "last_error": message,
                    "malformed_count": stats["malformed_count"],
                    "incomplete_count": stats["incomplete_count"],
                    "record_issues": stats["record_issues"],
                })
                record["warnings"].append(f"{company}: {message}")
                for warning in diag.get("warnings") or []:
                    text = f"{company}: {warning}"
                    if text not in record["warnings"]:
                        record["warnings"].append(text)
                return record, []
            record.update({
                "status": "scanned",
                "scan_state": scan_state,
                "adapter": _describe(spec),
                "posting_count": len(postings),
                "malformed_count": stats["malformed_count"],
                "incomplete_count": stats["incomplete_count"],
                "record_issues": stats["record_issues"],
            })
            if scan_state == "empty":
                record["message"] = "no current postings returned (successful empty scan)"
            elif partial:
                warning_text = "; ".join(diag.get("warnings") or [])
                record["message"] = ("partial source results"
                                     + (f": {warning_text}" if warning_text else ""))
                record["warnings"].append(f"{company}: {record['message']}")
            for warning in diag.get("warnings") or []:
                text = f"{company}: {warning}"
                if text not in record["warnings"]:
                    record["warnings"].append(text)
            if stats["malformed_count"]:
                record["warnings"].append(
                    f"{company}: skipped {stats['malformed_count']} malformed record(s)"
                )
            if stats["incomplete_count"]:
                record["warnings"].append(
                    f"{company}: {stats['incomplete_count']} incomplete record(s) "
                    "(missing/invalid URL or posting date)"
                )
            # Update persisted per-source detail for each attempted adapter.
            source_updates = []
            for attempt in attempts:
                attempt_status = attempt.get("status", "")
                source_updates.append({
                    "adapter": attempt.get("adapter", ""),
                    "status": attempt_status,
                    "message": privacy.redact_text(
                        attempt.get("message") or attempt.get("error") or "", root=root
                    ),
                    "posting_count": int(attempt.get("posting_count") or 0),
                })
            record["_source_updates"] = source_updates
            return record, postings
        record["status"] = "unreachable"
        record["scan_state"] = "failed"
        record["attempts"] = attempts
        record["message"] = "; ".join(errors) or "board unreachable"
        record["last_error"] = record["message"]
        return record, []

    if max_workers and len(names) > 1:
        workers = max(1, min(int(max_workers), len(names)))
        results: list = [None] * len(names)
        cursor = [0]
        lock = threading.Lock()

        def work():
            while True:
                with lock:
                    if cursor[0] >= len(names):
                        return
                    position = cursor[0]
                    cursor[0] += 1
                try:
                    results[position] = scan_one(names[position])
                except Exception as error:
                    safe_error = privacy.redact_text(str(error), root=root)
                    results[position] = ({
                        "company": names[position],
                        "company_key": _company_key(names[position]),
                        "adapter": "",
                        "status": "unreachable",
                        "scan_state": "failed",
                        "posting_count": 0,
                        "message": f"scan failed: {safe_error}",
                        "checked_at": checked_at,
                        "last_error": f"scan failed: {safe_error}",
                        "malformed_count": 0,
                        "incomplete_count": 0,
                        "record_issues": {},
                        "attempts": [],
                        "warnings": [],
                    }, [])

        threads = [threading.Thread(target=work, daemon=True) for _ in range(workers)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
    else:
        results = [scan_one(name) for name in names]

    records: list[dict] = []
    postings: list[dict] = []
    for record, items in results:
        records.append(record)
        postings.extend(items)

    # Merge with persisted history under a lock so concurrent scans do not lose updates.
    def merge_records(stored_companies: dict) -> dict:
        merged = dict(stored_companies or {})
        for record in records:
            key = record.get("company_key", "")
            source_updates = record.pop("_source_updates", [])
            if source_updates:
                record["_source_updates"] = source_updates
            updated = _update_company_history(merged.get(key, {}), record, checked_at)
            if key:
                merged[key] = updated
            record.update(_history_view(updated))
            record.pop("_source_updates", None)
        return merged

    if root is not None:
        status_path = _status_path(root)
        with storage.file_lock(status_path):
            history = _read_scan_status(status_path, lock_held=True)
            stored_companies = merge_records(dict(history.get("companies") or {}))
            storage.write_json(status_path, {
                "schema_version": STATUS_SCHEMA_VERSION,
                "updated_at": checked_at,
                "companies": stored_companies,
            })
    else:
        merge_records({})

    warnings: list[str] = list(board_config_warnings)
    for record in records:
        if record["status"] == "unscanned":
            warnings.append(f"{record['company']}: no automated scanner adapter; not searched")
        elif record["status"] == "unreachable":
            warnings.append(f"{record['company']}: board unreachable ({record['message']})")
        for warning in record.get("warnings") or []:
            if warning not in warnings:
                warnings.append(warning)
    warnings = privacy.redact_sensitive(warnings, root=root)

    scanned = sum(1 for record in records if record["status"] == "scanned")
    unscanned = sum(1 for record in records if record["status"] == "unscanned")
    failed = sum(1 for record in records if record["status"] == "unreachable")
    outcomes = {
        "success": sum(1 for record in records if record.get("scan_state") == "success"),
        "empty": sum(1 for record in records if record.get("scan_state") == "empty"),
        "partial": sum(1 for record in records if record.get("scan_state") == "partial"),
        "malformed": sum(1 for record in records if record.get("scan_state") == "malformed"),
        "failed": sum(1 for record in records if record.get("scan_state") == "failed"),
        "unsupported": sum(1 for record in records
                           if record.get("scan_state") == "unsupported"),
    }
    if not records:
        status = "empty"
    elif outcomes["unsupported"] == len(records):
        status = "unsupported"
    elif failed == len(records):
        status = "error"
    elif scanned == len(records):
        if outcomes["partial"]:
            status = "partial"
        elif outcomes["success"] == 0 and outcomes["empty"] == len(records):
            status = "empty"
        else:
            status = "success"
    elif scanned:
        status = "partial"
    elif failed:
        status = "error"
    else:
        status = "empty"
    return {
        "ok": True,
        "status": status,
        "outcome": {
            "success": status == "success",
            "empty_scan": (status == "empty" and bool(records)
                           and outcomes["empty"] == len(records)),
            "unsupported_only": (bool(records)
                                 and outcomes["unsupported"] == len(records)),
            "partial": status == "partial",
            "failed": status == "error",
            "no_companies": not records,
        },
        "outcomes": outcomes,
        "postings": postings,
        "companies": records,
        "approved_company_count": len(names),
        "company_filter_active": filter_active,
        "scanned_company_count": len(names),
        "scanned_count": scanned,
        "unscanned_count": unscanned,
        "failed_count": failed,
        "empty_count": outcomes["empty"],
        "malformed_count": sum(int(record.get("malformed_count") or 0)
                               for record in records),
        "incomplete_count": sum(int(record.get("incomplete_count") or 0)
                                for record in records),
        "posting_count": len(postings),
        "warnings": warnings,
        "board_config_warnings": privacy.redact_sensitive(
            list(board_config_warnings), root=root
        ),
    }
