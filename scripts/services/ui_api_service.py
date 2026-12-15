"""Small, local UI API adapter over the existing backend services.

This module validates browser-supplied inputs, keeps the active profile root server-side, strips
filesystem paths from responses, and never exposes credentials or secrets. The HTTP server
(`scripts/runtime/ui_server.py`) is a thin transport over this adapter; business logic remains in
the Phase 3-6 services.
"""
from __future__ import annotations

import base64
import binascii
import copy
import re
import tempfile
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from . import (
    answer_bank_service as banks,
    preferences_service as preferences_service,
    privacy,
    profile_service,
    readiness as readiness_service,
    resume_service,
    storage,
    tracker_service,
)

MAX_UPLOAD_BYTES = 10 * 1024 * 1024
_PATH_KEYS = {"root", "profile_root", "profile_dir", "profile_path", "path", "filesystem_path"}
_SANITIZE_DROP_KEYS = {
    "profile_root", "path", "folder", "master_resume", "artifact", "brief",
    "generated_files", "preferences_path", "companies_md", "tracker_path",
}


class UIError(Exception):
    def __init__(self, status: int, message: str, *, code: str = "error", extra=None):
        super().__init__(message)
        self.status = status
        self.message = message
        self.code = code
        self.extra = extra or {}


def _sanitize(value):
    if isinstance(value, dict):
        cleaned = {}
        for key, nested in value.items():
            if key in _SANITIZE_DROP_KEYS:
                continue
            cleaned[key] = _sanitize(nested)
        return cleaned
    if isinstance(value, list):
        return [_sanitize(item) for item in value]
    return value


def _require_object(payload) -> dict:
    if not isinstance(payload, dict):
        raise UIError(400, "request body must be a JSON object", code="invalid_body")
    return payload


def _reject_path_fields(value, prefix="") -> None:
    if isinstance(value, dict):
        for key, nested in value.items():
            key_lower = str(key).strip().lower()
            if key_lower in _PATH_KEYS:
                raise UIError(
                    400,
                    "browser-supplied filesystem paths are not accepted",
                    code="paths_not_allowed",
                )
            _reject_path_fields(nested, f"{prefix}{key}.")
    elif isinstance(value, list):
        for item in value:
            _reject_path_fields(item, prefix)


def _safe_review_artifact(root=None):
    artifact = resume_service.load_review_artifact(root)
    if not isinstance(artifact, dict):
        return None
    source = artifact.get("source_resume") if isinstance(artifact.get("source_resume"), dict) \
        else {}
    return {
        "schema_version": artifact.get("schema_version", 1),
        "status": artifact.get("status", "needs_review"),
        "confirmed": artifact.get("confirmed") is True,
        "created_at": artifact.get("created_at", ""),
        "updated_at": artifact.get("updated_at", ""),
        "source_resume": {
            "filename": source.get("filename", ""),
            "format": source.get("format", ""),
            "sha256": source.get("sha256", ""),
        },
        "extracted": copy.deepcopy(artifact.get("extracted") or {}),
        "not_inferred": list(artifact.get("not_inferred") or []),
        "instructions": artifact.get("instructions", ""),
    }


def _safe_resume_status(root=None) -> dict:
    status = dict(resume_service.resume_status(root))
    status["master_resume_names"] = [path.name for path in
                                     resume_service.list_master_resumes(root)]
    return status


