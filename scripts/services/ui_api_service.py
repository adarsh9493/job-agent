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
from urllib.parse import parse_qs, quote, unquote, urlsplit

from . import (
    answer_bank_service as banks,
    job_normalization,
    preferences_service as preferences_service,
    privacy,
    profile_service,
    questionnaire_service,
    readiness as readiness_service,
    resume_service,
    scanning_service,
    storage,
    tracker_service,
    unified_answer_service,
    workflow_service,
)

MAX_UPLOAD_BYTES = 10 * 1024 * 1024
MAX_JD_CHARS = 200_000
MAX_DOCUMENT_BYTES = 50 * 1024 * 1024
MAX_QUESTION_CHARS = 500
MAX_ANSWER_CHARS = 5000
MAX_NOTE_CHARS = 2000
_PATH_KEYS = {"root", "profile_root", "profile_dir", "profile_path", "path", "filesystem_path"}
_SANITIZE_DROP_KEYS = {
    "profile_root", "path", "folder", "master_resume", "artifact", "brief",
    "generated_files", "preferences_path", "companies_md", "tracker_path",
    "jd_path", "job_folder", "confirmation_file", "job_description", "match_analysis",
    "tailoring_brief",
}
_KEY_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,150}$")
_ABSOLUTE_PATH_RE = re.compile(r"[A-Za-z]:\\[^\r\n\"']*")


class UIError(Exception):
    def __init__(self, status: int, message: str, *, code: str = "error", extra=None):
        super().__init__(message)
        self.status = status
        self.message = message
        self.code = code
        self.extra = extra or {}


def _sanitize(value, root=None):
    if isinstance(value, dict):
        cleaned = {}
        for key, nested in value.items():
            if key in _SANITIZE_DROP_KEYS:
                continue
            cleaned[key] = _sanitize(nested, root=root)
        return cleaned
    if isinstance(value, list):
        return [_sanitize(item, root=root) for item in value]
    if isinstance(value, str):
        return privacy.redact_text(value, root=root)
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
        "confirmed_at": artifact.get("confirmed_at", ""),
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
        report = _sanitize(readiness_service.build_readiness_report(root), root=root)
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
            "readiness": _sanitize(readiness_service.build_readiness_report(root), root=root),
        }

    report = _sanitize(readiness_service.build_readiness_report(root), root=root)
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
        "profile": _sanitize(profile_result, root=root),
        "answer_bank": _sanitize(bank_result, root=root),
        "preferences": _sanitize(pref_result, root=root),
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
    validation = _sanitize(profile_service.validate_profile(read["profile"], root=root), root=root)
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
                                                                    root=root), root=root),
            "startup": startup_state(root)}