def startup_state(root=None) -> dict:
    """Resolve the first screen from the existing readiness/profile services without writing."""
    read = profile_service.read_profile(root)
    if not read["exists"]:
        report = _sanitize(readiness_service.build_readiness_report(root))
        return {
            "ok": True,
            "screen": "onboarding",
            "step": "welcome",
            "reason": "profile is not initialized yet",
            "message": "Initialize your local profile to get started. Nothing is created until "
                       "you explicitly continue.",
            "profile_exists": False,
            "profile_status": "Missing",
            "profile_ready": False,
            "resume_ready": False,
            "onboarding_complete": False,
            "readiness": report,
        }
    if not read["valid"]:
        errors = list(read.get("errors", []))
        return {
            "ok": True,
            "screen": "recovery",
            "step": "recovery",
            "reason": "profile.json is invalid",
            "message": "Your local profile could not be read safely. Existing data was not "
                       "overwritten. Review the errors below or fix the profile before continuing.",
            "profile_exists": True,
            "profile_status": "Invalid",
            "profile_ready": False,
            "resume_ready": False,
            "onboarding_complete": False,
            "errors": errors,
            "next_steps": [
                "Inspect profile.json under your profile root for malformed JSON or invalid "
                "field types.",
                "If you have a backup, restore only your own files; legacy data is never "
                "migrated automatically.",
                "Reload this page after fixing the problem; no files are overwritten by startup.",
            ],
            "readiness": _sanitize(readiness_service.build_readiness_report(root)),
        }

    report = _sanitize(readiness_service.build_readiness_report(root))
    operations = report.get("operations", {})
    profile_ready = operations.get("profile", {}).get("status") == "Ready"
    resume_ready = operations.get("resume_tailoring", {}).get("status") == "Ready"
    resume_status = _safe_resume_status(root)
    if resume_status.get("unconfirmed_review"):
        step, screen = "review", "onboarding"
        message = "A resume review is waiting for your confirmation."
    elif not resume_status.get("present"):
        step, screen = "resume", "onboarding"
        message = "Upload your master resume to begin onboarding."
    elif not profile_ready:
        step, screen = "profile", "onboarding"
        message = "Complete the required profile details before continuing."
    elif not resume_ready:
        step, screen = "resume", "onboarding"
        message = "Your master resume needs review or confirmation."
    else:
        step, screen = "dashboard", "main"
        message = "Your profile is ready. Welcome to Job Agent."
    return {
        "ok": True,
        "screen": screen,
        "step": step,
        "reason": message,
        "message": message,
        "profile_exists": True,
        "profile_status": read["status"],
        "profile_ready": profile_ready,
        "resume_ready": resume_ready,
        "onboarding_complete": screen == "main",
        "resume_status": resume_status,
        "readiness": report,
    }


def initialize_onboarding(root=None) -> dict:
    profile_result = profile_service.initialize_profile(root)
    bank_result = banks.initialize(root=root)
    pref_result = preferences_service.initialize_preferences(root)
    ok = bool(profile_result.get("ok") and bank_result.get("ok") and pref_result.get("ok"))
    return {
        "ok": ok,
        "profile": _sanitize(profile_result),
        "answer_bank": _sanitize(bank_result),
        "preferences": _sanitize(pref_result),
        "startup": startup_state(root),
    }


def get_profile(root=None) -> dict:
    read = profile_service.read_profile(root)
    if not read["exists"]:
        return {"ok": True, "exists": False, "valid": False, "profile": None,
                "errors": [], "warnings": []}
    if not read["valid"]:
        return {"ok": True, "exists": True, "valid": False, "profile": None,
                "errors": list(read.get("errors", [])),
                "warnings": list(read.get("warnings", []))}
    validation = _sanitize(profile_service.validate_profile(read["profile"], root=root))
    return {
        "ok": True,
        "exists": True,
        "valid": True,
        "profile": read["profile"],
        "validation": validation,
        "completeness": profile_service.completeness(read["profile"], root=root),
    }


def save_profile(payload, root=None) -> dict:
    payload = _require_object(payload)
    _reject_path_fields(payload)
    profile = payload.get("profile") if set(payload) == {"profile"} else payload
    if not isinstance(profile, dict):
        raise UIError(400, "profile must be a JSON object", code="invalid_profile")
    _reject_path_fields(profile)
    validation = profile_service.validate_profile(profile, root=root)
    if not validation["valid"]:
        raise UIError(400, "profile validation failed", code="invalid_profile",
                      extra={"details": {"errors": validation["errors"],
                                         "warnings": validation["warnings"]}})
    saved = profile_service.save_profile(profile, root)
    if not saved.get("ok"):
        raise UIError(400, saved.get("error", "could not save profile"),
                      extra={"details": {"errors": saved.get("errors", [])}})
    return {"ok": True, "profile": saved["profile"],
            "validation": _sanitize(profile_service.validate_profile(saved["profile"],
                                                                    root=root)),
            "startup": startup_state(root)}


def get_readiness(root=None) -> dict:
    return {"ok": True, "readiness": _sanitize(
        readiness_service.build_readiness_report(root)
    )}


def get_resume_status(root=None) -> dict:
    return {"ok": True, "resume": _safe_resume_status(root)}


def upload_resume(payload, root=None, max_bytes: int = MAX_UPLOAD_BYTES) -> dict:
    payload = _require_object(payload)
    _reject_path_fields(payload)
    filename = payload.get("filename")
    content_b64 = payload.get("content")
    if not isinstance(filename, str) or not filename.strip():
        raise UIError(400, "resume filename is required", code="invalid_filename")
    filename = filename.strip()
    if (filename != Path(filename).name or "/" in filename or "\\" in filename
            or filename in (".", "..") or "\x00" in filename or ".." in filename):
        raise UIError(400, "filename must be a plain file name without paths",
                      code="invalid_filename")
    suffix = Path(filename).suffix.lower()
    if suffix not in resume_service.SUPPORTED_EXTENSIONS:
        raise UIError(
            400,
            "unsupported file type; upload PDF, DOCX, TXT, or MD",
            code="invalid_file_type",
        )
    if not isinstance(content_b64, str) or not content_b64.strip():
        raise UIError(400, "file content is required", code="invalid_content")
    try:
        raw = base64.b64decode(content_b64, validate=True)
    except (binascii.Error, ValueError):
        raise UIError(400, "file content is not valid base64", code="invalid_content")
    if not raw:
        raise UIError(400, "uploaded file is empty", code="invalid_content")
    if len(raw) > max_bytes:
        raise UIError(413, f"file is too large (maximum {max_bytes} bytes)", code="file_too_large")
    with tempfile.TemporaryDirectory(prefix="job-agent-upload-") as temp_dir:
        source = Path(temp_dir) / filename
        source.write_bytes(raw)
        result = resume_service.create_review_artifact(source, root)
    if not result.get("ok"):
        error = str(result.get("error", "could not process resume"))
        status = 409 if ("existing" in error or "confirmed" in error) else 400
        raise UIError(status, error, code="resume_setup_failed",
                      extra={"details": _sanitize(result)})
    return {
        "ok": True,
        "status": "needs_review",
        "requires_review": True,
        "confirmed": False,
        "master_resume_created": bool(result.get("master_resume_created")),
        "extracted": result.get("extracted", {}),
        "resume": _safe_resume_status(root),
    }


def get_resume_review(root=None) -> dict:
    artifact = _safe_review_artifact(root)
    return {
        "ok": True,
        "present": artifact is not None,
        "artifact": artifact,
        "extracted": copy.deepcopy(artifact["extracted"]) if artifact else None,
        "resume": _safe_resume_status(root),
    }


def update_resume_review(payload, root=None) -> dict:
    payload = _require_object(payload)
    _reject_path_fields(payload)
    if set(payload) == {"extracted"}:
        extracted = payload["extracted"]
    else:
        extracted = payload
    if not isinstance(extracted, dict):
        raise UIError(400, "extracted review data must be an object",
                      code="invalid_review")
    result = resume_service.update_review_artifact(extracted, root=root)
    if not result.get("ok"):
        raise UIError(400, str(result.get("error", "could not update review")),
                      code="invalid_review")
    return {"ok": True, "status": "needs_review", "confirmed": False,
            "artifact": _safe_review_artifact(root)}


def confirm_resume(payload, root=None) -> dict:
    payload = _require_object(payload)
    _reject_path_fields(payload)
    if payload.get("approve") is not True:
        raise UIError(400, "explicit confirmation is required before saving profile data",
                      code="confirmation_required")
    result = resume_service.confirm_review(root=root, approve=True)
    if not result.get("ok"):
        raise UIError(400, str(result.get("error", "could not confirm resume")),
                      code="confirm_failed")
    return {"ok": True, "confirmed": True,
            "saved_sections": result.get("saved_sections", []),
            "startup": startup_state(root)}