def get_readiness(root=None) -> dict:
    return {"ok": True, "readiness": _sanitize(
        readiness_service.build_readiness_report(root)
    , root=root)}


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
                      extra={"details": _sanitize(result, root=root)})
    return {
        "ok": True,
        "status": "needs_review",
        "requires_review": True,
        "confirmed": False,
        "master_resume_created": bool(result.get("master_resume_created")),
        "replaced_pending": bool(result.get("replaced_pending")),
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


def list_answers(root=None, status: str | None = None, unlinked: bool = False) -> dict:
    if status is not None and status not in banks.VALID_STATUSES:
        raise UIError(400, "unknown answer status filter", code="invalid_status")
    entries = banks.list_answers(root=root, status=status, include_answers=True)
    summary = _sanitize(banks.summary(root=root), root=root)
    if unlinked:
        entries = [
            entry for entry in entries
            if not questionnaire_service.answer_bank_entry_is_catalog_linked(entry)
        ]
        counts = {name: 0 for name in banks.VALID_STATUSES}
        for entry in entries:
            entry_status = entry.get("status")
            if entry_status in counts:
                counts[entry_status] += 1
        summary = {
            **summary,
            "answer_count": len(entries),
            "approved_count": counts.get(banks.STATUS_APPROVED, 0),
            "needs_review_count": counts.get(banks.STATUS_NEEDS_REVIEW, 0),
            "restricted_count": counts.get(banks.STATUS_RESTRICTED, 0),
        }
    return {"ok": True, "answers": entries, "summary": summary}


def list_unified_answers(root=None, query=None) -> dict:
    query = query or {}
    status = query.get("status", [None])[0]
    if status is not None and status not in (banks.VALID_STATUSES + ("unanswered",)):
        raise UIError(400, "unknown answer status filter", code="invalid_status")
    include_profile = _query_bool(query, "include_profile", True)
    include_application = _query_bool(query, "include_application", False)
    include_missing_profile = _query_bool(query, "include_missing_profile", False)
    application_key = query.get("application_key", [None])[0] or None
    result = unified_answer_service.list_answers(
        root=root, include_global=True, include_profile=include_profile,
        include_application=include_application, application_key=application_key,
        include_missing_profile=include_missing_profile, status=status,
        include_answers=True,
    )
    return _sanitize(result, root=root)


def approve_profile_answer_action(payload, root=None) -> dict:
    payload = _require_object(payload)
    _reject_path_fields(payload)
    _require_only_fields(payload, {"question_id"})
    question_id = _require_text(payload, "question_id", 200)
    result = unified_answer_service.approve_profile_fact(question_id, root=root)
    if not result.get("ok"):
        code = result.get("code") or "approval_failed"
        status = 404 if code == "unknown_question" else 400
        raise UIError(status, str(result.get("error") or "could not approve profile-backed fact"),
                      code=code, extra={"details": _sanitize(result, root=root)})
    return _sanitize(result, root=root)


def revoke_profile_answer_action(payload, root=None) -> dict:
    payload = _require_object(payload)
    _reject_path_fields(payload)
    _require_only_fields(payload, {"question_id"})
    question_id = _require_text(payload, "question_id", 200)
    result = unified_answer_service.revoke_profile_fact(question_id, root=root)
    if not result.get("ok"):
        code = result.get("code") or "revocation_failed"
        status = 404 if code == "unknown_question" else 400
        raise UIError(status, str(result.get("error") or "could not revoke profile-backed approval"),
                      code=code, extra={"details": _sanitize(result, root=root)})
    return _sanitize(result, root=root)


def add_answer(payload, root=None) -> dict:
    payload = _require_object(payload)
    _reject_path_fields(payload)
    _reject_application_scope_fields(payload)
    _require_only_fields(payload, _ANSWER_WRITE_FIELDS)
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
    return {"ok": True, "answer": entry or _sanitize(result, root=root)}


def update_answer(payload, root=None) -> dict:
    payload = _require_object(payload)
    _reject_path_fields(payload)
    _reject_application_scope_fields(payload)
    _require_only_fields(payload, _ANSWER_WRITE_FIELDS)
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
    return {"ok": True, "answer": entry or _sanitize(result, root=root)}


def delete_answer(payload, root=None) -> dict:
    payload = _require_object(payload)
    _reject_path_fields(payload)
    _require_only_fields(payload, _ANSWER_ACTION_FIELDS)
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
    _require_only_fields(payload, _ANSWER_ACTION_FIELDS)
    question = payload.get("question")
    question_id = payload.get("question_id")
    source_type = payload.get("source_type")
    if isinstance(source_type, str) and source_type not in (
        unified_answer_service.SOURCE_GLOBAL,
        unified_answer_service.SOURCE_PROFILE,
        unified_answer_service.SOURCE_APPLICATION,
    ):
        raise UIError(400, "unknown source_type", code="invalid_source")
    if source_type == unified_answer_service.SOURCE_APPLICATION:
        raise UIError(
            400,
            "application-scoped answers must be approved through the opportunity endpoint",
            code="invalid_source",
        )
    if source_type == unified_answer_service.SOURCE_GLOBAL and question_id is not None:
        raise UIError(400, "conflicting global and profile-fact targeting",
                      code="invalid_source")
    if (isinstance(question, str) and question.strip()
            and isinstance(question_id, str) and question_id.strip()):
        raise UIError(
            400,
            "ambiguous target: supply either question or question_id",
            code="invalid_source",
        )
    if question_id is not None or source_type == unified_answer_service.SOURCE_PROFILE:
        if not isinstance(question_id, str) or not question_id.strip():
            raise UIError(400, "question_id is required", code="invalid_answer")
        result = unified_answer_service.approve_profile_fact(question_id.strip(), root=root)
        if not result.get("ok"):
            code = result.get("code") or "approval_failed"
            status = 404 if code == "unknown_question" else 400
            raise UIError(status, str(result.get("error") or "could not approve answer"),
                          code=code, extra={"details": _sanitize(result, root=root)})
        return _sanitize({"ok": True, "answer": result.get("entry"),
                          "approval": result.get("approval"),
                          "approval_fingerprint": result.get("approval_fingerprint"),
                          "approval_version": result.get("approval_version")}, root=root)
    if not isinstance(question, str):
        raise UIError(400, "question is required", code="invalid_answer")
    result = unified_answer_service.approve_answer(question, root=root)
    if not result.get("ok"):
        raise UIError(400, str(result.get("error", "could not approve answer")),
                      code=result.get("code") or "approval_failed",
                      extra={"details": _sanitize(result, root=root)})
    entry = next((item for item in unified_answer_service.list_global_answers(root=root)["answers"]
                  if item["question"] == result["question"]), None)
    return _sanitize({"ok": True, "answer": entry or result,
                      "approval": result.get("approval"),
                      "approval_fingerprint": result.get("approval_fingerprint"),
                      "approval_version": result.get("approval_version")}, root=root)


def revoke_answer(payload, root=None) -> dict:
    payload = _require_object(payload)
    _reject_path_fields(payload)
    _require_only_fields(payload, _ANSWER_ACTION_FIELDS)
    question = payload.get("question")
    question_id = payload.get("question_id")
    source_type = payload.get("source_type")
    if isinstance(source_type, str) and source_type not in (
        unified_answer_service.SOURCE_GLOBAL,
        unified_answer_service.SOURCE_PROFILE,
        unified_answer_service.SOURCE_APPLICATION,
    ):
        raise UIError(400, "unknown source_type", code="invalid_source")
    if source_type == unified_answer_service.SOURCE_APPLICATION:
        raise UIError(
            400,
            "application-scoped answers must be revoked through the opportunity endpoint",
            code="invalid_source",
        )
    if source_type == unified_answer_service.SOURCE_GLOBAL and question_id is not None:
        raise UIError(400, "conflicting global and profile-fact targeting",
                      code="invalid_source")
    if (isinstance(question, str) and question.strip()
            and isinstance(question_id, str) and question_id.strip()):
        raise UIError(
            400,
            "ambiguous target: supply either question or question_id",
            code="invalid_source",
        )
    if question_id is not None or source_type == unified_answer_service.SOURCE_PROFILE:
        if not isinstance(question_id, str) or not question_id.strip():
            raise UIError(400, "question_id is required", code="invalid_answer")
        result = unified_answer_service.revoke_profile_fact(question_id.strip(), root=root)
        if not result.get("ok"):
            code = result.get("code") or "revocation_failed"
            status = 404 if code == "unknown_question" else 400
            raise UIError(status, str(result.get("error") or "could not revoke approval"),
                          code=code, extra={"details": _sanitize(result, root=root)})
        return _sanitize({"ok": True, "answer": result.get("entry"),
                          "status": result.get("status"),
                          "revoked": result.get("revoked")}, root=root)
    if not isinstance(question, str):
        raise UIError(400, "question is required", code="invalid_answer")
    result = unified_answer_service.revoke_answer(question, root=root)
    if not result.get("ok"):
        raise UIError(404 if "not found" in str(result.get("error")) else 400,
                      str(result.get("error", "could not revoke approval")),
                      code="invalid_answer")
    entry = next((item for item in unified_answer_service.list_global_answers(root=root)["answers"]
                  if item["question"] == result["question"]), None)
    return _sanitize({"ok": True, "answer": entry or result}, root=root)


def get_questionnaire(root=None, query=None) -> dict:
    query = query or {}
    onboarding_only = _query_bool(query, "onboarding_only", True)
    apply_conditions = _query_bool(query, "apply_conditions", True)
    return questionnaire_service.questionnaire_snapshot(
        root=root, onboarding_only=onboarding_only, apply_conditions=apply_conditions
    )


def get_questionnaire_categories(root=None) -> dict:
    return {"ok": True, "categories": questionnaire_service.list_categories()}


def get_questionnaire_category(category_id: str, root=None, query=None) -> dict:
    query = query or {}
    onboarding_only = _query_bool(query, "onboarding_only", False)
    apply_conditions = _query_bool(query, "apply_conditions", True)
    try:
        questions = questionnaire_service.category_questions(
            category_id, root=root, onboarding_only=onboarding_only,
            apply_conditions=apply_conditions,
        )
    except questionnaire_service.QuestionnaireError as error:
        raise UIError(404, str(error), code="unknown_category")
    category = next(
        (item for item in questionnaire_service.list_categories()
         if item["id"] == category_id), None
    )
    return _sanitize({
        "ok": True,
        "category": category,
        "questions": questions,
        "count": len(questions),
    }, root=root)


def get_questionnaire_question(question_id: str, root=None, query=None) -> dict:
    query = query or {}
    include_state = _query_bool(query, "include_state", True)
    question = questionnaire_service.get_question(
        question_id, root=root, include_state=include_state
    )
    if question is None:
        raise UIError(404, "question not found", code="unknown_question")
    return _sanitize({"ok": True, "question": question}, root=root)


def get_questionnaire_progress(root=None, query=None) -> dict:
    query = query or {}
    onboarding_only = _query_bool(query, "onboarding_only", True)
    apply_conditions = _query_bool(query, "apply_conditions", True)
    data = questionnaire_service.progress(
        root=root, onboarding_only=onboarding_only, apply_conditions=apply_conditions
    )
    return _sanitize({"ok": True, **data}, root=root)


def get_questionnaire_review(root=None, query=None) -> dict:
    query = query or {}
    category_id = query.get("category", [None])[0]
    include_skipped = _query_bool(query, "include_skipped", True)
    include_profile = _query_bool(query, "include_profile", False)
    result = questionnaire_service.review_answers(
        root=root, category_id=category_id, include_skipped=include_skipped,
        include_profile=include_profile,
    )
    if result.get("ok") is False:
        _questionnaire_result(result, root=root)
    return _sanitize(result, root=root)


def get_questionnaire_confirmation_required(root=None) -> dict:
    return _sanitize(questionnaire_service.answers_requiring_confirmation(root=root), root=root)


def get_questionnaire_stale(root=None) -> dict:
    return _sanitize(questionnaire_service.stale_answers(root=root), root=root)


def _questionnaire_result(result: dict, root=None) -> dict:
    if not isinstance(result, dict):
        raise UIError(500, "questionnaire service returned an invalid result",
                      code="internal_error")
    if result.get("ok") is False:
        code = result.get("code") or "questionnaire_error"
        status = 404 if code in ("unknown_question", "unknown_category") else 400
        raise UIError(status, str(result.get("error") or "questionnaire operation failed"),
                      code=code, extra={"details": _sanitize(result, root=root)})
    return _sanitize(result, root=root)


def _questionnaire_payload(payload, root, allowed_fields=None):
    payload = _require_object(payload)
    _reject_path_fields(payload)
    if allowed_fields is not None:
        _require_only_fields(payload, allowed_fields)
    question_id = _require_text(payload, "question_id", 200)
    return payload, question_id


def save_questionnaire_answer_action(payload, root=None) -> dict:
    payload, question_id = _questionnaire_payload(
        payload, root, allowed_fields=_QUESTIONNAIRE_ANSWER_FIELDS
    )
    if "value" not in payload:
        raise UIError(400, "value is required", code="invalid_value")
    source = payload.get("source", banks.SOURCE_ONBOARDING)
    scope = payload.get("scope", banks.SCOPE_GLOBAL)
    if not isinstance(source, str) or not isinstance(scope, str):
        raise UIError(400, "source and scope must be strings", code="invalid_answer")
    confirmed = _confirmation_from_payload(payload)
    result = questionnaire_service.save_answer(
        question_id, payload.get("value"), root=root, source=source, scope=scope,
        confirmed=confirmed,
    )
    return _questionnaire_result(result, root=root)


def update_questionnaire_answer_action(payload, root=None) -> dict:
    payload, question_id = _questionnaire_payload(
        payload, root, allowed_fields=_QUESTIONNAIRE_ANSWER_FIELDS
    )
    if "value" not in payload:
        raise UIError(400, "value is required", code="invalid_value")
    source = payload.get("source", banks.SOURCE_ONBOARDING)
    scope = payload.get("scope", banks.SCOPE_GLOBAL)
    if not isinstance(source, str) or not isinstance(scope, str):
        raise UIError(400, "source and scope must be strings", code="invalid_answer")
    confirmed = _confirmation_from_payload(payload)
    result = questionnaire_service.update_answer(
        question_id, payload.get("value"), root=root, source=source, scope=scope,
        confirmed=confirmed,
    )
    return _questionnaire_result(result, root=root)


def clear_questionnaire_answer_action(payload, root=None) -> dict:
    _payload, question_id = _questionnaire_payload(
        payload, root, allowed_fields=_QUESTIONNAIRE_ACTION_FIELDS
    )
    return _questionnaire_result(
        questionnaire_service.clear_answer(question_id, root=root), root=root
    )


def skip_questionnaire_question_action(payload, root=None) -> dict:
    _payload, question_id = _questionnaire_payload(
        payload, root, allowed_fields=_QUESTIONNAIRE_ACTION_FIELDS
    )
    return _questionnaire_result(
        questionnaire_service.skip_question(question_id, root=root), root=root
    )


def unskip_questionnaire_question_action(payload, root=None) -> dict:
    _payload, question_id = _questionnaire_payload(
        payload, root, allowed_fields=_QUESTIONNAIRE_ACTION_FIELDS
    )
    return _questionnaire_result(
        questionnaire_service.unskip_question(question_id, root=root), root=root
    )


def approve_questionnaire_answer_action(payload, root=None) -> dict:
    _payload, question_id = _questionnaire_payload(
        payload, root, allowed_fields=_QUESTIONNAIRE_ACTION_FIELDS
    )
    return _questionnaire_result(
        questionnaire_service.approve_answer(question_id, root=root), root=root
    )


def revoke_questionnaire_answer_action(payload, root=None) -> dict:
    _payload, question_id = _questionnaire_payload(
        payload, root, allowed_fields=_QUESTIONNAIRE_ACTION_FIELDS
    )
    return _questionnaire_result(
        questionnaire_service.revoke_approval(question_id, root=root), root=root
    )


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
    return {"ok": True, "tracker": _sanitize(result, root=root),
            "readiness": _sanitize(readiness_service.build_readiness_report(root), root=root)}


def _redact_paths(text, root=None) -> str:
    return privacy.redact_text(text, root=root)


def _require_text(payload: dict, field: str, max_length: int, label: str | None = None) -> str:
    value = payload.get(field)
    if not isinstance(value, str) or not value.strip():
        raise UIError(400, f"{label or field} is required", code="invalid_input")
    value = value.strip()
    if len(value) > max_length:
        raise UIError(
            400,
            f"{label or field} is too long (maximum {max_length} characters)",
            code="invalid_input",
        )
    return value


def _optional_note(payload: dict, max_length: int = MAX_NOTE_CHARS) -> str:
    value = payload.get("note", "")
    if value is None:
        return ""
    if not isinstance(value, str):
        raise UIError(400, "note must be a string", code="invalid_input")
    value = value.strip()
    if len(value) > max_length:
        raise UIError(400, "note is too long", code="invalid_input")
    return value


def _valid_key(key) -> bool:
    return bool(_KEY_RE.fullmatch(str(key or "")))


_ANSWER_WRITE_FIELDS = {"question", "answer", "scope", "approved", "status"}
_ANSWER_ACTION_FIELDS = {"question", "question_id", "source_type"}
_QUESTIONNAIRE_ANSWER_FIELDS = {
    "question_id", "value", "source", "scope",
    "confirm", "confirmed", "explicit_confirmation", "confirmation",
}
_QUESTIONNAIRE_ACTION_FIELDS = {"question_id"}


def _require_only_fields(payload: dict, allowed: set[str]) -> None:
    unexpected = sorted(str(key) for key in payload if key not in allowed)
    if unexpected:
        raise UIError(
            400,
            "unsupported request field(s)",
            code="unsupported_fields",
            extra={"details": {"fields": unexpected[:10]}},
        )


def _reject_application_scope_fields(payload: dict) -> None:
    scope = payload.get("scope")
    source = payload.get("source")
    metadata = payload.get("metadata")
    metadata_scope = metadata.get("scope") if isinstance(metadata, dict) else None
    if scope == "application" or source == "application" or metadata_scope == "application":
        raise UIError(
            400,
            "application-specific answers must not be stored in the global Answer Bank "
            "automatically",
            code="application_specific_not_global",
        )
    if scope is not None and scope != "global":
        raise UIError(400, "scope must be global or application", code="invalid_scope")


def _confirmation_from_payload(payload: dict) -> bool:
    values = []
    for key in ("confirm", "confirmed", "explicit_confirmation", "confirmation"):
        if key not in payload:
            continue
        value = payload[key]
        if not isinstance(value, bool):
            raise UIError(400, f"{key} must be true or false", code="invalid_confirmation")
        values.append(value)
    if values and len(set(values)) > 1:
        raise UIError(400, "conflicting confirmation flags", code="invalid_confirmation")
    return bool(values[0]) if values else False


def _query_bool(query, name: str, default: bool) -> bool:
    raw = (query or {}).get(name, [None])[0]
    if raw is None or str(raw).strip() == "":
        return default
    lowered = str(raw).strip().lower()
    if lowered in ("1", "true", "yes"):
        return True
    if lowered in ("0", "false", "no"):
        return False
    raise UIError(400, f"{name} must be true or false", code="invalid_filter")


def _raise_service_error(result: dict, code: str, default: str, root=None) -> None:
    message = str(result.get("error") or default)
    if result.get("locked") or result.get("code") == "submission_locked":
        raise UIError(
            409,
            _redact_paths(message, root),
            code="submission_locked",
            extra={"details": {
                "locked": True,
                "workflow_key": result.get("workflow_key"),
                "workflow_state": result.get("workflow_state"),
            }},
        )
    status = 404 if ("unknown opportunity" in message or "not found" in message.lower()) else 400
    raise UIError(status, _redact_paths(message, root), code=code)


def _document_view(key: str, document: dict) -> dict:
    encoded_key = quote(str(key), safe="")
    encoded_name = quote(str(document.get("name", "")), safe="")
    url = f"/api/opportunities/{encoded_key}/documents/{encoded_name}"
    return {
        "name": document.get("name", ""),
        "kind": document.get("kind", "Resume"),
        "available": bool(document.get("available", True)),
        "size_bytes": document.get("size_bytes", 0),
        "updated_at": document.get("updated_at", ""),
        "preview_url": url,
        "download_url": url + "?download=1",
    }


def _workspace_view(root, key: str) -> dict:
    workspace = workflow_service.tailoring_workspace(root, key)
    if not workspace.get("ok"):
        _raise_service_error(workspace, "not_found", "opportunity not found", root)
    resume = dict(workspace.get("resume") or {})
    resume["last_error"] = _redact_paths(resume.get("last_error", ""), root)
    return _sanitize(privacy.redact_sensitive({
        "ok": True,
        "workflow_key": key,
        "workflow_state": workspace.get("workflow_state"),
        "job": workspace.get("job", {}),
        "brief_data": workspace.get("brief"),
        "config_data": workspace.get("config"),
        "config_validation": workspace.get("config_validation"),
        "project_keys": workspace.get("project_keys", []),
        "tailoring_base_present": workspace.get("tailoring_base_present", False),
        "documents": [_document_view(key, doc)
                      for doc in workspace.get("documents", [])],
        "resume": resume,
    }, root=root), root=root)


def _discovery_config(root=None) -> dict:
    state = workflow_service.load_workflow_state(root)
    preferences = preferences_service.load_preferences(root)
    preferences_view = {
        key: preferences.get(key) for key in (
            "target_titles", "locations", "work_modes", "employment_types",
            "employment_type_preference", "exclusions", "hard_exclusions",
        ) if key in preferences
    }
    return {
        "ok": True,
        "approved_companies": scanning_service.company_scanner_info(root),
        "companies_status": preferences_service.companies_status(root),
        "preferences": preferences_view,
        "last_discovery": state.get("last_discovery") or {},
        "defaults": {"max_days": 7, "include_adjacent": False},
        "workflow_counts": {
            "opportunities": len(state.get("order") or []),
            "need_jd": sum(
                1 for key in state.get("order") or []
                if (state["opportunities"].get(key, {}).get("match") or {})
                .get("analysis_completeness") == "missing"
            ),
        },
    }


def get_discovery_config(root=None) -> dict:
    return _sanitize(privacy.redact_sensitive(_discovery_config(root), root=root), root=root)


def add_company(payload, root=None) -> dict:
    payload = _require_object(payload)
    _reject_path_fields(payload)
    result = preferences_service.add_approved_company(payload.get("name"), root=root)
    if not result.get("ok"):
        raise UIError(400, str(result.get("error", "could not add company")),
                      code="invalid_company")
    config = get_discovery_config(root)
    config["added"] = bool(result.get("added"))
    config["duplicate"] = bool(result.get("duplicate"))
    return config


def remove_company(payload, root=None) -> dict:
    payload = _require_object(payload)
    _reject_path_fields(payload)
    result = preferences_service.remove_approved_company(payload.get("name"), root=root)
    if not result.get("ok"):
        message = str(result.get("error", "could not remove company"))
        raise UIError(404 if "not found" in message else 400, message,
                      code="invalid_company")
    config = get_discovery_config(root)
    config["removed"] = True
    return config


def run_discovery(payload, root=None, scan_fetcher=None) -> dict:
    payload = _require_object(payload if payload is not None else {})
    _reject_path_fields(payload)
    include_adjacent = payload.get("include_adjacent", False)
    if not isinstance(include_adjacent, bool):
        raise UIError(400, "include_adjacent must be true or false",
                      code="invalid_discovery")
    max_days = payload.get("max_days", 7)
    if isinstance(max_days, bool) or not isinstance(max_days, int) or not (1 <= max_days <= 30):
        raise UIError(400, "max_days must be an integer between 1 and 30",
                      code="invalid_discovery")
    scan = scanning_service.scan_approved_companies(root, fetcher=scan_fetcher)
    scan_report = {
        "status": scan.get("status"),
        "outcome": scan.get("outcome", {}),
        "outcomes": scan.get("outcomes", {}),
        "approved_company_count": scan.get("approved_company_count", 0),
        "scanned_count": scan.get("scanned_count", 0),
        "unscanned_count": scan.get("unscanned_count", 0),
        "failed_count": scan.get("failed_count", 0),
        "empty_count": scan.get("empty_count", 0),
        "malformed_count": scan.get("malformed_count", 0),
        "incomplete_count": scan.get("incomplete_count", 0),
        "posting_count": scan.get("posting_count", 0),
        "companies": scan.get("companies", []),
        "warnings": scan.get("warnings", []),
    }
    result = workflow_service.discover_jobs(
        root, scan.get("postings", []), include_adjacent=include_adjacent,
        max_days=max_days, scan_report=scan_report,
    )
    if not result.get("ok"):
        raise UIError(400, _redact_paths(result.get("error", "discovery failed"), root),
                      code="discovery_failed")
    return _sanitize(privacy.redact_sensitive({
        "ok": True,
        "status": scan.get("status"),
        "scan": scan_report,
        "counts": result.get("counts", {}),
        "quality": result.get("quality", {}),
        "warnings": result.get("warnings", []),
        "generated_at": result.get("generated_at", ""),
        "filters": {"include_adjacent": include_adjacent, "max_days": max_days},
    }, root=root), root=root)


def _compact_filtered(items) -> list[dict]:
    compact = []
    for item in items or []:
        if not isinstance(item, dict):
            continue
        job = item.get("job") if isinstance(item.get("job"), dict) else {}
        compact.append({
            "job": {key: job.get(key, "") for key in (
                "title", "company", "location", "work_mode", "posted", "url", "source",
                "job_id",
            )},
            "reason": item.get("reason", ""),
        })
    return compact


def list_opportunities(root=None, *, tiers=None, include_incomplete=True,
                       min_score=None) -> dict:
    report = workflow_service.review_opportunities(
        root, tiers=tiers, min_score=min_score, include_incomplete=include_incomplete,
        show_omitted=True,
    )
    state = workflow_service.load_workflow_state(root)
    config = _discovery_config(root)
    return _sanitize(privacy.redact_sensitive({
        "ok": True,
        "ranked": report.get("ranked", []),
        "omitted": report.get("omitted", []),
        "filtered": _compact_filtered(report.get("filtered", [])),
        "filters": report.get("filters", {}),
        "last_discovery": privacy.redact_sensitive(state.get("last_discovery") or {}, root=root),
        "discovery": privacy.redact_sensitive({
            "approved_companies": config["approved_companies"],
            "companies_status": config["companies_status"],
            "preferences": config["preferences"],
        }, root=root),
    }, root=root), root=root)


def get_opportunity(key: str, root=None) -> dict:
    info = workflow_service.inspect_opportunity(root, key)
    if not info.get("ok"):
        _raise_service_error(info, "not_found", "opportunity not found", root)
    workspace = workflow_service.tailoring_workspace(root, key)
    if not workspace.get("ok"):
        _raise_service_error(workspace, "not_found", "opportunity not found", root)
    resume_status = resume_service.resume_status(root)
    match = info.get("match") or {}
    resume = dict(workspace.get("resume") or {})
    resume["last_error"] = _redact_paths(resume.get("last_error", ""), root)
    submission_view = dict(info.get("submission") or {})
    if submission_view.get("tracker_error"):
        submission_view["tracker_error"] = _redact_paths(submission_view["tracker_error"], root)
    state = workflow_service.load_workflow_state(root)
    discovery_filters = (state.get("last_discovery") or {}).get("filters") or {}
    if not isinstance(discovery_filters, dict):
        discovery_filters = {}
    try:
        max_days = int(discovery_filters.get("max_days", 7))
    except (TypeError, ValueError):
        max_days = 7
    freshness = job_normalization.freshness(
        info.get("job") or {}, max_days=max_days
    )
    return _sanitize(privacy.redact_sensitive({
        "ok": True,
        "workflow_key": key,
        "workflow_state": info.get("workflow_state"),
        "selected": bool(info.get("selected")),
        "job": info.get("job", {}),
        "match": match,
        "jd_text": info.get("jd_text", ""),
        "jd_available": bool(str(info.get("jd_text") or "").strip()),
        "jd_completeness": match.get("analysis_completeness", "missing"),
        "jd_meta": info.get("jd_meta", {}),
        "freshness": freshness,
        "resume": resume,
        "documents": [_document_view(key, doc)
                      for doc in workspace.get("documents", [])],
        "tailoring": {
            "brief_data": workspace.get("brief"),
            "brief_present": workspace.get("brief") is not None,
            "config_data": workspace.get("config"),
            "config_present": workspace.get("config") is not None,
            "config_validation": workspace.get("config_validation"),
            "project_keys": workspace.get("project_keys", []),
            "tailoring_base_present": workspace.get("tailoring_base_present", False),
        },
        "questions": info.get("questions", []),
        "questions_reviewed": bool(info.get("questions_reviewed")),
        "legal_confirmations": info.get("legal_confirmations", {}),
        "submission": submission_view,
        "post_submission_changes": info.get("post_submission_changes", []),
        "post_submission_review_required": bool(
            info.get("post_submission_review_required")
        ),
        "follow_up_note": info.get("follow_up_note", ""),
        "history": info.get("history", []),
        "created_at": info.get("created_at", ""),
        "updated_at": info.get("updated_at", ""),
        "profile": {
            "unconfirmed_resume_review": bool(resume_status.get("unconfirmed_review")),
            "verified_sources": match.get("candidate_sources", {}),
            "candidate_warnings": match.get("candidate_warnings", []),
        },
    }, root=root), root=root)


def select_opportunity_action(root, key: str) -> dict:
    result = workflow_service.select_opportunity(root, key)
    if not result.get("ok"):
        _raise_service_error(result, "not_found", "opportunity not found", root)
    return _sanitize({
        "ok": True,
        "workflow_key": key,
        "workflow_state": result.get("workflow_state"),
        "next_steps": result.get("next_steps", []),
    }, root=root)


def attach_job_description_for_opportunity(payload, root, key: str,
                                           max_bytes: int = MAX_UPLOAD_BYTES) -> dict:
    payload = _require_object(payload)
    _reject_path_fields(payload)
    text = None
    filename_for_meta = ""
    if "jd_text" in payload:
        value = payload.get("jd_text")
        if not isinstance(value, str):
            raise UIError(400, "jd_text must be a string", code="invalid_jd")
        text = value
    elif "filename" in payload or "content" in payload:
        filename = payload.get("filename")
        content_b64 = payload.get("content")
        if not isinstance(filename, str) or not filename.strip():
            raise UIError(400, "job-description filename is required", code="invalid_filename")
        filename = filename.strip()
        filename_for_meta = filename
        if (filename != Path(filename).name or "/" in filename or "\\" in filename
                or filename in (".", "..") or "\x00" in filename or ".." in filename):
            raise UIError(400, "filename must be a plain file name without paths",
                          code="invalid_filename")
        suffix = Path(filename).suffix.lower()
        if suffix not in resume_service.SUPPORTED_EXTENSIONS:
            raise UIError(400, "unsupported file type; attach a PDF, DOCX, TXT, or MD file",
                          code="invalid_file_type")
        if not isinstance(content_b64, str) or not content_b64.strip():
            raise UIError(400, "file content is required", code="invalid_content")
        try:
            raw = base64.b64decode(content_b64, validate=True)
        except (binascii.Error, ValueError):
            raise UIError(400, "file content is not valid base64", code="invalid_content")
        if not raw:
            raise UIError(400, "attached file is empty", code="invalid_content")
        if len(raw) > max_bytes:
            raise UIError(413, f"file is too large (maximum {max_bytes} bytes)",
                          code="file_too_large")
        with tempfile.TemporaryDirectory(prefix="job-agent-jd-") as temp_dir:
            source = Path(temp_dir) / filename
            source.write_bytes(raw)
            try:
                text = resume_service.extract_text(source)
            except Exception as error:
                raise UIError(400, _redact_paths(str(error), root), code="invalid_jd")
    else:
        raise UIError(400, "provide jd_text or a job-description file", code="invalid_jd")
    if not isinstance(text, str) or not text.strip():
        raise UIError(400, "job description text is required", code="invalid_jd")
    if len(text) > MAX_JD_CHARS:
        raise UIError(413, f"job description is too long (maximum {MAX_JD_CHARS} characters)",
                      code="jd_too_large")
    result = workflow_service.attach_job_description(
        root, key, jd_text=text, source="manual", filename=filename_for_meta
    )
    if not result.get("ok"):
        _raise_service_error(result, "jd_attach_failed", "could not attach job description", root)
    return _sanitize({
        "ok": True,
        "workflow_key": key,
        "workflow_state": result.get("workflow_state"),
        "match": result.get("match", {}),
        "jd_meta": result.get("jd_meta", {}),
        "jd_changed": bool(result.get("jd_changed")),
        "approvals_invalidated": bool(result.get("approvals_invalidated")),
        "snapshot_preserved": bool(result.get("snapshot_preserved")),
        "post_submission_change": result.get("post_submission_change"),
        "reanalysed": not bool(result.get("snapshot_preserved")),
    }, root=root)


def list_documents_view(root, key: str) -> dict:
    info = workflow_service.generated_documents(root, key)
    if not info.get("ok"):
        _raise_service_error(info, "not_found", "opportunity not found", root)
    resume = dict(info.get("resume") or {})
    resume["last_error"] = _redact_paths(resume.get("last_error", ""), root)
    return _sanitize({
        "ok": True,
        "workflow_key": key,
        "documents": [_document_view(key, doc) for doc in info.get("documents", [])],
        "resume": resume,
    }, root=root)


def get_tailoring_workspace(root, key: str) -> dict:
    return _workspace_view(root, key)


def create_tailoring_brief(root, key: str) -> dict:
    result = workflow_service.ensure_tailoring_brief(root, key)
    if not result.get("ok"):
        _raise_service_error(result, "tailoring_failed", "could not create tailoring brief", root)
    view = _workspace_view(root, key)
    view["brief_created"] = True
    view["status"] = result.get("status", "Tailoring brief ready")
    return view


def save_tailoring_config_action(payload, root, key: str) -> dict:
    payload = _require_object(payload)
    _reject_path_fields(payload)
    config = payload.get("config") if set(payload) == {"config"} else payload
    result = workflow_service.save_tailoring_config(root, key, config)
    if not result.get("ok"):
        _raise_service_error(result, "invalid_tailoring", "could not save tailoring config", root)
    view = _workspace_view(root, key)
    view["saved"] = True
    return view


def generate_tailoring(root, key: str, builder=None) -> dict:
    result = workflow_service.prepare_resume(root, key, render=True, builder=builder)
    if not result.get("ok"):
        if result.get("locked"):
            _raise_service_error(result, "tailoring_failed", "resume generation failed", root)
        message = str(result.get("error") or "resume generation failed")
        status = 404 if "unknown opportunity" in message else 400
        details = _sanitize({
            "status": result.get("status"),
            "unsupported_terms": result.get("unsupported_terms"),
            "recovery": result.get("recovery"),
            "workflow_state": result.get("workflow_state"),
        }, root=root)
        raise UIError(status, _redact_paths(message, root), code="tailoring_failed",
                      extra={"details": details})
    view = _workspace_view(root, key)
    view["generated"] = True
    view["status"] = result.get("status", workflow_service.STAGE_RESUME_PREPARED)
    view["next_steps"] = list(result.get("next_steps") or [])
    return view


def approve_tailoring_action(payload, root, key: str) -> dict:
    payload = _require_object(payload)
    _reject_path_fields(payload)
    if payload.get("approve") is not True:
        raise UIError(400, "explicit approval is required after you review the generated documents",
                      code="confirmation_required")
    note = _optional_note(payload)
    result = workflow_service.approve_resume(root, key, approve=True, note=note)
    if not result.get("ok"):
        _raise_service_error(result, "approval_failed", "could not approve resume", root)
    view = _workspace_view(root, key)
    view["approved"] = True
    return view


def reject_tailoring_action(payload, root, key: str) -> dict:
    payload = _require_object(payload)
    _reject_path_fields(payload)
    note = _optional_note(payload)
    result = workflow_service.reject_resume(root, key, note=note)
    if not result.get("ok"):
        _raise_service_error(result, "reject_failed", "could not reject resume", root)
    view = _workspace_view(root, key)
    view["rejected"] = True
    return view


def review_question_action(payload, root, key: str) -> dict:
    payload = _require_object(payload)
    _reject_path_fields(payload)
    question = _require_text(payload, "question", MAX_QUESTION_CHARS)
    result = workflow_service.review_question(root, key, question)
    if not result.get("ok"):
        _raise_service_error(result, "invalid_question", "could not review question", root)
    return _sanitize(result, root=root)


def save_job_answer_action(payload, root, key: str) -> dict:
    payload = _require_object(payload)
    _reject_path_fields(payload)
    question = _require_text(payload, "question", MAX_QUESTION_CHARS)
    answer = _require_text(payload, "answer", MAX_ANSWER_CHARS)
    result = workflow_service.save_question_answer(
        root, key, question, answer, approve=False
    )
    if not result.get("ok"):
        _raise_service_error(result, "invalid_answer", "could not save answer", root)
    return _sanitize(result, root=root)


def edit_job_answer_action(payload, root, key: str) -> dict:
    payload = _require_object(payload)
    _reject_path_fields(payload)
    question = _require_text(payload, "question", MAX_QUESTION_CHARS)
    answer = _require_text(payload, "answer", MAX_ANSWER_CHARS)
    result = workflow_service.edit_question_answer(root, key, question, answer)
    if not result.get("ok"):
        _raise_service_error(result, "invalid_answer", "could not edit answer", root)
    return _sanitize(result, root=root)


def approve_job_answer_action(payload, root, key: str) -> dict:
    payload = _require_object(payload)
    _reject_path_fields(payload)
    if payload.get("approve") is not True:
        raise UIError(400, "explicit approval is required to approve this answer",
                      code="confirmation_required")
    question = _require_text(payload, "question", MAX_QUESTION_CHARS)
    result = workflow_service.approve_question_answer(root, key, question, approve=True)
    if not result.get("ok"):
        _raise_service_error(
            result, result.get("code") or "approval_failed",
            "could not approve answer", root,
        )
    return _sanitize(result, root=root)


def confirm_job_answer_action(payload, root, key: str) -> dict:
    payload = _require_object(payload)
    _reject_path_fields(payload)
    if payload.get("approve") is not True:
        raise UIError(400, "explicit per-use confirmation is required for this question",
                      code="confirmation_required")
    question = _require_text(payload, "question", MAX_QUESTION_CHARS)
    answer = payload.get("answer")
    if answer is not None:
        if not isinstance(answer, str):
            raise UIError(400, "answer must be a string", code="invalid_answer")
        answer = answer.strip()
        if len(answer) > MAX_ANSWER_CHARS:
            raise UIError(400, "answer is too long", code="invalid_answer")
        if not answer:
            answer = None
    result = workflow_service.confirm_question_for_job(
        root, key, question, approve=True, answer=answer
    )
    if not result.get("ok"):
        _raise_service_error(
            result, result.get("code") or "confirmation_failed",
            "could not confirm answer", root,
        )
    return _sanitize(result, root=root)


def mark_questions_reviewed_action(payload, root, key: str) -> dict:
    payload = _require_object(payload)
    _reject_path_fields(payload)
    if payload.get("confirm") is not True:
        raise UIError(400, "explicit confirmation is required to mark questions reviewed",
                      code="confirmation_required")
    result = workflow_service.mark_questions_reviewed(root, key, confirm=True)
    if not result.get("ok"):
        if result.get("locked"):
            _raise_service_error(result, "questions_unresolved",
                                 "could not mark questions reviewed", root)
        message = _redact_paths(result.get("error", "could not mark questions reviewed"), root)
        blockers = list(result.get("blockers") or [])
        status = 404 if "unknown opportunity" in message else 400
        raise UIError(status, message, code="questions_unresolved", extra={
            "details": {"blockers": blockers,
                        "errors": [f"unresolved question: {item}" for item in blockers]},
        })
    return _sanitize(result, root=root)


def confirm_legal_action(payload, root, key: str) -> dict:
    payload = _require_object(payload)
    _reject_path_fields(payload)
    if payload.get("approve") is not True:
        raise UIError(400, "explicit confirmation is required for a legal/eligibility constraint",
                      code="confirmation_required")
    category = _require_text(payload, "category", 100)
    note = _optional_note(payload)
    result = workflow_service.confirm_legal_constraint(
        root, key, category, approve=True, note=note
    )
    if not result.get("ok"):
        _raise_service_error(result, "confirmation_failed", "could not confirm constraint", root)
    return _sanitize(result, root=root)


def get_submission(root, key: str) -> dict:
    result = workflow_service.submission_review(root, key)
    if not result.get("ok"):
        _raise_service_error(result, "not_found", "opportunity not found", root)
    return _sanitize(result, root=root)


def approve_submission_action(payload, root, key: str) -> dict:
    payload = _require_object(payload)
    _reject_path_fields(payload)
    if payload.get("approve") is not True:
        raise UIError(400, "explicit human approval is required before submission",
                      code="confirmation_required")
    note = _optional_note(payload)
    result = workflow_service.approve_submission(root, key, approve=True, note=note)
    if not result.get("ok"):
        if result.get("locked"):
            _raise_service_error(result, "approval_failed",
                                 "could not approve submission", root)
        message = _redact_paths(result.get("error", "could not approve submission"), root)
        blockers = list(result.get("blockers") or [])
        status = 404 if "unknown opportunity" in message else 400
        raise UIError(status, message, code="approval_failed", extra={
            "details": {"blockers": blockers, "errors": blockers},
        })
    return _sanitize(result, root=root)


def record_submission_action(payload, root, key: str) -> dict:
    payload = _require_object(payload)
    _reject_path_fields(payload)
    if payload.get("confirm") is not True:
        raise UIError(400, "explicit confirmation is required to record a submission",
                      code="confirmation_required")
    note = _optional_note(payload)
    result = workflow_service.record_submission(root, key, confirm=True, note=note)
    if not result.get("ok"):
        _raise_service_error(result, "record_failed", "could not record submission", root)
    response = _sanitize(privacy.redact_sensitive(result, root=root), root=root)
    if response.get("recovery"):
        response["recovery"] = _redact_paths(response["recovery"], root)
    return response


def follow_up_action(payload, root, key: str) -> dict:
    payload = _require_object(payload)
    _reject_path_fields(payload)
    note = _optional_note(payload)
    result = workflow_service.follow_up(root, key, note=note)
    if not result.get("ok"):
        _raise_service_error(result, "not_found", "opportunity not found", root)
    return _sanitize(result, root=root)


def _application_identity(item: dict) -> set[str]:
    keys = set()
    job_id = re.sub(r"[^a-z0-9]", "", str(item.get("job_id") or "").lower())
    if job_id:
        keys.add("id:" + job_id)
    url = str(item.get("url") or "").strip().lower().rstrip("/")
    if url:
        keys.add("url:" + url)
    company = re.sub(r"[^a-z0-9]", "", str(item.get("company") or "").lower())
    title = re.sub(r"[^a-z0-9]", "", str(item.get("title") or "").lower())
    if company and title:
        keys.add(f"ct:{company}:{title}")
    return keys


def list_applications_data(root=None) -> dict:
    state = workflow_service.load_workflow_state(root)
    tracker_result = tracker_service.list_applications(root)
    tracker_summary = tracker_service.summary(root)
    tracker_items = (tracker_result.get("applications", [])
                     if tracker_result.get("ok") else [])
    records: list[dict] = []
    by_state: dict[str, int] = {}
    workflow_count = 0
    for key in state.get("order") or []:
        entry = state["opportunities"].get(key)
        if not entry:
            continue
        job = entry.get("job") or {}
        match = entry.get("match") or {}
        resume = entry.get("resume") or {}
        questions = entry.get("questions") or []
        submission = entry.get("submission") or {}
        workflow_state = str(entry.get("state") or "")
        by_state[workflow_state] = by_state.get(workflow_state, 0) + 1
        unresolved = sum(
            1 for item in questions
            if workflow_service.question_record_unresolved(entry, item)
        )
        history = copy.deepcopy(entry.get("history") or [])
        follow_up_at = ""
        for event in history:
            if event.get("stage") == workflow_service.STAGE_FOLLOW_UP and event.get("at"):
                follow_up_at = event["at"]
        records.append({
            "id": "workflow:" + key,
            "workflow_key": key,
            "source": "workflow",
            "title": job.get("title", ""),
            "company": job.get("company", ""),
            "location": job.get("location", ""),
            "work_mode": job.get("work_mode", ""),
            "url": job.get("url", ""),
            "job_id": job.get("job_id", ""),
            "posted": job.get("posted", ""),
            "tier": match.get("tier"),
            "tier_label": match.get("tier_label", ""),
            "match_score": match.get("match_score"),
            "workflow_state": workflow_state,
            "resume": {
                "prepared": bool(resume.get("prepared")),
                "reviewed": bool(resume.get("reviewed")),
                "prepared_at": resume.get("prepared_at", ""),
                "reviewed_at": resume.get("reviewed_at", ""),
            },
            "questions": {
                "count": len(questions),
                "unresolved": unresolved,
                "reviewed": bool(entry.get("questions_reviewed")),
            },
            "submission": {
                "approved": bool(submission.get("approved")),
                "submitted": bool(submission.get("submitted")),
                "submitted_at": submission.get("submitted_at", ""),
                "tracker_recorded": bool(submission.get("tracker_recorded")),
            },
            "submitted_at": submission.get("submitted_at", ""),
            "follow_up_note": entry.get("follow_up_note", ""),
            "follow_up_at": follow_up_at,
            "updated_at": entry.get("updated_at", ""),
            "history": history,
            "tracker": None,
        })
        workflow_count += 1

    used_tracker: set[int] = set()
    for record in records:
        keys = _application_identity({
            "job_id": record.get("job_id"), "url": record.get("url"),
            "company": record.get("company"), "title": record.get("title"),
        })
        for index, row in enumerate(tracker_items):
            if index in used_tracker:
                continue
            row_keys = _application_identity({
                "job_id": row.get("job_id"), "url": row.get("job_url"),
                "company": row.get("company"), "title": row.get("job_title"),
            })
            if keys & row_keys:
                used_tracker.add(index)
                record["tracker"] = row
                record["source"] = "workflow+tracker"
                break

    tracker_only = 0
    for index, row in enumerate(tracker_items):
        if index in used_tracker:
            continue
        tracker_only += 1
        records.append({
            "id": f"tracker:{index}",
            "workflow_key": None,
            "source": "tracker",
            "title": row.get("job_title", ""),
            "company": row.get("company", ""),
            "location": row.get("location", ""),
            "work_mode": "",
            "url": row.get("job_url", ""),
            "job_id": row.get("job_id", ""),
            "posted": row.get("posted_date", ""),
            "tier": None,
            "tier_label": "",
            "match_score": row.get("match_percent") or None,
            "workflow_state": "",
            "resume": None,
            "questions": None,
            "submission": {
                "approved": False, "submitted": False, "submitted_at": "",
                "tracker_recorded": True,
            },
            "submitted_at": "",
            "follow_up_note": row.get("notes", ""),
            "follow_up_at": "",
            "updated_at": row.get("date_applied", ""),
            "history": [],
            "tracker": row,
        })

    tracker_ok = bool(tracker_result.get("ok"))
    tracker_summary_view = _sanitize(tracker_summary, root=root) if tracker_summary.get("ok") else None
    return _sanitize({
        "ok": True,
        "applications": records,
        "tracker_statuses": tracker_service.valid_statuses(),
        "workflow_stages": list(workflow_service.STAGES),
        "counts": {
            "total": len(records),
            "workflow": workflow_count,
            "tracker_only": tracker_only,
            "by_workflow_state": by_state,
        },
        "tracker": {
            "status": tracker_result.get("status", "Missing"),
            "exists": tracker_ok,
            "summary": tracker_summary_view,
            "message": ("" if tracker_ok else
                        "tracker workbook is missing or unavailable; create an empty tracker "
                        "or record a submission to populate it"),
        },
    }, root=root)


def update_tracker_action(payload, root=None) -> dict:
    payload = _require_object(payload)
    _reject_path_fields(payload)
    company = _require_text(payload, "company", 200)
    job_id = payload.get("job_id") if isinstance(payload.get("job_id"), str) else None
    url = payload.get("url") if isinstance(payload.get("url"), str) else None
    title = payload.get("title") if isinstance(payload.get("title"), str) else None
    status = payload.get("status")
    note = payload.get("note")
    match = payload.get("match")
    if status is not None:
        if not isinstance(status, str) or status not in tracker_service.valid_statuses():
            raise UIError(400, "unsupported tracker status", code="invalid_status")
    if note is not None:
        if not isinstance(note, str):
            raise UIError(400, "note must be a string", code="invalid_input")
        note = note.strip()
        if len(note) > MAX_NOTE_CHARS:
            raise UIError(400, "note is too long", code="invalid_input")
        if not note:
            note = None
    if match is not None and (isinstance(match, bool) or not isinstance(match, (int, float, str))):
        raise UIError(400, "match must be a number or text", code="invalid_input")
    if not any(value is not None for value in (status, note, match)):
        raise UIError(400, "nothing to update: provide status, note, or match",
                      code="invalid_input")
    result = tracker_service.update_application(
        company, job_id=job_id, url=url, title=title, status=status, match=match,
        note=note, root=root,
    )
    if not result.get("ok"):
        if result.get("status") == "Missing":
            raise UIError(409, "tracker workbook is missing; create an empty tracker first",
                          code="tracker_missing")
        message = _redact_paths(result.get("error", "could not update tracker"), root)
        status_code = 404 if "no matching row" in message else 400
        raise UIError(status_code, message, code="tracker_update_failed")
    return _sanitize({
        "ok": True,
        "updated": {key: result.get(key) for key in ("row", "changed") if key in result},
    }, root=root)


def dashboard_data(root=None) -> dict:
    state = workflow_service.load_workflow_state(root)
    readiness = _sanitize(readiness_service.build_readiness_report(root), root=root)
    by_tier = {"A": 0, "B": 0, "C": 0, "Incomplete": 0}
    by_workflow_state: dict[str, int] = {}
    review_items: list[dict] = []
    activity: list[dict] = []
    entries = []
    for key in state.get("order") or []:
        entry = state["opportunities"].get(key)
        if not entry:
            continue
        entries.append((key, entry))
        job = entry.get("job") or {}
        match = entry.get("match") or {}
        tier = match.get("tier")
        by_tier[tier if tier in ("A", "B", "C") else "Incomplete"] += 1
        workflow_state = str(entry.get("state") or "")
        by_workflow_state[workflow_state] = by_workflow_state.get(workflow_state, 0) + 1
        title = job.get("title", "") or "role"
        company = job.get("company", "") or "company"
        resume = entry.get("resume") or {}
        submission = entry.get("submission") or {}
        questions = entry.get("questions") or []
        unresolved = [
            item for item in questions
            if workflow_service.question_record_unresolved(entry, item)
        ]
        if resume.get("prepared") and not resume.get("reviewed") and not submission.get("submitted"):
            review_items.append({
                "kind": "resume_review", "workflow_key": key, "page": "find-jobs",
                "label": f"Review the tailored resume for {title} at {company}",
            })
        if unresolved:
            review_items.append({
                "kind": "questions", "workflow_key": key, "page": "find-jobs",
                "label": (f"{len(unresolved)} application question(s) need explicit confirmation "
                          f"for {title} at {company}"),
            })
        if resume.get("reviewed") and not entry.get("questions_reviewed") and questions:
            review_items.append({
                "kind": "questions_reviewed", "workflow_key": key, "page": "find-jobs",
                "label": f"Mark application questions reviewed for {title} at {company}",
            })
        if submission.get("approved") and not submission.get("submitted"):
            review_items.append({
                "kind": "record_submission", "workflow_key": key, "page": "find-jobs",
                "label": (f"Submission approved for {title} at {company}; record it after you "
                          "submit manually"),
            })
        if entry.get("post_submission_review_required"):
            review_items.append({
                "kind": "post_submission_change", "workflow_key": key, "page": "find-jobs",
                "label": (f"Review a post-submission posting/JD change for {title} at {company}; "
                          "the submitted snapshot was preserved"),
            })
        for event in entry.get("history") or []:
            if event.get("at"):
                activity.append({
                    "workflow_key": key, "title": title, "company": company,
                    "stage": event.get("stage", ""), "at": event.get("at", ""),
                    "note": event.get("note", ""),
                })

    resume_status = resume_service.resume_status(root)
    if resume_status.get("unconfirmed_review"):
        review_items.append({
            "kind": "resume_confirmation", "page": "resume",
            "label": "Resume extraction is waiting for your confirmation",
        })
    answers = banks.summary(root=root)
    if answers.get("exists") and answers.get("needs_review_count"):
        review_items.append({
            "kind": "answer_bank", "page": "answers",
            "label": f"{answers['needs_review_count']} saved Answer Bank answer(s) need review "
                     "before reuse",
        })
    if answers.get("exists") and answers.get("restricted_count"):
        review_items.append({
            "kind": "answer_bank_restricted", "page": "answers",
            "label": f"{answers['restricted_count']} restricted Answer Bank answer(s) require "
                     "per-use confirmation",
        })

    tracker_summary = tracker_service.summary(root)
    tracker_view = None
    follow_ups_needed = []
    if tracker_summary.get("ok"):
        tracker_view = _sanitize(tracker_summary, root=root)
        follow_ups_needed = copy.deepcopy(tracker_summary.get("followups_due") or [])

    activity.sort(key=lambda item: item.get("at", ""), reverse=True)
    return _sanitize({
        "ok": True,
        "readiness": readiness,
        "last_discovery": privacy.redact_sensitive(state.get("last_discovery") or {}, root=root),
        "opportunities": {
            "total": len(entries),
            "by_tier": by_tier,
            "by_workflow_state": by_workflow_state,
        },
        "applications": {
            "workflow": by_workflow_state,
            "tracker": tracker_view,
            "tracker_status": tracker_summary.get("status", "Missing"),
        },
        "review_items": review_items,
        "follow_ups": follow_ups_needed,
        "recent_activity": activity[:12],
        "answer_bank": {
            "status": answers.get("status"),
            "answer_count": answers.get("answer_count", 0),
            "approved_count": answers.get("approved_count", 0),
            "needs_review_count": answers.get("needs_review_count", 0),
            "restricted_count": answers.get("restricted_count", 0),
        },
        "workflow_stages": list(workflow_service.STAGES),
        "tracker_statuses": tracker_service.valid_statuses(),
    }, root=root)


def resumes_overview(root=None) -> dict:
    resume = _safe_resume_status(root)
    review = _safe_review_artifact(root)
    state = workflow_service.load_workflow_state(root)
    generated = []
    for key in state.get("order") or []:
        entry = state["opportunities"].get(key)
        if not entry:
            continue
        info = workflow_service.generated_documents(root, key)
        if not info.get("ok"):
            continue
        documents = info.get("documents", [])
        resume_info = dict(info.get("resume") or {})
        if not documents and not resume_info.get("prepared"):
            continue
        resume_info["last_error"] = _redact_paths(resume_info.get("last_error", ""), root)
        job = entry.get("job") or {}
        generated.append({
            "workflow_key": key,
            "title": job.get("title", ""),
            "company": job.get("company", ""),
            "workflow_state": entry.get("state", ""),
            "resume": resume_info,
            "documents": [_document_view(key, doc) for doc in documents],
        })
    return _sanitize({
        "ok": True,
        "master": {
            "status": resume.get("status"),
            "present": bool(resume.get("present")),
            "files": resume.get("master_resume_names", []),
            "unconfirmed_review": bool(resume.get("unconfirmed_review")),
        },
        "review": {
            "present": review is not None,
            "status": review.get("status", "") if review else "",
            "confirmed": bool(review and review.get("confirmed")),
            "confirmed_at": review.get("confirmed_at", "") if review else "",
            "source_filename": ((review or {}).get("source_resume") or {}).get("filename", ""),
        },
        "generated": generated,
    }, root=root)


def read_generated_document(key: str, name: str, root=None) -> dict:
    if not _valid_key(key):
        raise UIError(404, "generated document not found", code="document_not_found")
    resolved = workflow_service.resolve_document(root, key, name)
    if not resolved.get("ok"):
        raise UIError(404, "generated document not found", code="document_not_found")
    path = Path(resolved["path"])
    try:
        data = path.read_bytes()
    except OSError:
        raise UIError(404, "generated document is not available", code="document_not_found")
    if len(data) > MAX_DOCUMENT_BYTES:
        raise UIError(413, "generated document is too large to preview", code="document_too_large")
    return {
        "name": resolved.get("name", name),
        "kind": resolved.get("kind", "Resume"),
        "content_type": "application/pdf",
        "bytes": data,
    }


def _parse_tiers(value):
    if value is None or not str(value).strip():
        return None
    tiers = {part.strip().upper() for part in str(value).split(",") if part.strip()}
    if not tiers or any(tier not in ("A", "B", "C") for tier in tiers):
        raise UIError(400, "tiers must be a comma-separated subset of A,B,C",
                      code="invalid_filter")
    return tiers


def _opportunities_from_query(root, query) -> dict:
    tiers = _parse_tiers(query.get("tiers", [None])[0])
    include_incomplete = True
    raw_incomplete = query.get("include_incomplete", [None])[0]
    if raw_incomplete is not None:
        lowered = str(raw_incomplete).strip().lower()
        if lowered in ("0", "false", "no"):
            include_incomplete = False
        elif lowered not in ("1", "true", "yes"):
            raise UIError(400, "include_incomplete must be true or false",
                          code="invalid_filter")
    min_score = None
    raw_min = query.get("min_score", [None])[0]
    if raw_min not in (None, ""):
        try:
            min_score = int(raw_min)
        except (TypeError, ValueError):
            raise UIError(400, "min_score must be an integer", code="invalid_filter")
    return list_opportunities(root, tiers=tiers, include_incomplete=include_incomplete,
                              min_score=min_score)


def _opportunity_route(segments: list[str]):
    if len(segments) >= 3 and segments[0] == "api" and segments[1] == "opportunities":
        return segments[2], segments[3:]
    return None, []


def _dispatch_routes(method: str, path: str, payload=None, *, root=None,
                     max_upload_bytes: int = MAX_UPLOAD_BYTES, scan_fetcher=None,
                     resume_builder=None) -> tuple[int, dict]:
    """Route one local API request and return (HTTP status, JSON payload)."""
    try:
        method = method.upper()
        parsed = urlsplit(str(path or "/"))
        route = parsed.path.rstrip("/") or "/"
        query = parse_qs(parsed.query)
        segments = [unquote(part) for part in route.split("/") if part]
        opportunity_key, opportunity_rest = _opportunity_route(segments)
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
                unlinked = _query_bool(query, "unlinked", False)
                return 200, list_answers(root, status=status, unlinked=unlinked)
            if route == "/api/answers/unified":
                return 200, list_unified_answers(root, query)
            if route == "/api/questionnaire":
                return 200, get_questionnaire(root, query)
            if route == "/api/questionnaire/categories":
                return 200, get_questionnaire_categories(root)
            if route == "/api/questionnaire/progress":
                return 200, get_questionnaire_progress(root, query)
            if route == "/api/questionnaire/review" or route == "/api/questionnaire/answers":
                return 200, get_questionnaire_review(root, query)
            if route == "/api/questionnaire/confirmation-required" \
                    or route == "/api/questionnaire/answers/confirmation-required":
                return 200, get_questionnaire_confirmation_required(root)
            if route == "/api/questionnaire/stale":
                return 200, get_questionnaire_stale(root)
            if len(segments) == 4 and segments[:2] == ["api", "questionnaire"] \
                    and segments[2] == "categories":
                category_id = segments[3]
                if not category_id or "/" in category_id or "\\" in category_id \
                        or "\x00" in category_id:
                    raise UIError(404, "category not found", code="unknown_category")
                return 200, get_questionnaire_category(category_id, root, query)
            if len(segments) == 4 and segments[:2] == ["api", "questionnaire"] \
                    and segments[2] == "questions":
                question_id = segments[3]
                if not question_id or "/" in question_id or "\\" in question_id \
                        or "\x00" in question_id:
                    raise UIError(404, "question not found", code="unknown_question")
                return 200, get_questionnaire_question(question_id, root, query)
            if route == "/api/preferences":
                return 200, get_preferences(root)
            if route == "/api/discovery":
                return 200, get_discovery_config(root)
            if route == "/api/opportunities":
                return 200, _opportunities_from_query(root, query)
            if route == "/api/applications":
                return 200, list_applications_data(root)
            if route == "/api/dashboard":
                return 200, dashboard_data(root)
            if route == "/api/resumes":
                return 200, resumes_overview(root)
            if opportunity_key is not None:
                if not _valid_key(opportunity_key):
                    raise UIError(404, "not found", code="not_found")
                if not opportunity_rest:
                    return 200, get_opportunity(opportunity_key, root)
                if opportunity_rest == ["tailoring"]:
                    return 200, get_tailoring_workspace(root, opportunity_key)
                if opportunity_rest == ["documents"]:
                    return 200, list_documents_view(root, opportunity_key)
                if opportunity_rest == ["submission"]:
                    return 200, get_submission(root, opportunity_key)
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
            if route == "/api/answers/profile/approve":
                return 200, approve_profile_answer_action(payload, root)
            if route == "/api/answers/profile/revoke":
                return 200, revoke_profile_answer_action(payload, root)
            if route == "/api/questionnaire/answers":
                return 200, save_questionnaire_answer_action(payload, root)
            if route == "/api/questionnaire/skip":
                return 200, skip_questionnaire_question_action(payload, root)
            if route == "/api/questionnaire/unskip":
                return 200, unskip_questionnaire_question_action(payload, root)
            if route == "/api/questionnaire/answers/approve":
                return 200, approve_questionnaire_answer_action(payload, root)
            if route == "/api/questionnaire/answers/revoke":
                return 200, revoke_questionnaire_answer_action(payload, root)
            if route == "/api/tracker/init":
                return 200, initialize_tracker(root)
            if route == "/api/discovery/run":
                return 200, run_discovery(payload, root, scan_fetcher=scan_fetcher)
            if route == "/api/companies":
                return 200, add_company(payload, root)
            if route == "/api/tracker/update":
                return 200, update_tracker_action(payload, root)
            if opportunity_key is not None:
                if not _valid_key(opportunity_key):
                    raise UIError(404, "not found", code="not_found")
                if opportunity_rest == ["select"]:
                    return 200, select_opportunity_action(root, opportunity_key)
                if opportunity_rest == ["jd"]:
                    return 200, attach_job_description_for_opportunity(
                        payload, root, opportunity_key, max_bytes=max_upload_bytes
                    )
                if opportunity_rest == ["tailoring", "brief"]:
                    return 200, create_tailoring_brief(root, opportunity_key)
                if opportunity_rest == ["tailoring", "config"]:
                    return 200, save_tailoring_config_action(payload, root, opportunity_key)
                if opportunity_rest == ["tailoring", "generate"]:
                    return 200, generate_tailoring(root, opportunity_key, builder=resume_builder)
                if opportunity_rest == ["tailoring", "approve"]:
                    return 200, approve_tailoring_action(payload, root, opportunity_key)
                if opportunity_rest == ["tailoring", "reject"]:
                    return 200, reject_tailoring_action(payload, root, opportunity_key)
                if opportunity_rest == ["questions", "review"]:
                    return 200, review_question_action(payload, root, opportunity_key)
                if opportunity_rest == ["questions", "answer"]:
                    return 200, save_job_answer_action(payload, root, opportunity_key)
                if opportunity_rest == ["questions", "edit"]:
                    return 200, edit_job_answer_action(payload, root, opportunity_key)
                if opportunity_rest == ["questions", "approve"]:
                    return 200, approve_job_answer_action(payload, root, opportunity_key)
                if opportunity_rest == ["questions", "confirm"]:
                    return 200, confirm_job_answer_action(payload, root, opportunity_key)
                if opportunity_rest == ["questions", "reviewed"]:
                    return 200, mark_questions_reviewed_action(payload, root, opportunity_key)
                if opportunity_rest == ["legal", "confirm"]:
                    return 200, confirm_legal_action(payload, root, opportunity_key)
                if opportunity_rest == ["submission", "approve"]:
                    return 200, approve_submission_action(payload, root, opportunity_key)
                if opportunity_rest == ["submission", "record"]:
                    return 200, record_submission_action(payload, root, opportunity_key)
                if opportunity_rest == ["follow-up"]:
                    return 200, follow_up_action(payload, root, opportunity_key)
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
            if route == "/api/questionnaire/answers":
                return 200, update_questionnaire_answer_action(payload, root)
            raise UIError(404, "not found", code="not_found")
        if method == "DELETE":
            if route == "/api/answers":
                return 200, delete_answer(payload, root)
            if route == "/api/questionnaire/answers":
                return 200, clear_questionnaire_answer_action(payload, root)
            if route == "/api/companies":
                return 200, remove_company(payload, root)
            raise UIError(404, "not found", code="not_found")
        raise UIError(405, "method not allowed", code="method_not_allowed")
    except UIError as error:
        response = {"ok": False, "error": _redact_paths(error.message, root),
                    "code": error.code}
        response.update(error.extra)
        return error.status, privacy.redact_sensitive(response, root=root)
    except Exception:
        return 500, {"ok": False, "error": "internal server error", "code": "internal_error"}


def dispatch(method: str, path: str, payload=None, *, root=None,
             max_upload_bytes: int = MAX_UPLOAD_BYTES, scan_fetcher=None,
             resume_builder=None) -> tuple[int, dict]:
    """Route one local API request and apply the final root-aware response redaction."""
    status, response = _dispatch_routes(
        method, path, payload, root=root, max_upload_bytes=max_upload_bytes,
        scan_fetcher=scan_fetcher, resume_builder=resume_builder,
    )
    return status, privacy.redact_sensitive(response, root=root)