def list_answers(root=None, status: str | None = None) -> dict:
    if status is not None and status not in banks.VALID_STATUSES:
        raise UIError(400, "unknown answer status filter", code="invalid_status")
    entries = banks.list_answers(root=root, status=status, include_answers=True)
    summary = _sanitize(banks.summary(root=root))
    return {"ok": True, "answers": entries, "summary": summary}


def add_answer(payload, root=None) -> dict:
    payload = _require_object(payload)
    _reject_path_fields(payload)
    question = payload.get("question")
    answer = payload.get("answer")
    if not isinstance(question, str) or not isinstance(answer, str):
        raise UIError(400, "question and answer must be strings", code="invalid_answer")
    result = banks.add_question(question, answer, root=root)
    if not result.get("ok"):
        raise UIError(400, str(result.get("error", "could not add answer")),
                      code="invalid_answer")
    entry = next((item for item in banks.list_answers(root=root)
                  if item["question"] == result["question"]), None)
    return {"ok": True, "answer": entry or _sanitize(result)}


def update_answer(payload, root=None) -> dict:
    payload = _require_object(payload)
    _reject_path_fields(payload)
    question = payload.get("question")
    answer = payload.get("answer")
    if not isinstance(question, str) or not isinstance(answer, str):
        raise UIError(400, "question and answer must be strings", code="invalid_answer")
    result = banks.update_answer(question, answer, root=root)
    if not result.get("ok"):
        raise UIError(404 if "not found" in str(result.get("error")) else 400,
                      str(result.get("error", "could not update answer")),
                      code="invalid_answer")
    entry = next((item for item in banks.list_answers(root=root)
                  if item["question"] == result["question"]), None)
    return {"ok": True, "answer": entry or _sanitize(result)}


def delete_answer(payload, root=None) -> dict:
    payload = _require_object(payload)
    _reject_path_fields(payload)
    question = payload.get("question")
    if not isinstance(question, str):
        raise UIError(400, "question is required", code="invalid_answer")
    result = banks.delete_answer(question, root=root)
    if not result.get("ok"):
        raise UIError(404 if "not found" in str(result.get("error")) else 400,
                      str(result.get("error", "could not delete answer")),
                      code="invalid_answer")
    return {"ok": True, "deleted": result["deleted"],
            "answer_count": result["answer_count"]}


def approve_answer(payload, root=None) -> dict:
    payload = _require_object(payload)
    _reject_path_fields(payload)
    question = payload.get("question")
    if not isinstance(question, str):
        raise UIError(400, "question is required", code="invalid_answer")
    result = banks.approve_answer(question, root=root)
    if not result.get("ok"):
        raise UIError(400, str(result.get("error", "could not approve answer")),
                      code="approval_failed",
                      extra={"details": _sanitize(result)})
    entry = next((item for item in banks.list_answers(root=root)
                  if item["question"] == result["question"]), None)
    return {"ok": True, "answer": entry or _sanitize(result)}


def revoke_answer(payload, root=None) -> dict:
    payload = _require_object(payload)
    _reject_path_fields(payload)
    question = payload.get("question")
    if not isinstance(question, str):
        raise UIError(400, "question is required", code="invalid_answer")
    result = banks.revoke_approval(question, root=root)
    if not result.get("ok"):
        raise UIError(404 if "not found" in str(result.get("error")) else 400,
                      str(result.get("error", "could not revoke approval")),
                      code="invalid_answer")
    entry = next((item for item in banks.list_answers(root=root)
                  if item["question"] == result["question"]), None)
    return {"ok": True, "answer": entry or _sanitize(result)}


def get_preferences(root=None) -> dict:
    prefs = preferences_service.load_preferences(root)
    return {"ok": True, "preferences": prefs,
            "validation": preferences_service.validate_preferences(prefs, root=root)}


def save_preferences(payload, root=None) -> dict:
    payload = _require_object(payload)
    _reject_path_fields(payload)
    prefs = payload.get("preferences") if set(payload) == {"preferences"} else payload
    if not isinstance(prefs, dict):
        raise UIError(400, "preferences must be a JSON object", code="invalid_preferences")
    validation = preferences_service.validate_preferences(prefs, root=root)
    if not validation["valid"]:
        raise UIError(400, "preference validation failed", code="invalid_preferences",
                      extra={"details": {"errors": validation["errors"],
                                         "warnings": validation["warnings"]}})
    saved = preferences_service.save_preferences(prefs, root=root)
    if not saved.get("ok"):
        raise UIError(400, str(saved.get("error", "could not save preferences")),
                      extra={"details": {"errors": saved.get("errors", [])}})
    return {"ok": True, "preferences": saved["preferences"],
            "validation": preferences_service.validate_preferences(saved["preferences"],
                                                                   root=root)}


def initialize_tracker(root=None) -> dict:
    result = tracker_service.initialize_tracker(root)
    if not result.get("ok"):
        raise UIError(400, str(result.get("error", "could not initialize tracker")),
                      code="tracker_failed")
    return {"ok": True, "tracker": _sanitize(result),
            "readiness": _sanitize(readiness_service.build_readiness_report(root))}


def dispatch(method: str, path: str, payload=None, *, root=None,
             max_upload_bytes: int = MAX_UPLOAD_BYTES) -> tuple[int, dict]:
    """Route one local API request and return (HTTP status, JSON payload)."""
    try:
        method = method.upper()
        parsed = urlsplit(str(path or "/"))
        route = parsed.path.rstrip("/") or "/"
        query = parse_qs(parsed.query)
        if method == "GET":
            if route == "/api/health":
                return 200, {"ok": True, "status": "ok"}
            if route == "/api/startup":
                return 200, startup_state(root)
            if route == "/api/profile":
                return 200, get_profile(root)
            if route == "/api/readiness":
                return 200, get_readiness(root)
            if route == "/api/resume/status":
                return 200, get_resume_status(root)
            if route == "/api/resume/review":
                return 200, get_resume_review(root)
            if route == "/api/answers":
                status = query.get("status", [None])[0]
                return 200, list_answers(root, status=status)
            if route == "/api/preferences":
                return 200, get_preferences(root)
            raise UIError(404, "not found", code="not_found")
        if method == "POST":
            if route == "/api/onboarding/init":
                return 200, initialize_onboarding(root)
            if route == "/api/resume/upload":
                return 200, upload_resume(payload, root, max_bytes=max_upload_bytes)
            if route == "/api/resume/confirm":
                return 200, confirm_resume(payload, root)
            if route == "/api/answers":
                return 200, add_answer(payload, root)
            if route == "/api/answers/approve":
                return 200, approve_answer(payload, root)
            if route == "/api/answers/revoke":
                return 200, revoke_answer(payload, root)
            if route == "/api/tracker/init":
                return 200, initialize_tracker(root)
            raise UIError(404, "not found", code="not_found")
        if method == "PUT":
            if route == "/api/resume/review":
                return 200, update_resume_review(payload, root)
            if route == "/api/profile":
                return 200, save_profile(payload, root)
            if route == "/api/preferences":
                return 200, save_preferences(payload, root)
            if route == "/api/answers":
                return 200, update_answer(payload, root)
            raise UIError(404, "not found", code="not_found")
        if method == "DELETE":
            if route == "/api/answers":
                return 200, delete_answer(payload, root)
            raise UIError(404, "not found", code="not_found")
        raise UIError(405, "method not allowed", code="method_not_allowed")
    except UIError as error:
        response = {"ok": False, "error": error.message, "code": error.code}
        response.update(error.extra)
        return error.status, privacy.redact_secrets(response)
    except Exception:
        return 500, {"ok": False, "error": "internal server error", "code": "internal_error"}
