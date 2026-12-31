"""End-to-end Job Agent workflow orchestration.

Coordinates the existing Phase 2-5 services rather than reimplementing them: discovery/filtering,
full-JD matching, ranked opportunity review, tailoring preparation, Answer Bank question review,
tracker updates, explicit human submission approval, and resumable workflow state.

State is persisted in the resolved profile's `runtime/workflow.json`. No workflow function clicks
a browser or submits an application; submission can only be recorded after explicit human approval.
"""
from __future__ import annotations

import copy
import functools
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from contextlib import contextmanager, nullcontext
from datetime import date, datetime
from pathlib import Path

_RUNTIME = Path(__file__).resolve().parents[1] / "runtime"
_SCAN = Path(__file__).resolve().parents[1] / "scan"
for _entry in (str(_RUNTIME), str(_SCAN)):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

import profile_paths  # noqa: E402
from . import (  # noqa: E402
    answer_approval_service as approval,
    answer_bank_service as banks,
    candidate_evidence_service as evidence_service,
    experience_model,
    jd_analysis_service,
    job_normalization,
    matching_service,
    preferences_service,
    privacy,
    profile_service,
    question_catalog_service as catalog_service,
    storage,
    tracker_service,
    unified_answer_service,
)

SCHEMA_VERSION = 1
ROOT = profile_paths.ROOT
BUILD_ALL = ROOT / "scripts" / "tailoring" / "build_all.py"
APPLICATION_ANSWER_MARKER = "applied_to_application"
_WORKFLOW_LOCKS = threading.local()


class WorkflowRecoveryError(RuntimeError):
    """Raised when corrupt workflow state cannot be preserved before replacement."""


def _workflow_lock_key(path) -> str:
    """Canonical key shared by workflow lock ownership checks and acquisition."""
    try:
        return str(Path(path).resolve())
    except OSError:
        return str(path)


def _workflow_lock_owned(path) -> bool:
    """True only when the current thread holds the mutation lock for this exact path."""
    held = getattr(_WORKFLOW_LOCKS, "paths", None)
    return bool(isinstance(held, dict) and held.get(_workflow_lock_key(path), 0) > 0)


@contextmanager
def _workflow_mutation_lock(root=None):
    """Serialize workflow read-modify-write mutations across threads and processes.

    Lock order: the workflow state lock is the outermost workflow mutation lock. Any
    nested workflow mutation called by the same thread for the same profile reuses it;
    callers must not acquire another workflow lock for a different profile while
    holding this one.
    """
    path = profile_paths.workflow_path(root)
    key = _workflow_lock_key(path)
    held = getattr(_WORKFLOW_LOCKS, "paths", None)
    if held is None:
        held = {}
        _WORKFLOW_LOCKS.paths = held
    if held.get(key, 0) > 0:
        held[key] += 1
        try:
            yield
        finally:
            held[key] -= 1
            if held[key] <= 0:
                held.pop(key, None)
        return
    with storage.file_lock(path):
        held[key] = 1
        try:
            yield
        finally:
            held.pop(key, None)


def _serialized_workflow_mutation(func):
    """Run a workflow mutation under the cross-process workflow state lock."""
    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        root = kwargs.get("root") if "root" in kwargs else (args[0] if args else None)
        try:
            with _workflow_mutation_lock(root):
                return func(*args, **kwargs)
        except WorkflowRecoveryError:
            return {
                "ok": False,
                "code": "workflow_recovery_failed",
                "error": "corrupt workflow state could not be backed up safely; "
                         "original file left untouched",
            }
        except storage.LockTimeoutError:
            return {
                "ok": False,
                "code": "workflow_lock_timeout",
                "error": "workflow state is busy with another operation; retry shortly",
            }
    return wrapper


STAGE_DISCOVERED = "Discovered"
STAGE_ANALYZED = "Analyzed"
STAGE_READY_REVIEW = "Ready for review"
STAGE_RESUME_PREPARED = "Resume prepared"
STAGE_QUESTIONS_REVIEWED = "Application questions reviewed"
STAGE_READY_SUBMISSION = "Ready for submission"
STAGE_SUBMITTED = "Submitted by user"
STAGE_FOLLOW_UP = "Follow-up / completed"
STAGES = (
    STAGE_DISCOVERED, STAGE_ANALYZED, STAGE_READY_REVIEW, STAGE_RESUME_PREPARED,
    STAGE_QUESTIONS_REVIEWED, STAGE_READY_SUBMISSION, STAGE_SUBMITTED, STAGE_FOLLOW_UP,
)

REVIEW_FIELDS = (
    "strong_matching_qualifications", "partially_matching_qualifications",
    "transferable_experience", "missing_qualifications", "mandatory_requirement_gaps",
    "preferred_qualification_gaps", "items_requiring_confirmation", "potential_constraints",
)


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _default_state() -> dict:
    return {
        "schema_version": SCHEMA_VERSION,
        "updated_at": storage.today(),
        "opportunities": {},
        "order": [],
        "active_job": None,
        "omitted": [],
        "filtered": [],
        "last_discovery": {},
    }


def _valid_string_list(value) -> bool:
    return isinstance(value, list) and all(isinstance(item, str) for item in value)


def _valid_resume_data(resume) -> bool:
    if not isinstance(resume, dict):
        return False
    for field in ("prepared", "reviewed"):
        if field in resume and not isinstance(resume.get(field), bool):
            return False
    for field in ("prepared_at", "reviewed_at", "review_note", "rejected_at", "reject_note",
                  "brief", "last_error", "invalidated_at", "invalidated_reason"):
        if field in resume and not isinstance(resume.get(field), str):
            return False
    if "generated_files" in resume and not _valid_string_list(resume.get("generated_files")):
        return False
    if "tailoring_brief" in resume and resume.get("tailoring_brief") is not None \
            and not isinstance(resume.get("tailoring_brief"), dict):
        return False
    if "previous_versions" in resume:
        versions = resume.get("previous_versions")
        if not isinstance(versions, list):
            return False
        for version in versions:
            if not isinstance(version, dict):
                return False
            for field in ("version", "archived_at"):
                if field in version and not isinstance(version.get(field), str):
                    return False
            if "files" in version and not _valid_string_list(version.get("files")):
                return False
    return True


def _valid_submission_data(submission) -> bool:
    if not isinstance(submission, dict):
        return False
    for field in ("approved", "submitted", "tracker_recorded"):
        if field in submission and not isinstance(submission.get(field), bool):
            return False
    for field in ("approved_at", "approval_note", "submitted_at", "confirmation_file",
                  "tracker_error", "note"):
        if field in submission and not isinstance(submission.get(field), str):
            return False
    return True


def _valid_legal_confirmations(legal) -> bool:
    if not isinstance(legal, dict):
        return False
    for record in legal.values():
        if not isinstance(record, dict):
            return False
        if "confirmed" in record and not isinstance(record.get("confirmed"), bool):
            return False
        for field in ("at", "note", "jd_fingerprint"):
            if field in record and not isinstance(record.get(field), str):
                return False
    return True


def _answer_display_text(value) -> str:
    """Form-display text for structured Answer Bank values.

    The txt Answer Bank stores typed values (bool/number/list/dict); workflow
    question records persist display strings only. Booleans map to the
    Yes/No form options they represent.
    """
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, (list, tuple)):
        return ", ".join(_answer_display_text(item) for item in value)
    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    return str(value)


def _valid_question_record(record) -> bool:
    if not isinstance(record, dict):
        return False
    for field in ("question", "status", "confirmed_at", "jd_fingerprint", "updated_at",
                  "reason", "invalidated_at", "invalidated_reason", "created_at"):
        if field in record and not isinstance(record.get(field), str):
            return False
    for field in ("confirmed_for_job", "requires_user_confirmation", "auto_reusable",
                  "sensitive", APPLICATION_ANSWER_MARKER):
        if field in record and not isinstance(record.get(field), bool):
            return False
    for field in ("proposed_answer", "answer"):
        if field in record and record.get(field) is not None \
                and not isinstance(record.get(field), str):
            return False
    if "source" in record and record.get("source") is not None \
            and not isinstance(record.get("source"), dict):
        return False
    if "approval" in record and record.get("approval") is not None \
            and not isinstance(record.get("approval"), dict):
        return False
    return True


def _valid_history_event(event) -> bool:
    if not isinstance(event, dict):
        return False
    for field in ("stage", "at", "note"):
        if field in event and not isinstance(event.get(field), str):
            return False
    return True


def _valid_post_submission_change(change) -> bool:
    if not isinstance(change, dict):
        return False
    for field in ("detected_at", "source", "status", "fingerprint",
                  "incoming_jd_fingerprint", "incoming_jd_text"):
        if field in change and not isinstance(change.get(field), str):
            return False
    if "changed_fields" in change and not _valid_string_list(change.get("changed_fields")):
        return False
    for field in ("incoming_job", "incoming_jd_meta"):
        if field in change and not isinstance(change.get(field), dict):
            return False
    if "incoming_jd_chars" in change:
        value = change.get("incoming_jd_chars")
        if isinstance(value, bool) or not isinstance(value, int):
            return False
    return True


def _valid_number(value) -> bool:
    return not isinstance(value, bool) and isinstance(value, (int, float))


def _valid_constraint_evaluation(item) -> bool:
    if not isinstance(item, dict):
        return False
    if not isinstance(item.get("category"), str) or not isinstance(item.get("status"), str):
        return False
    for field in ("requirement", "reason", "section"):
        if field in item and not isinstance(item.get(field), str):
            return False
    return True


def _valid_match_data(match) -> bool:
    if not isinstance(match, dict):
        return False
    if "job" not in match or not _valid_job_data(match.get("job")):
        return False
    if "tier" not in match or (match.get("tier") is not None
                               and not isinstance(match.get("tier"), str)):
        return False
    if "match_score" not in match or not (
            match.get("match_score") is None or _valid_number(match.get("match_score"))
    ):
        return False
    if "preference_mismatches" not in match \
            or not _valid_string_list(match.get("preference_mismatches")):
        return False
    for field in ("ranking", "score_breakdown", "candidate_sources", "jd_analysis"):
        if field in match and not isinstance(match.get(field), dict):
            return False
    ranking = match.get("ranking")
    if isinstance(ranking, dict):
        if "tier_rank" in ranking and (
                isinstance(ranking.get("tier_rank"), bool)
                or not isinstance(ranking.get("tier_rank"), int)):
            return False
        if "match_score" in ranking and ranking.get("match_score") is not None \
                and not _valid_number(ranking.get("match_score")):
            return False
        if "preference_mismatches" in ranking and (
                isinstance(ranking.get("preference_mismatches"), bool)
                or not isinstance(ranking.get("preference_mismatches"), int)):
            return False
        for field in ("job_url", "reason"):
            if field in ranking and not isinstance(ranking.get(field), str):
                return False
    breakdown = match.get("score_breakdown")
    if isinstance(breakdown, dict):
        for field in ("required", "preferred", "weights", "evidence_weights"):
            if field in breakdown and not isinstance(breakdown.get(field), dict):
                return False
        for field in ("required_coverage", "preferred_coverage", "base_score",
                      "preference_penalty", "final_score"):
            if field in breakdown and breakdown.get(field) is not None \
                    and not _valid_number(breakdown.get(field)):
                return False
    if "schema_version" in match and (
            isinstance(match.get("schema_version"), bool)
            or not isinstance(match.get("schema_version"), int)):
        return False
    for field in ("workflow_key", "workflow_state", "tier", "tier_label", "status",
                  "analysis_completeness", "confidence", "explanation"):
        if field in match and match.get(field) is not None \
                and not isinstance(match.get(field), str):
            return False
    for field in ("needs_confirmation", "hard_constraint"):
        if field in match and not isinstance(match.get(field), bool):
            return False
    if "constraint_evaluations" in match:
        evaluations = match.get("constraint_evaluations")
        if not isinstance(evaluations, list) or any(
                not _valid_constraint_evaluation(item) for item in evaluations):
            return False
    if "candidate_warnings" in match \
            and not _valid_string_list(match.get("candidate_warnings")):
        return False
    for field in ("items_requiring_confirmation", *REVIEW_FIELDS):
        if field in match and not _valid_string_list(match.get(field)):
            return False
    return True


def _valid_job_data(job) -> bool:
    if not isinstance(job, dict):
        return False
    for field in ("key", "title", "company", "location", "url", "job_id", "posted",
                  "source", "work_mode", "employment_type", "seniority", "jd_text",
                  "description", "folder", "job_folder", "jd_path"):
        if field in job and not isinstance(job.get(field), str):
            return False
    return True


def _valid_jd_meta(meta) -> bool:
    if not isinstance(meta, dict):
        return False
    for field in ("source", "updated_at", "fingerprint", "attached_at", "filename",
                  "changed_at"):
        if field in meta and not isinstance(meta.get(field), str):
            return False
    if "chars" in meta:
        value = meta.get("chars")
        if isinstance(value, bool) or not isinstance(value, int):
            return False
    return True


def _valid_filtered_items(items) -> bool:
    if not isinstance(items, list):
        return False
    for item in items:
        if not isinstance(item, dict):
            return False
        if "job" in item and not _valid_job_data(item.get("job")):
            return False
        if "reason" in item and not isinstance(item.get("reason"), str):
            return False
    return True


def _valid_omitted_items(items) -> bool:
    if not isinstance(items, list):
        return False
    for item in items:
        if not isinstance(item, dict):
            return False
        if "job" in item and not _valid_job_data(item.get("job")):
            return False
        for field in ("tier", "status"):
            if field in item and item.get(field) is not None \
                    and not isinstance(item.get(field), str):
                return False
        if "reason" in item and not isinstance(item.get("reason"), str):
            return False
    return True


def _valid_last_discovery_data(last) -> bool:
    if not isinstance(last, dict):
        return False
    if "filters" in last:
        filters = last.get("filters")
        if not isinstance(filters, dict):
            return False
        if "require_fresh" in filters and not isinstance(filters.get("require_fresh"), bool):
            return False
        if "max_days" in filters:
            value = filters.get("max_days")
            if isinstance(value, bool) or not isinstance(value, int):
                return False
    if "warnings" in last and not _valid_string_list(last.get("warnings")):
        return False
    if "quality" in last:
        quality = last.get("quality")
        if not isinstance(quality, dict):
            return False
        for field in ("malformed", "incomplete", "duplicates", "unknown_date",
                      "invalid_url"):
            if field in quality:
                value = quality.get(field)
                if isinstance(value, bool) or not isinstance(value, int):
                    return False
        if "issues" in quality:
            issues = quality.get("issues")
            if not isinstance(issues, dict) or any(
                    isinstance(value, bool) or not isinstance(value, int)
                    for value in issues.values()):
                return False
    if "scan_report" in last:
        report = last.get("scan_report")
        if not isinstance(report, dict):
            return False
        if "status" in report and report.get("status") is not None \
                and not isinstance(report.get("status"), str):
            return False
        if "outcome" in report:
            outcome = report.get("outcome")
            if not isinstance(outcome, dict) or any(
                    not isinstance(value, bool) for value in outcome.values()):
                return False
        if "outcomes" in report:
            outcomes = report.get("outcomes")
            if not isinstance(outcomes, dict) or any(
                    isinstance(value, bool) or not isinstance(value, int)
                    for value in outcomes.values()):
                return False
        for field in ("approved_company_count", "scanned_count", "unscanned_count",
                      "failed_count", "empty_count", "malformed_count",
                      "incomplete_count", "posting_count"):
            if field in report:
                value = report.get(field)
                if isinstance(value, bool) or not isinstance(value, int):
                    return False
        if "companies" in report:
            companies = report.get("companies")
            if not isinstance(companies, list) or any(
                    not isinstance(company, dict) for company in companies):
                return False
        if "warnings" in report and not _valid_string_list(report.get("warnings")):
            return False
    for field in ("reviewed", "filtered", "omitted"):
        if field in last:
            value = last.get(field)
            if isinstance(value, bool) or not isinstance(value, int):
                return False
    if "tracker_missing" in last and not isinstance(last.get("tracker_missing"), bool):
        return False
    if "generated_at" in last and not isinstance(last.get("generated_at"), str):
        return False
    return True


def _valid_opportunity_entry(entry) -> bool:
    if not isinstance(entry, dict):
        return False
    validators = {
        "resume": _valid_resume_data,
        "submission": _valid_submission_data,
        "legal_confirmations": _valid_legal_confirmations,
        "match": _valid_match_data,
        "job": _valid_job_data,
        "jd_meta": _valid_jd_meta,
    }
    for field, validator in validators.items():
        if field in entry and not validator(entry.get(field)):
            return False
    if "questions" in entry:
        records = entry.get("questions")
        if not isinstance(records, list) or any(
                not _valid_question_record(record) for record in records):
            return False
    if "history" in entry:
        history = entry.get("history")
        if not isinstance(history, list) or any(
                not _valid_history_event(event) for event in history):
            return False
    if "post_submission_changes" in entry:
        changes = entry.get("post_submission_changes")
        if not isinstance(changes, list) or any(
                not _valid_post_submission_change(change) for change in changes):
            return False
    for field in ("state", "key", "folder", "follow_up_note", "created_at", "updated_at",
                  "jd_text", "questions_reviewed_at"):
        if field in entry and not isinstance(entry.get(field), str):
            return False
    for field in ("selected", "questions_reviewed", "post_submission_review_required"):
        if field in entry and not isinstance(entry.get(field), bool):
            return False
    return True


def _valid_top_level_workflow_state(data) -> bool:
    if not isinstance(data, dict):
        return False
    if not isinstance(data.get("opportunities"), dict):
        return False
    if "order" in data and not _valid_string_list(data.get("order")):
        return False
    if "filtered" in data and not _valid_filtered_items(data.get("filtered")):
        return False
    if "omitted" in data and not _valid_omitted_items(data.get("omitted")):
        return False
    if "last_discovery" in data and not _valid_last_discovery_data(data.get("last_discovery")):
        return False
    if "active_job" in data and data.get("active_job") is not None \
            and not isinstance(data.get("active_job"), str):
        return False
    return True


def _valid_workflow_state(data) -> bool:
    if not _valid_top_level_workflow_state(data):
        return False
    for key, entry in data.get("opportunities", {}).items():
        if not isinstance(key, str) or not _valid_opportunity_entry(entry):
            return False
    return True


def _normalize_opportunity_entry(entry: dict, key: str) -> None:
    """Fill safe defaults for absent optional fields after strict type validation."""
    entry.setdefault("key", key)
    entry.setdefault("job", {})
    entry.setdefault("jd_text", "")
    entry.setdefault("jd_meta", {})
    entry.setdefault("match", {})
    entry.setdefault("state", STAGE_DISCOVERED)
    resume = entry.setdefault("resume", {})
    resume.setdefault("prepared", False)
    resume.setdefault("reviewed", False)
    resume.setdefault("generated_files", [])
    resume.setdefault("last_error", "")
    resume.setdefault("brief", "")
    submission = entry.setdefault("submission", {})
    submission.setdefault("approved", False)
    submission.setdefault("approved_at", "")
    submission.setdefault("approval_note", "")
    submission.setdefault("submitted", False)
    submission.setdefault("submitted_at", "")
    submission.setdefault("confirmation_file", "")
    submission.setdefault("tracker_recorded", False)
    submission.setdefault("tracker_error", "")
    entry.setdefault("questions", [])
    entry.setdefault("questions_reviewed", False)
    entry.setdefault("legal_confirmations", {})
    entry.setdefault("history", [])
    entry.setdefault("selected", False)


def _preserve_corrupt_workflow(path: Path) -> str:
    """Copy an unreadable/corrupt workflow state aside before a new state can replace it."""
    path = Path(path)
    lock_context = (
        nullcontext() if _workflow_lock_owned(path) else storage.file_lock(path)
    )
    try:
        with lock_context:
            if not path.is_file():
                return ""
            raw = path.read_bytes()
            digest = hashlib.sha1(raw).hexdigest()[:8]
            backup = path.with_name(f"{path.stem}.corrupt-{digest}{path.suffix}")
            if backup.exists():
                if backup.read_bytes() != raw:
                    raise WorkflowRecoveryError(
                        "existing corrupt workflow backup does not match the current file"
                    )
                return str(backup)
            handle, temporary = tempfile.mkstemp(
                dir=str(path.parent), prefix=f".{path.stem}-", suffix=".corrupt.tmp"
            )
            try:
                with os.fdopen(handle, "wb") as stream:
                    stream.write(raw)
                os.replace(temporary, backup)
            finally:
                if os.path.exists(temporary):
                    os.unlink(temporary)
            return str(backup)
    except WorkflowRecoveryError:
        raise
    except OSError as error:
        raise WorkflowRecoveryError(
            "corrupt workflow state could not be preserved; original file left untouched"
        ) from error


def _legacy_opportunity_key(job: dict) -> str:
    company = job_normalization.clean_text(job.get("company")).lower()
    title = job_normalization.clean_text(job.get("title")).lower()
    location = job_normalization.clean_text(job.get("location")).lower()
    raw_id = job_normalization.clean_text(job.get("job_id"))
    job_id = re.sub(r"[^a-z0-9]", "", raw_id.lower())
    url = job_normalization.canonical_url(job.get("url"))
    seed = "|".join((company, title, location, job_id, url))
    digest = hashlib.sha1(seed.encode("utf-8", "replace")).hexdigest()[:8]
    slug = _key_part(f"{company} {title}")
    return f"{slug or 'job'}-{digest}"


def _migrate_legacy_keys(state: dict, root=None) -> dict:
    """Migrate old path-derived keys to safe deterministic keys without touching normal keys."""
    opportunities = state.get("opportunities")
    if not isinstance(opportunities, dict):
        return state
    taken = set(opportunities)
    mapping = {}
    for old_key, entry in list(opportunities.items()):
        if not isinstance(entry, dict):
            continue
        job = entry.get("job") if isinstance(entry.get("job"), dict) else {}
        if _legacy_opportunity_key(job) != old_key:
            continue
        job_without_key = {key: value for key, value in job.items() if key != "key"}
        new_key = opportunity_key(job_without_key, root=root)
        if new_key == old_key:
            continue
        if new_key in taken and new_key != old_key:
            suffix = hashlib.sha1(old_key.encode("utf-8", "replace")).hexdigest()[:4]
            new_key = f"{new_key}-{suffix}"
        mapping[old_key] = new_key
        taken.add(new_key)
    if not mapping:
        return state
    migrated = {}
    for old_key, entry in opportunities.items():
        new_key = mapping.get(old_key, old_key)
        if new_key != old_key and isinstance(entry, dict):
            entry["key"] = new_key
            if isinstance(entry.get("job"), dict):
                entry["job"]["key"] = new_key
            if isinstance(entry.get("match"), dict) and "workflow_key" in entry["match"]:
                entry["match"]["workflow_key"] = new_key
        migrated[new_key] = entry
    state["opportunities"] = migrated
    if isinstance(state.get("order"), list):
        state["order"] = [mapping.get(key, key) for key in state["order"]]
    if state.get("active_job") in mapping:
        state["active_job"] = mapping[state["active_job"]]
    return state


def _sanitize_workflow_diagnostics(state: dict, root=None) -> dict:
    """Sanitize persisted diagnostic/error fields in place; preserve normal workflow data."""
    redaction_root = profile_paths.profile_root(root)
    _migrate_legacy_keys(state, root=redaction_root)
    opportunities = state.get("opportunities")
    if not isinstance(opportunities, dict):
        return state
    for entry in opportunities.values():
        if not isinstance(entry, dict):
            continue
        resume = entry.get("resume")
        if isinstance(resume, dict):
            for field in ("last_error", "invalidated_reason"):
                if isinstance(resume.get(field), str) and resume[field]:
                    resume[field] = privacy.redact_text(resume[field], root=redaction_root)
        submission = entry.get("submission")
        if isinstance(submission, dict):
            for field in ("tracker_error", "confirmation_file", "approval_note"):
                if isinstance(submission.get(field), str) and submission[field]:
                    submission[field] = privacy.redact_text(
                        submission[field], root=redaction_root
                    )
        questions = entry.get("questions")
        if isinstance(questions, list):
            for record in questions:
                if not isinstance(record, dict):
                    continue
                for field in ("reason", "invalidated_reason"):
                    if isinstance(record.get(field), str) and record[field]:
                        record[field] = privacy.redact_text(
                            record[field], root=redaction_root
                        )
        history = entry.get("history")
        if isinstance(history, list):
            for event in history:
                if isinstance(event, dict) and isinstance(event.get("note"), str) \
                        and event["note"]:
                    event["note"] = privacy.redact_text(
                        event["note"], root=redaction_root
                    )
    return state


def load_workflow_state(root=None) -> dict:
    path = profile_paths.workflow_path(root)
    data = storage.read_json(path, default=None)
    if not isinstance(data, dict) or not isinstance(data.get("opportunities"), dict):
        if path.is_file():
            _preserve_corrupt_workflow(path)
        return _default_state()
    top_level_valid = _valid_top_level_workflow_state(data)
    opportunities = data.get("opportunities") or {}
    valid_opportunities = {}
    salvaged = not top_level_valid
    for key, entry in opportunities.items():
        # Salvage structured (bool/list/dict) legacy answers into display
        # text instead of dropping the whole entry over one record field.
        if isinstance(entry, dict) and isinstance(entry.get("questions"), list):
            for record in entry["questions"]:
                if isinstance(record, dict):
                    for _field in ("proposed_answer", "answer"):
                        _v = record.get(_field)
                        if _v is not None and not isinstance(_v, str):
                            record[_field] = _answer_display_text(_v)
        if isinstance(key, str) and _valid_opportunity_entry(entry):
            valid_opportunities[key] = entry
        else:
            salvaged = True
    if salvaged:
        # Preserve the original file intact for recovery, but keep valid sibling entries active
        # instead of hiding the whole workflow because of a malformed top-level or entry value.
        if path.is_file():
            _preserve_corrupt_workflow(path)
    if top_level_valid:
        state = _default_state()
        state.update(data)
        state["opportunities"] = valid_opportunities
        order_source = data.get("order") if _valid_string_list(data.get("order")) \
            else list(valid_opportunities)
    else:
        state = _default_state()
        if isinstance(data.get("schema_version"), int) \
                and not isinstance(data.get("schema_version"), bool):
            state["schema_version"] = data["schema_version"]
        if isinstance(data.get("updated_at"), str):
            state["updated_at"] = data["updated_at"]
        state["opportunities"] = valid_opportunities
        order_source = data.get("order") if _valid_string_list(data.get("order")) \
            else list(valid_opportunities)
        if _valid_filtered_items(data.get("filtered")):
            state["filtered"] = data.get("filtered") or []
        if _valid_omitted_items(data.get("omitted")):
            state["omitted"] = data.get("omitted") or []
        if _valid_last_discovery_data(data.get("last_discovery")):
            state["last_discovery"] = data.get("last_discovery") or {}
        active_job = data.get("active_job")
        if isinstance(active_job, str) and active_job in valid_opportunities:
            state["active_job"] = active_job
    state["order"] = [key for key in order_source if key in state["opportunities"]]
    for key in state["opportunities"]:
        if key not in state["order"]:
            state["order"].append(key)
        _normalize_opportunity_entry(state["opportunities"][key], key)
    return _sanitize_workflow_diagnostics(state, root=root)


def save_workflow_state(state: dict, root=None) -> None:
    with _workflow_mutation_lock(root):
        state["schema_version"] = SCHEMA_VERSION
        state["updated_at"] = storage.today()
        _sanitize_workflow_diagnostics(state, root=root)
        storage.write_json(profile_paths.workflow_path(root), state)


def _transition(entry: dict, stage: str, note: str = "") -> None:
    entry.setdefault("history", [])
    if entry.get("state") != stage:
        entry["state"] = stage
        entry["history"].append({"stage": stage, "at": _now(), "note": note})
        entry["updated_at"] = _now()


def _key_part(value, fallback="job") -> str:
    text = re.sub(r"[^a-z0-9]+", "-", str(value or "").lower()).strip("-")
    return (text[:60] or fallback).strip("-")


def opportunity_key(job: dict, root=None) -> str:
    if job.get("key"):
        existing = str(job["key"])
        sanitized = privacy.redact_text(existing, root=root)
        if sanitized == existing and "/" not in existing and "\\" not in existing:
            return existing
        digest = hashlib.sha1(existing.encode("utf-8", "replace")).hexdigest()[:8]
        return f"job-{digest}"
    original_company = job_normalization.clean_text(job.get("company"))
    original_title = job_normalization.clean_text(job.get("title"))
    company = original_company.lower()
    title = original_title.lower()
    location = job_normalization.clean_text(job.get("location")).lower()
    raw_id = job_normalization.clean_text(job.get("job_id"))
    job_id = re.sub(r"[^a-z0-9]", "", raw_id.lower())
    url = job_normalization.canonical_url(job.get("url"))
    seed_parts = [company, title, location, job_id, url]
    # Derive the human-readable slug only from redacted text so usernames/paths never enter
    # persisted identifiers. The opaque digest still distinguishes distinct raw postings; when
    # redaction changes text, include the original case-sensitive fields so two different
    # sensitive titles that sanitize to the same placeholder cannot collide.
    safe_company = privacy.redact_text(original_company, root=root)
    safe_title = privacy.redact_text(original_title, root=root)
    if safe_company != original_company or safe_title != original_title:
        seed_parts.extend((original_company, original_title))
    digest = hashlib.sha1(
        "|".join(seed_parts).encode("utf-8", "replace")
    ).hexdigest()[:8]
    slug = _key_part(f"{safe_company.lower()} {safe_title.lower()}")
    return f"{slug or 'job'}-{digest}"


def _folder_name(job: dict, today: date, root=None) -> str:
    def clean(value, fallback=""):
        text = re.sub(r"[^A-Za-z0-9._-]+", "_", str(value or "").strip()).strip("_.")
        return text[:48] or fallback

    raw_company = str(job.get("company") or "")
    raw_title = str(job.get("title") or "")
    safe_company = privacy.redact_text(raw_company, root=root)
    safe_title = privacy.redact_text(raw_title, root=root)
    company = clean(safe_company, "Company")
    title = clean(safe_title, "Role")
    ident = clean(job.get("job_id"), "")
    date_part = job.get("posted") or today.isoformat()
    date_part = str(date_part)[:10] if isinstance(date_part, str) else today.isoformat()
    parts = [company, title]
    if ident:
        parts.append(ident)
    if safe_company != raw_company or safe_title != raw_title:
        # Different untrusted titles may sanitize to the same placeholder; keep a deterministic
        # opaque suffix so folders cannot collide or leak the raw text.
        fingerprint = hashlib.sha1(
            f"{raw_company}|{raw_title}|{ident}".encode("utf-8", "replace")
        ).hexdigest()[:8]
        parts.append(fingerprint)
    parts.append(date_part)
    return "_".join(parts)


def _job_search_roots(root=None, *, include_legacy: bool = True) -> list[Path]:
    """Folder roots in resolution priority order (new roots first, legacy last)."""
    roots = [
        profile_paths.job_search_current_dir(root),
        profile_paths.job_search_rejected_dir(root),
        profile_paths.job_search_archive_dir(root),
    ]
    if include_legacy:
        roots += [profile_paths.current_dir(root), profile_paths.archive_dir(root)]
    return roots


def _ensure_job_search_roots(root=None) -> list[Path]:
    roots = [
        profile_paths.job_search_current_dir(root),
        profile_paths.job_search_rejected_dir(root),
        profile_paths.job_search_archive_dir(root),
    ]
    for directory in roots:
        directory.mkdir(parents=True, exist_ok=True)
    return roots


def _find_folder_by_name(folder_name: str, root=None) -> Path | None:
    if not folder_name:
        return None
    for base in _job_search_roots(root):
        candidate = base / folder_name
        if candidate.is_dir():
            return candidate
    return None


def _find_folder_by_key(key, root=None) -> Path | None:
    """Legacy fallback: locate a folder by opportunity_key via a pre-existing
    ``job.json`` manifest. Minimal folders carry no manifest; primary
    resolution is by stored pointer / deterministic folder name in state."""
    wanted = str(key or "").strip()
    if not wanted:
        return None
    for base in _job_search_roots(root):
        if not base.is_dir():
            continue
        for folder in sorted(base.iterdir()):
            if not folder.is_dir():
                continue
            manifest = storage.read_json(folder / "job.json", default=None)
            if isinstance(manifest, dict) and str(manifest.get("opportunity_key") or "") == wanted:
                return folder
    return None


def _application_url_for(job: dict):
    """Best-known direct application URL for a posting, or None (never invented)."""
    url = str(job.get("url") or "").strip()
    if not url:
        return None
    try:
        from . import browser_application_service as _browser  # lazy: avoids import cycle

        derived = _browser.application_form_url(url)
    except Exception:
        derived = url
    if derived != url:
        return derived
    try:
        from urllib.parse import urlsplit

        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
        path = (parts.path or "").lower()
    except Exception:
        return None
    if "/apply" in path:
        return url
    if "greenhouse" in host and "/jobs/" in path:
        return url  # Greenhouse form is embedded on the posting page
    return None


def _in_rejected_root(folder: Path, root=None) -> bool:
    try:
        return Path(folder).resolve().parent == profile_paths.job_search_rejected_dir(root).resolve()
    except OSError:
        return Path(folder).parent == profile_paths.job_search_rejected_dir(root)


def _possible_repost(job: dict, root=None):
    """Flag a new requisition resembling a rejected one (same company/title/location).

    Primary source is centralized workflow state (minimal folders carry no
    manifest); legacy rejected-folder ``job.json`` manifests remain a
    read-only fallback for folders predating minimal folders.
    """
    company = _company_key(job.get("company") or "")
    title = job_normalization.normalized_title(job.get("title") or "")
    location = job_normalization.normalized_location(job.get("location") or "")
    job_id = job_normalization.normalized_job_id(job.get("job_id") or "")
    if not company or not title or not job_id:
        return None
    rejected_root = profile_paths.job_search_rejected_dir(root)
    try:
        known_state = load_workflow_state(root)
    except Exception:
        known_state = {}
    for other in (known_state.get("opportunities") or {}).values():
        if not isinstance(other, dict):
            continue
        other_job = other.get("job") if isinstance(other.get("job"), dict) else {}
        other_id = job_normalization.normalized_job_id(other_job.get("job_id") or "")
        if not other_id or other_id == job_id:
            continue
        if _company_key(other_job.get("company") or "") != company:
            continue
        if job_normalization.normalized_title(other_job.get("title") or "") != title:
            continue
        other_loc = job_normalization.normalized_location(other_job.get("location") or "")
        if location and other_loc and other_loc != location:
            continue
        stored = str(other.get("folder") or "")
        resolved = _find_folder_by_name(Path(stored).name, root) if stored else None
        target = resolved or (Path(stored) if stored else None)
        if target is None or not _in_rejected_root(target, root):
            continue
        return {
            "rejected_job_id": other_job.get("job_id"),
            "rejected_folder": str(target),
            "reason": "same employer/title/location as a rejected job with a different requisition ID",
        }
    if not rejected_root.is_dir():
        return None
    for folder in sorted(rejected_root.iterdir()):
        if not folder.is_dir():
            continue
        manifest = storage.read_json(folder / "job.json", default=None)
        if not isinstance(manifest, dict):
            continue
        other_id = job_normalization.normalized_job_id(manifest.get("job_id") or "")
        if not other_id or other_id == job_id:
            continue  # same requisition (handled by dedupe) or unidentifiable
        if _company_key(manifest.get("company") or "") != company:
            continue
        if job_normalization.normalized_title(manifest.get("title") or "") != title:
            continue
        other_loc = job_normalization.normalized_location(manifest.get("location") or "")
        if location and other_loc and other_loc != location:
            continue
        return {
            "rejected_job_id": manifest.get("job_id"),
            "rejected_folder": str(folder),
            "reason": "same employer/title/location as a rejected job with a different requisition ID",
        }
    return None


def _ensure_discovery_folder(state: dict, entry: dict, root=None, today=None,
                             *, is_new: bool = False) -> Path:
    """Create/reuse the review folder for a freshly discovered entry (no documents).

    Folders already in rejected/archive are left untouched; a first-seen job
    resembling a rejected one is flagged ``possible_repost`` on the entry.
    """
    today = today or date.today()
    folder = _resolve_folder(entry, root, today)
    rejected_root = profile_paths.job_search_rejected_dir(root)
    archive_roots = {profile_paths.job_search_archive_dir(root).resolve(),
                     profile_paths.archive_dir(root).resolve()}
    try:
        folder_resolved = folder.resolve()
    except OSError:
        folder_resolved = folder
    in_rejected = False
    in_archive = False
    try:
        in_rejected = folder_resolved.is_relative_to(rejected_root.resolve())
    except Exception:
        in_rejected = str(folder).startswith(str(rejected_root))
    try:
        in_archive = any(folder_resolved.is_relative_to(p) for p in archive_roots)
    except Exception:
        in_archive = str(folder).startswith(str(profile_paths.job_search_archive_dir(root)))
    if folder.exists():
        if in_rejected or in_archive:
            entry["folder"] = str(folder)
            return folder
        # Minimal folders refresh their two files; legacy folders are left
        # byte-for-byte untouched (no report/manifest files are added).
        _refresh_minimal_job_files(entry, folder, root)
        entry["folder"] = str(folder)
        return folder
    if is_new and not entry.get("possible_repost"):
        repost = _possible_repost(entry.get("job") or {}, root)
        if repost:
            entry["possible_repost"] = repost
    _ensure_job_search_roots(root)
    folder.mkdir(parents=True, exist_ok=True)
    _write_job_artifacts(entry, folder, root)
    entry["folder"] = str(folder)
    return folder


def _company_key(name: str) -> str:
    try:
        from sweep import key as sweep_key
        return sweep_key(name)
    except Exception:
        return re.sub(r"[^a-z0-9]", "", str(name or "").lower())


def _parse_date(value):
    if isinstance(value, date):
        return value
    try:
        return date.fromisoformat(str(value)[:10])
    except (TypeError, ValueError):
        return None


def _job_identity_keys(job: dict) -> set[str]:
    if not isinstance(job, dict):
        return set()
    return job_normalization.job_identity_keys(job)


def _existing_state_entry(state: dict, job: dict):
    """Find an existing workflow opportunity matching the safe contextual identity policy."""
    for key in state.get("order", []):
        entry = state.get("opportunities", {}).get(key)
        if not isinstance(entry, dict):
            continue
        stored_job = entry.get("job") if isinstance(entry.get("job"), dict) else {}
        if job_normalization.jobs_identity_match(job, stored_job):
            return key, entry
    return None, None


def _freshness_for(job: dict, *, max_days: int = 7, today: date | None = None) -> dict:
    return job_normalization.freshness(job if isinstance(job, dict) else {},
                                       today=today, max_days=max_days)


def _duplicate_info(job: dict, root=None, ignore_folder=None) -> dict:
    """Check tracker and existing job-folder metadata for duplicate applications safely."""
    company = job_normalization.clean_text(job.get("company"))
    if not company:
        return {"duplicate": False}
    tracker_missing = False
    try:
        listing = tracker_service.list_applications(root)
        if not listing.get("ok"):
            tracker_missing = tracker_missing or listing.get("status") == "Missing"
        for row in listing.get("applications", []):
            row_job = {
                "company": row.get("company", ""),
                "title": row.get("job_title", ""),
                "job_id": row.get("job_id", ""),
                "url": row.get("job_url", ""),
                "location": row.get("location", ""),
                "posted": row.get("posted_date", ""),
            }
            match_kind = job_normalization.identity_match_kind(job, row_job)
            if not match_kind:
                continue
            # Only genuine post-submission statuses count as already applied;
            # manual/blocked/failed/review rows remain discoverable/retryable.
            if str(row.get("status") or "").strip() not in (
                    "Applied", "Interview", "Offer", "Rejected"):
                continue
            return {
                "duplicate": True,
                "source": "tracker",
                "detail": {
                    "applied": True, "title": row.get("job_title"),
                    "status": row.get("status"), "date": row.get("date_applied"),
                    "matched": {
                        "job_id": "normalized_job_id",
                        "url": "normalized_url",
                        "company_title": "normalized_title",
                    }.get(match_kind, "normalized_identity"),
                },
            }
    except Exception:
        pass
    # Centralized state (minimal folders have no manifest): a known job whose
    # folder currently sits in rejected/ was user-rejected and must not be
    # rediscovered into current/.
    try:
        known_state = load_workflow_state(root)
    except Exception:
        known_state = {}
    for other in (known_state.get("opportunities") or {}).values():
        if not isinstance(other, dict):
            continue
        other_job = other.get("job") if isinstance(other.get("job"), dict) else {}
        if not job_normalization.jobs_identity_match(job, other_job):
            continue
        stored = str(other.get("folder") or "")
        if not stored:
            continue
        resolved = _find_folder_by_name(Path(stored).name, root)
        target = resolved or Path(stored)
        if _in_rejected_root(target, root):
            return {"duplicate": True, "source": "job_folder", "folder": str(target)}
    ignore_path = None
    if ignore_folder:
        try:
            ignore_path = Path(ignore_folder).resolve()
        except OSError:
            ignore_path = Path(ignore_folder)
    for directory in _job_search_roots(root):
        if not directory.is_dir():
            continue
        for folder in directory.iterdir():
            if not folder.is_dir():
                continue
            if ignore_path is not None:
                try:
                    if folder.resolve() == ignore_path:
                        continue
                except OSError:
                    pass
            for name in ("tailoring.json", "job.json", "job-meta.json"):
                meta = storage.read_json(folder / name, default=None)
                if not isinstance(meta, dict):
                    continue
                meta_job = {
                    "company": meta.get("company", ""),
                    "title": meta.get("title") or meta.get("job_title") or "",
                    "job_id": meta.get("job_id", ""),
                    "url": (meta.get("url") or meta.get("job_url")
                            or meta.get("posting_url") or ""),
                    "location": meta.get("location", ""),
                    "posted": meta.get("posted", ""),
                }
                if job_normalization.jobs_identity_match(job, meta_job):
                    # Recovery: a folder whose key is absent from workflow
                    # state (e.g. after state corruption/loss) is not a
                    # duplicate — rediscovery recreates the entry (same
                    # deterministic key) and reuses this folder.
                    man_key = str(meta.get("opportunity_key") or "")
                    if man_key:
                        try:
                            known = load_workflow_state(root).get("opportunities", {})
                        except Exception:
                            known = {}
                        if man_key not in known:
                            continue
                    return {"duplicate": True, "source": "job_folder", "folder": str(folder)}
    return {"duplicate": False, "tracker_missing": tracker_missing}


def _excluded_by_preferences(job: dict, preferences: dict, jd_text: str) -> str | None:
    searchable = " ".join([
        str(job.get("title", "")), str(job.get("company", "")),
        str(job.get("location", "")), str(jd_text or ""),
    ]).lower()
    for phrase in [*(preferences.get("hard_exclusions") or []),
                   *(preferences.get("exclusions") or [])]:
        text = str(phrase or "").strip().lower()
        if text and text in searchable:
            return f"configured exclusion matched: {phrase}"
    return None


def _title_filter(title: str, target_titles=None):
    """Approved-target-titles-only filter (no generic fallback)."""
    from fresh_scan import classify_title

    info = classify_title(title, target_titles=target_titles)
    if info["scope"] == "excluded":
        return f"title excluded ({info['reason']})"
    return None


def _job_location_excluded(job: dict, preferences: dict) -> bool:
    """Nationwide-US gate: clearly non-US locations are excluded."""
    try:
        from fresh_scan import _location_excluded

        return bool(_location_excluded(job.get("location") or "",
                                       preferences.get("locations") or []))
    except Exception:
        return False


def _initial_stage(match_result: dict) -> tuple[str, list[str]]:
    if match_result.get("analysis_completeness") == "missing":
        return STAGE_DISCOVERED, [STAGE_DISCOVERED]
    if match_result.get("tier") in ("A", "B", "C"):
        return STAGE_READY_REVIEW, [STAGE_DISCOVERED, STAGE_ANALYZED, STAGE_READY_REVIEW]
    return STAGE_ANALYZED, [STAGE_DISCOVERED, STAGE_ANALYZED]


_JD_NON_METADATA_JOB_FIELDS = {
    "jd_text", "description", "jd_path", "title", "company", "location", "url",
    "job_id", "posted", "source", "folder", "key", "job_folder",
}


def _jd_fingerprint(text) -> str:
    value = str(text or "")
    if not value.strip():
        return ""
    return hashlib.sha256(value.encode("utf-8", "replace")).hexdigest()[:16]


def _entry_jd_fingerprint(entry: dict) -> str:
    meta = entry.get("jd_meta") if isinstance(entry.get("jd_meta"), dict) else {}
    fingerprint = str(meta.get("fingerprint") or "")
    if fingerprint:
        return fingerprint
    return _jd_fingerprint(entry.get("jd_text"))


PROTECTED_SUBMISSION_STAGES = (STAGE_SUBMITTED, STAGE_FOLLOW_UP)


def is_submission_protected(entry: dict) -> bool:
    """Canonical submitted/follow-up protection check shared by every mutation path."""
    if not isinstance(entry, dict):
        return False
    submission = entry.get("submission") if isinstance(entry.get("submission"), dict) else {}
    return (entry.get("state") in PROTECTED_SUBMISSION_STAGES
            or submission.get("submitted") is True)


def _is_protected_submission(entry: dict) -> bool:
    return is_submission_protected(entry)


def _locked_mutation_result(key, entry, action: str) -> dict:
    return {
        "ok": False,
        "error": (f"cannot {action}: application is already submitted or completed; "
                  "submitted records are locked from workflow changes"),
        "code": "submission_locked",
        "locked": True,
        "workflow_key": key,
        "workflow_state": entry.get("state") if isinstance(entry, dict) else None,
    }


def _protected_mutation_blocked(entry: dict, key, action: str):
    if is_submission_protected(entry):
        return _locked_mutation_result(key, entry, action)
    return None


def _jd_meta_record(existing: dict | None, text: str, incoming: dict | None = None) -> dict:
    now = _now()
    meta = dict(existing) if isinstance(existing, dict) else {}
    incoming = incoming if isinstance(incoming, dict) else {}
    source = incoming.get("source") or meta.get("source") or ("unknown" if text else "none")
    result = {
        "source": source,
        "updated_at": now if text else meta.get("updated_at", ""),
        "chars": len(text),
        "fingerprint": _jd_fingerprint(text),
    }
    if meta.get("attached_at"):
        result["attached_at"] = meta["attached_at"]
    if meta.get("filename"):
        result["filename"] = meta["filename"]
    for key, value in incoming.items():
        if value is not None:
            result[key] = value
    return result


def _normalize_jd_filename(value) -> tuple[str, str]:
    if value is None or value == "":
        return "", ""
    if not isinstance(value, str):
        return "", "filename must be a string"
    name = value.strip()
    if not name:
        return "", ""
    if (name != Path(name).name or "/" in name or "\\" in name
            or name in (".", "..") or "\x00" in name or ".." in name
            or any(ord(char) < 32 for char in name)):
        return "", "filename must be a plain file name without paths"
    if Path(name).suffix.lower() not in {".pdf", ".docx", ".txt", ".md"}:
        return "", "unsupported job-description file type; attach a PDF, DOCX, TXT, or MD file"
    return name, ""


def _post_submission_job_summary(job: dict) -> dict:
    job = job if isinstance(job, dict) else {}
    return {
        "title": job_normalization.clean_text(job.get("title")),
        "company": job_normalization.clean_text(job.get("company")),
        "location": job_normalization.clean_text(job.get("location")),
        "url": job_normalization.clean_url(job.get("url")),
        "job_id": job_normalization.clean_text(job.get("job_id")),
        "posted": job_normalization.normalize_date(job.get("posted")),
        "source": job_normalization.clean_text(job.get("source")),
        "work_mode": job_normalization.clean_text(job.get("work_mode")),
    }


def _post_submission_changes(stored_job: dict, stored_jd: str, incoming_job: dict,
                             incoming_jd: str) -> tuple[list[str], bool]:
    old = stored_job if isinstance(stored_job, dict) else {}
    new = incoming_job if isinstance(incoming_job, dict) else {}
    comparators = (
        ("title", job_normalization.normalized_title),
        ("company", job_normalization.company_key),
        ("location", job_normalization.normalized_location),
        ("job_id", job_normalization.normalized_job_id),
        ("url", job_normalization.canonical_url),
        ("work_mode", job_normalization.normalized_title),
    )
    fields = []
    for field, normalize in comparators:
        old_value = normalize(old.get(field))
        new_value = normalize(new.get(field))
        if new_value and new_value != old_value:
            fields.append(field)
    new_text = str(incoming_jd or "")
    old_text = str(stored_jd or "")
    jd_changed = bool(new_text.strip()) and new_text != old_text
    return fields, jd_changed


def _record_post_submission_change(entry: dict, *, source: str, incoming_job: dict,
                                   incoming_jd: str, incoming_jd_meta: dict | None = None):
    """Record a post-submission change for review without altering the submitted snapshot."""
    if not _is_protected_submission(entry):
        return None
    stored_job = entry.get("job") if isinstance(entry.get("job"), dict) else {}
    stored_jd = str(entry.get("jd_text") or "")
    fields, jd_changed = _post_submission_changes(
        stored_job, stored_jd, incoming_job, incoming_jd
    )
    if not fields and not jd_changed:
        return None
    summary = _post_submission_job_summary(incoming_job)
    jd_text = str(incoming_jd or "") if jd_changed else ""
    stable_job = {
        key: summary.get(key, "")
        for key in ("title", "company", "location", "url", "job_id", "work_mode")
    }
    fingerprint_payload = {
        "fields": fields,
        "job": stable_job,
        "jd_fingerprint": _jd_fingerprint(jd_text) if jd_changed else "",
    }
    fingerprint = hashlib.sha256(
        json.dumps(fingerprint_payload, sort_keys=True, ensure_ascii=True).encode("utf-8")
    ).hexdigest()[:16]
    changes = entry.get("post_submission_changes")
    if not isinstance(changes, list):
        changes = []
        entry["post_submission_changes"] = changes
    if any(isinstance(item, dict) and item.get("fingerprint") == fingerprint
           for item in changes):
        return None
    record = {
        "detected_at": _now(),
        "source": source,
        "status": "needs_review",
        "fingerprint": fingerprint,
        "changed_fields": fields + (["job_description"] if jd_changed else []),
        "incoming_job": summary,
        "incoming_jd_chars": len(jd_text),
        "incoming_jd_fingerprint": _jd_fingerprint(jd_text) if jd_changed else "",
    }
    if jd_changed:
        record["incoming_jd_text"] = jd_text
    if isinstance(incoming_jd_meta, dict):
        meta = {}
        for meta_key in ("source", "filename", "chars", "updated_at"):
            if incoming_jd_meta.get(meta_key) not in (None, ""):
                meta[meta_key] = copy.deepcopy(incoming_jd_meta[meta_key])
        if meta:
            record["incoming_jd_meta"] = meta
    changes.append(record)
    del changes[:-10]
    entry["post_submission_review_required"] = True
    entry["updated_at"] = _now()
    entry.setdefault("history", []).append({
        "stage": entry.get("state", STAGE_SUBMITTED),
        "at": record["detected_at"],
        "note": f"post-submission change detected ({source}); submitted snapshot preserved for review",
    })
    return record


def _confirmation_matches_current_jd(entry: dict, record: dict) -> bool:
    if not isinstance(record, dict):
        return False
    current = _entry_jd_fingerprint(entry)
    return bool(current and str(record.get("jd_fingerprint") or "") == current)


def question_confirmation_valid(entry: dict, record: dict) -> bool:
    """True only for an explicit per-job confirmation valid for the current JD version."""
    if not isinstance(record, dict):
        return False
    if record.get("confirmed_for_job") is not True:
        return False
    if record.get("requires_user_confirmation") is not False:
        return False
    if not _confirmation_matches_current_jd(entry, record):
        return False
    raw_approval = record.get("approval")
    if not isinstance(raw_approval, dict):
        return False
    approval_valid, _details = _application_approval_valid(entry, record)
    if not approval_valid:
        return False
    if record.get("sensitive") or record.get("status") == "restricted":
        return (record.get("status") in ("confirmed_for_job", "approved")
                and record.get("auto_reusable") is False)
    return True


def question_record_unresolved(entry: dict, record: dict) -> bool:
    if not isinstance(record, dict):
        return False
    if question_confirmation_valid(entry, record):
        return False
    if (record.get("status") == "approved"
            and record.get("requires_user_confirmation") is False
            and record.get("auto_reusable") is True
            and not record.get("sensitive")
            and record.get("confirmed_for_job") is not True):
        return not _confirmation_matches_current_jd(entry, record)
    return True


def _legal_confirmation_valid(entry: dict, record: dict) -> bool:
    return bool(isinstance(record, dict) and record.get("confirmed") is True
                and _confirmation_matches_current_jd(entry, record))


def _invalidate_after_jd_change(entry: dict, note: str) -> bool:
    """Revoke review/approval/question/legal gates whose evidence no longer matches the JD."""
    if _is_protected_submission(entry):
        return False
    changed = False
    resume = entry.setdefault("resume", {})
    if resume.get("prepared") or resume.get("reviewed"):
        resume["prepared"] = False
        resume["reviewed"] = False
        resume["invalidated_at"] = _now()
        resume["invalidated_reason"] = note
        changed = True
    if entry.get("questions_reviewed"):
        entry["questions_reviewed"] = False
        changed = True
    for record in entry.get("questions", []) or []:
        if not isinstance(record, dict):
            continue
        relevant = bool(
            record.get("confirmed_for_job")
            or record.get("status") in ("confirmed_for_job", "approved")
            or record.get("requires_user_confirmation") is False
            or record.get("jd_fingerprint")
        )
        if not relevant:
            continue
        if _question_answer_text(record) is not None:
            record[APPLICATION_ANSWER_MARKER] = _record_has_application_answer(record)
        record["confirmed_for_job"] = False
        record["confirmed_at"] = ""
        record["jd_fingerprint"] = ""
        record.pop("approval", None)
        if record.get("status") in ("confirmed_for_job", "approved"):
            record["status"] = "restricted" if record.get("sensitive") else "needs_confirmation"
        record["requires_user_confirmation"] = True
        record["auto_reusable"] = False
        record["invalidated_at"] = _now()
        record["invalidated_reason"] = note
        record["updated_at"] = _now()
        changed = True
    legal = entry.get("legal_confirmations")
    if isinstance(legal, dict) and legal:
        entry["legal_confirmations"] = {}
        changed = True
    submission = entry.get("submission") if isinstance(entry.get("submission"), dict) else {}
    if submission.get("approved"):
        submission["approved"] = False
        submission["approved_at"] = ""
        submission["approval_note"] = f"revoked: {note}"
        changed = True
    if changed:
        entry["updated_at"] = _now()
    return changed


def _upsert_entry(state: dict, job: dict, jd_text: str, match_result: dict,
                  root=None, today=None, jd_meta=None) -> dict:
    key = opportunity_key(job, root=root)
    today = today or date.today()
    existing = state["opportunities"].get(key)
    if existing and is_submission_protected(existing):
        _record_post_submission_change(
            existing, source="discovery", incoming_job=job, incoming_jd=jd_text,
            incoming_jd_meta=jd_meta,
        )
        return existing
    result = copy.deepcopy(match_result)
    result["workflow_key"] = key
    result["job"]["key"] = key
    if job.get("source"):
        result["job"]["source"] = job["source"]
    if job.get("posted") and not result["job"].get("posted"):
        result["job"]["posted"] = job["posted"]
    for extra_key, extra_value in job.items():
        if extra_key in _JD_NON_METADATA_JOB_FIELDS:
            continue
        if extra_key not in result["job"]:
            result["job"][extra_key] = copy.deepcopy(extra_value)
    stage, stages = _initial_stage(result)
    now = _now()
    if existing:
        entry = existing
        old_jd = str(entry.get("jd_text") or "")
        new_jd = str(jd_text or "")
        if not new_jd.strip() and old_jd:
            new_jd = old_jd
        jd_changed = bool(new_jd.strip()) and new_jd != old_jd
        if jd_changed:
            _invalidate_after_jd_change(entry, "job description updated during discovery")
        old_meta = entry.get("jd_meta") if isinstance(entry.get("jd_meta"), dict) else {}
        if new_jd != old_jd or not old_meta:
            entry["jd_meta"] = _jd_meta_record(old_meta, new_jd, jd_meta)
        elif isinstance(jd_meta, dict):
            entry["jd_meta"] = {**old_meta, **{k: v for k, v in jd_meta.items()
                                               if v is not None}}
        entry["job"] = result["job"]
        entry["jd_text"] = new_jd
        entry["match"] = result
        if entry.get("state") in (None, "", STAGE_DISCOVERED, STAGE_ANALYZED,
                                  STAGE_READY_REVIEW) or jd_changed:
            if entry.get("state") != stage:
                note = ("job description updated during discovery; re-evaluation required"
                        if jd_changed else "workflow discovery/evaluation refresh")
                _transition(entry, stage, note)
        else:
            entry.setdefault("history", [])
            entry["updated_at"] = now
    else:
        folder = job.get("folder") or job.get("job_folder") or ""
        entry = {
            "key": key,
            "job": result["job"],
            "jd_text": jd_text,
            "jd_meta": _jd_meta_record(None, jd_text, jd_meta),
            "match": result,
            "state": stages[0],
            "history": [{"stage": stages[0], "at": now, "note": "discovered"}],
            "selected": False,
            "folder": str(folder) if folder else "",
            "resume": {
                "prepared": False, "reviewed": False, "generated_files": [],
                "last_error": "", "brief": "",
            },
            "questions": [],
            "questions_reviewed": False,
            "legal_confirmations": {},
            "submission": {
                "approved": False, "approved_at": "", "approval_note": "",
                "submitted": False, "submitted_at": "", "confirmation_file": "",
                "tracker_recorded": False, "tracker_error": "",
            },
            "created_at": now,
            "updated_at": now,
        }
        for stage_name in stages[1:]:
            _transition(entry, stage_name, "initial workflow evaluation")
        state["opportunities"][key] = entry
        state["order"].append(key)
    entry["match"]["workflow_state"] = entry["state"]
    return entry


@_serialized_workflow_mutation
def discover_jobs(root=None, postings=None, *, max_days=7,
                  today=None, require_fresh=True, jd_fetcher=None, scanner=None,
                  companies=None, profile=None, preferences=None,
                  candidate_evidence=None, scan_report=None) -> dict:
    """Discover, filter, retrieve JD, analyze, evaluate, and rank opportunities."""
    if postings is None and callable(scanner):
        try:
            postings = scanner()
        except Exception as error:
            return {"ok": False,
                    "error": "scanner failed: " + privacy.redact_text(str(error), root=root),
                    "opportunities": [], "filtered": [], "omitted": []}
    if postings is None:
        postings = []
    if not isinstance(postings, list):
        return {"ok": False, "error": "postings must be a list", "opportunities": [],
                "filtered": [], "omitted": []}
    today = _parse_date(today) or date.today()
    # Establish job_search roots and migrate any legacy history folders first
    # (idempotent; core form runs under discover's existing mutation lock).
    _migrate_legacy_job_folders(root)
    if isinstance(scan_report, dict):
        scan_report = privacy.redact_sensitive(scan_report, root=root)
    read = profile_service.read_profile(root)
    if profile is None:
        profile = read["profile"] if read["valid"] else None
    profile_valid = bool(profile)
    if preferences is None:
        preferences = preferences_service.load_preferences(root) if profile_valid else {}
    preferences = preferences if isinstance(preferences, dict) else {}
    # Definitive behavior: no company whitelist. The legacy `companies`
    # parameter is accepted for caller compatibility and ignored.
    target_titles = [
        str(item).strip() for item in (preferences.get("target_titles") or [])
        if str(item).strip()
    ]
    if not target_titles:
        return {"ok": False,
                "error": "target_titles is empty; configure the approved position "
                         "titles in profile preferences before discovery",
                "opportunities": [], "ranked": [], "omitted": [], "filtered": [],
                "warnings": ["target_titles is empty; discovery was not run"]}
    if candidate_evidence is None:
        candidate_evidence = evidence_service.load_candidate_evidence(root)
    warnings = []
    if not profile_valid:
        warnings.append("profile.json is missing or invalid; complete onboarding before relying "
                        "on match results")
    if candidate_evidence.get("warnings"):
        for warning in candidate_evidence["warnings"]:
            text = privacy.redact_text(str(warning).strip(), root=root)
            if text and text not in warnings:
                warnings.append(text)
    if isinstance(scan_report, dict):
        for warning in scan_report.get("warnings") or []:
            text = privacy.redact_text(str(warning).strip(), root=root)
            if text and text not in warnings:
                warnings.append(text)

    state = load_workflow_state(root)
    filtered = []
    results = []
    tracker_missing = False
    seen_jobs: list[dict] = []
    protected_keys: set[str] = set()
    quality = {
        "malformed": 0, "incomplete": 0, "duplicates": 0,
        "unknown_date": 0, "invalid_url": 0, "issues": {},
    }

    def _quality_issue(name: str) -> None:
        quality["issues"][name] = quality["issues"].get(name, 0) + 1

    for raw in postings:
        if not isinstance(raw, dict):
            quality["malformed"] += 1
            _quality_issue("not_object")
            filtered.append({"job": {}, "reason": "invalid posting entry"})
            continue
        job, problems = job_normalization.normalize_posting(raw)
        if job is None or "missing_title" in problems:
            quality["malformed"] += 1
            for problem in (problems or ["missing_title"]):
                _quality_issue(problem)
            filtered.append({"job": job or {}, "reason": "invalid posting entry (missing title)"})
            continue
        for problem in problems:
            _quality_issue(problem)
        if "invalid_url" in problems:
            quality["invalid_url"] += 1
        record_incomplete = bool(
            not job.get("posted")
            or any(problem in ("missing_url", "invalid_url", "invalid_posted_date")
                   for problem in problems)
        )
        if record_incomplete:
            quality["incomplete"] += 1
        # Postings without provenance are imports, not verified scanner results.
        job["source"] = job.get("source") or "imported"
        title = str(job.get("title") or "")
        existing_key, existing_entry = _existing_state_entry(state, job)
        incoming_jd = str(job.get("jd_text") or job.get("description") or "")
        existing_jd = str(existing_entry.get("jd_text") or "") if existing_entry else ""
        existing_meta = (existing_entry.get("jd_meta") or {}) if existing_entry else {}
        reuse_existing_jd = bool(existing_jd) and (
            not incoming_jd or existing_meta.get("source") == "manual"
        )
        jd_text = existing_jd if reuse_existing_jd else incoming_jd
        if not reuse_existing_jd and not jd_text and job.get("jd_path"):
            try:
                jd_text = Path(job["jd_path"]).read_text(encoding="utf-8-sig",
                                                         errors="replace")
            except OSError as error:
                warnings.append(
                    f"JDs unavailable for {title or 'posting'}: "
                    + privacy.redact_text(str(error), root=root)
                )
        if not reuse_existing_jd and not jd_text and callable(jd_fetcher):
            try:
                fetched = jd_fetcher(job)
                if isinstance(fetched, str):
                    jd_text = fetched
                elif isinstance(fetched, dict):
                    jd_text = str(fetched.get("jd_text") or fetched.get("description") or "")
            except Exception as error:
                warnings.append(
                    f"JD retrieval failed for {title or 'posting'}: "
                    + privacy.redact_text(str(error), root=root)
                )
        job["jd_text"] = jd_text

        exclusion = _excluded_by_preferences(job, preferences, jd_text)
        if exclusion:
            filtered.append({"job": job, "reason": exclusion})
            continue
        posted = _parse_date(job.get("posted"))
        if posted is None and require_fresh:
            quality["unknown_date"] += 1
            filtered.append({"job": job, "reason": "unknown posting date"})
            continue
        if posted is not None and (today - posted).days > max_days:
            filtered.append({"job": job,
                             "reason": f"older than {max_days} days (posted {posted.isoformat()})"})
            continue
        title_reason = _title_filter(title, target_titles=target_titles)
        if title_reason:
            filtered.append({"job": job, "reason": title_reason})
            continue
        if _job_location_excluded(job, preferences):
            filtered.append({"job": job,
                             "reason": "non-US location (nationwide US search)"})
            continue
        if any(job_normalization.jobs_identity_match(job, seen) for seen in seen_jobs):
            quality["duplicates"] += 1
            filtered.append({"job": job, "reason": "duplicate (same scan)"})
            continue
        seen_jobs.append(job)
        if existing_entry is not None and is_submission_protected(existing_entry):
            if existing_key:
                job["key"] = existing_key
            entry = _upsert_entry(
                state, job, jd_text, {}, root=root, today=today,
                jd_meta={"source": job.get("source") or "imported"}
                if jd_text and not reuse_existing_jd else None,
            )
            protected_keys.add(existing_key or entry.get("key")
                               or opportunity_key(job, root=root))
            results.append(copy.deepcopy(entry["match"]))
            continue
        ignore_folder = ""
        if existing_entry:
            ignore_folder = existing_entry.get("folder") or ""
            if existing_key:
                job["key"] = existing_key
        duplicate = _duplicate_info(job, root, ignore_folder=ignore_folder or None)
        if duplicate.get("tracker_missing"):
            tracker_missing = True
        if duplicate.get("duplicate"):
            quality["duplicates"] += 1
            filtered.append({"job": job,
                             "reason": f"duplicate ({duplicate.get('source', 'known')})"})
            continue
        try:
            match_result = matching_service.evaluate_job(
                job, profile=profile, preferences=preferences,
                candidate_evidence=candidate_evidence, root=root,
            )
        except Exception as error:
            filtered.append({"job": job,
                             "reason": "matching failed: "
                                       + privacy.redact_text(str(error), root=root)})
            continue
        if not match_result["job"].get("url") and job.get("url"):
            match_result["job"]["url"] = job["url"]
        jd_meta = None
        if jd_text and not reuse_existing_jd:
            jd_meta = {"source": job.get("source") or "imported"}
        entry = _upsert_entry(state, job, jd_text, match_result, root=root, today=today,
                              jd_meta=jd_meta)
        # Review-folder lifecycle: every eligible discovery gets/reuses exactly
        # one folder under job_search/current containing only
        # job_description.txt + job_posting.url (identity/state is centralized
        # in runtime/workflow.json; legacy job.json manifests are read-only
        # compatibility). Discovery only — no documents are started here.
        folder = _ensure_discovery_folder(
            state, entry, root, today, is_new=existing_entry is None)
        if entry.get("possible_repost"):
            repost = entry["possible_repost"]
            warnings.append(
                "possible repost: " + str(job.get("company") or "")
                + " / " + str(job.get("title") or "")
                + " resembles rejected requisition "
                + str(repost.get("rejected_job_id") or "unknown")
                + " (new requisition " + str(job.get("job_id") or "unknown")
                + "); flagged for review, not auto-rejected or approved")
        results.append(copy.deepcopy(entry["match"]))
        state["opportunities"][entry["key"]]["match"]["workflow_state"] = entry["state"]

    ranked, omitted = matching_service.rank_evaluated(results)
    for result in ranked:
        key = result.get("workflow_key")
        result["freshness"] = _freshness_for(result.get("job", {}), max_days=max_days,
                                             today=today)
        if key in protected_keys:
            continue
        if key in state["opportunities"]:
            state["opportunities"][key]["match"] = result
            state["opportunities"][key]["match"]["workflow_key"] = key
            state["opportunities"][key]["match"]["workflow_state"] = \
                state["opportunities"][key]["state"]
    state["omitted"] = omitted
    state["filtered"] = filtered
    state["last_discovery"] = {
        "generated_at": _now(),
        "reviewed": len(ranked),
        "filtered": len(filtered),
        "omitted": len(omitted),
        "warnings": warnings,
        "tracker_missing": tracker_missing,
        "quality": quality,
        "filters": {"max_days": max_days,
                    "require_fresh": require_fresh,
                    "target_titles_count": len(target_titles)},
    }
    if isinstance(scan_report, dict):
        state["last_discovery"]["scan_report"] = copy.deepcopy(scan_report)
    save_workflow_state(state, root)

    opportunities = []
    for result in ranked:
        key = result.get("workflow_key")
        entry = state["opportunities"].get(key, {})
        item = copy.deepcopy(result)
        item["workflow_key"] = key
        item["workflow_state"] = entry.get("state", STAGE_DISCOVERED)
        if entry.get("folder"):
            item["folder"] = entry["folder"]
        if entry.get("possible_repost"):
            item["possible_repost"] = copy.deepcopy(entry["possible_repost"])
        if not item.get("freshness"):
            item["freshness"] = _freshness_for(item.get("job", {}), max_days=max_days,
                                               today=today)
        opportunities.append(item)
    return {
        "ok": True,
        "profile_root": str(profile_paths.profile_root(root)),
        "generated_at": _now(),
        "opportunities": opportunities,
        "ranked": opportunities,
        "omitted": omitted,
        "filtered": filtered,
        "warnings": warnings,
        "quality": quality,
        "counts": {"reviewed": len(opportunities), "filtered": len(filtered),
                   "omitted": len(omitted)},
    }


@_serialized_workflow_mutation
def attach_job_description(root=None, key=None, *, jd_text=None, jd_path=None,
                           today=None, profile=None, preferences=None,
                           candidate_evidence=None, source="manual",
                           filename="") -> dict:
    """Attach/refresh a complete JD for an opportunity and re-evaluate it safely."""
    state = load_workflow_state(root)
    entry = state["opportunities"].get(key)
    if not entry:
        return {"ok": False, "error": f"unknown opportunity: {key}"}
    clean_filename, filename_error = _normalize_jd_filename(filename)
    if filename_error:
        return {"ok": False, "error": filename_error}
    text = str(jd_text or "")
    if not text and jd_path:
        try:
            text = Path(jd_path).read_text(encoding="utf-8-sig", errors="replace")
        except OSError as error:
            return {"ok": False, "error": "could not read JD: "
                    + privacy.redact_text(str(error), root=root)}
    if not text.strip():
        return {"ok": False, "error": "job description text is required"}
    if is_submission_protected(entry):
        changed = str(entry.get("jd_text") or "") != text
        record = None
        if changed:
            record = _record_post_submission_change(
                entry, source="jd_attachment", incoming_job=entry.get("job") or {},
                incoming_jd=text,
                incoming_jd_meta={"source": source or "manual", "filename": clean_filename,
                                  "chars": len(text)},
            )
            state["opportunities"][key] = entry
            save_workflow_state(state, root)
        return {
            "ok": True,
            "workflow_key": key,
            "workflow_state": entry.get("state"),
            "match": copy.deepcopy(entry.get("match") or {}),
            "jd_meta": copy.deepcopy(entry.get("jd_meta") or {}),
            "jd_changed": changed,
            "approvals_invalidated": False,
            "snapshot_preserved": True,
            "post_submission_change": copy.deepcopy(record),
            "message": ("post-submission change recorded for review; submitted snapshot preserved"
                        if changed else "submitted job description unchanged; snapshot preserved"),
        }
    if profile is None:
        read = profile_service.read_profile(root)
        profile = read["profile"] if read["valid"] else None
    if preferences is None:
        preferences = preferences_service.load_preferences(root) if profile else {}
    if candidate_evidence is None:
        candidate_evidence = evidence_service.load_candidate_evidence(root)
    old_text = str(entry.get("jd_text") or "")
    changed = old_text != text
    old_meta = entry.get("jd_meta") if isinstance(entry.get("jd_meta"), dict) else {}
    job = dict(entry.get("job") if isinstance(entry.get("job"), dict) else {})
    job["jd_text"] = text
    if jd_path:
        job["jd_path"] = str(jd_path)
    try:
        result = matching_service.evaluate_job(
            job, profile=profile, preferences=preferences,
            candidate_evidence=candidate_evidence, root=root,
        )
    except Exception as error:
        return {
            "ok": False,
            "error": "re-evaluation failed; existing opportunity was not changed: "
                     + privacy.redact_text(str(error), root=root),
            "workflow_key": key,
            "workflow_state": entry.get("state"),
        }
    merged_job = dict(entry["job"])
    merged_job.update(result.get("job") or {})
    merged_job["key"] = key
    result["job"] = merged_job
    result["workflow_key"] = key
    invalidated = False
    if changed:
        invalidated = _invalidate_after_jd_change(entry, "job description attached/replaced")
    entry["job"] = merged_job
    entry["jd_text"] = text
    now = _now()
    incoming_meta = {"source": source or "manual"}
    if clean_filename:
        incoming_meta["filename"] = clean_filename
    if not old_meta.get("attached_at") or changed:
        incoming_meta["attached_at"] = now
    entry["jd_meta"] = _jd_meta_record(old_meta, text, incoming_meta)
    if changed:
        entry["jd_meta"]["changed_at"] = now
    entry["match"] = result
    if entry["state"] in (STAGE_DISCOVERED, STAGE_ANALYZED, STAGE_READY_REVIEW) or invalidated:
        stage, _ = _initial_stage(result)
        if entry["state"] != stage or changed:
            _transition(entry, stage, "job description attached/re-evaluated")
    else:
        entry["updated_at"] = now
    entry["match"]["workflow_state"] = entry["state"]
    # Re-rank all evaluated opportunities without dropping stored jobs.
    all_results = []
    for job_key in state["order"]:
        stored = state["opportunities"].get(job_key)
        if stored and stored.get("match"):
            item = copy.deepcopy(stored["match"])
            item["workflow_key"] = job_key
            item["workflow_state"] = stored.get("state", STAGE_DISCOVERED)
            all_results.append(item)
    try:
        ranked, omitted = matching_service.rank_evaluated(all_results)
    except Exception as error:
        return {
            "ok": False,
            "error": "re-ranking failed; existing opportunity was not changed: "
                     + privacy.redact_text(str(error), root=root),
            "workflow_key": key,
            "workflow_state": entry.get("state"),
        }
    for item in ranked:
        job_key = item.get("workflow_key")
        if job_key in state["opportunities"]:
            state["opportunities"][job_key]["match"] = item
            state["opportunities"][job_key]["match"]["workflow_key"] = job_key
            state["opportunities"][job_key]["match"]["workflow_state"] = \
                state["opportunities"][job_key]["state"]
    state["omitted"] = omitted
    save_workflow_state(state, root)
    try:
        _refresh_minimal_job_files(entry, _resolve_folder(entry, root, today), root)
    except Exception:
        pass  # state is authoritative; a stale minimal copy must not fail attach
    ranked_item = next((item for item in ranked if item.get("workflow_key") == key), result)
    return {
        "ok": True,
        "workflow_key": key,
        "workflow_state": state["opportunities"][key]["state"],
        "match": ranked_item,
        "ranked": ranked,
        "omitted": omitted,
        "jd_meta": copy.deepcopy(entry["jd_meta"]),
        "jd_changed": changed,
        "approvals_invalidated": invalidated,
    }


def _review_summary(entry: dict, result: dict, max_days: int = 7) -> dict:
    job = result.get("job", entry.get("job", {}))
    summary = {
        "workflow_key": entry.get("key"),
        "workflow_state": entry.get("state"),
        "selected": bool(entry.get("selected")),
        "title": job.get("title", ""),
        "company": job.get("company", ""),
        "location": job.get("location", ""),
        "work_mode": job.get("work_mode", "unknown"),
        "url": job.get("url", ""),
        "job_id": job.get("job_id", ""),
        "source": job.get("source", ""),
        "posted": job.get("posted", ""),
        "freshness": _freshness_for(job, max_days=max_days),
        "jd_meta": copy.deepcopy(entry.get("jd_meta") or {}),
        "tier": result.get("tier"),
        "tier_label": result.get("tier_label"),
        "match_score": result.get("match_score"),
        "analysis_completeness": result.get("analysis_completeness"),
        "status": result.get("status"),
        "confidence": result.get("confidence"),
        "ranking": result.get("ranking", {}),
        "ranking_reason": result.get("ranking", {}).get("reason", ""),
        "explanation": result.get("explanation", ""),
        "needs_confirmation": result.get("needs_confirmation", False),
        "hard_constraint": result.get("hard_constraint", False),
        "job": copy.deepcopy(job),
    }
    for field in REVIEW_FIELDS:
        summary[field] = list(result.get(field, []))
    return summary


def review_opportunities(root=None, *, tiers=None, min_score=None, include_incomplete=True,
                         show_omitted=True, text=False) -> dict:
    state = load_workflow_state(root)
    results = []
    for key in state["order"]:
        entry = state["opportunities"].get(key)
        if not entry or not entry.get("match"):
            continue
        item = copy.deepcopy(entry["match"])
        item["workflow_key"] = key
        item["workflow_state"] = entry.get("state", STAGE_DISCOVERED)
        results.append(item)
    ranked, omitted = matching_service.rank_evaluated(
        results, tiers=tiers, min_score=min_score, include_incomplete=include_incomplete
    )
    summaries = []
    discovery_filters = (state.get("last_discovery") or {}).get("filters") or {}
    if not isinstance(discovery_filters, dict):
        discovery_filters = {}
    max_days = discovery_filters.get("max_days", 7)
    try:
        max_days = int(max_days)
    except (TypeError, ValueError):
        max_days = 7
    for result in ranked:
        key = result.get("workflow_key")
        entry = state["opportunities"].get(key)
        if entry:
            summaries.append(_review_summary(entry, result, max_days=max_days))
    omitted_summary = []
    if show_omitted:
        for item in omitted:
            job = item.get("job", {})
            omitted_summary.append({
                "title": job.get("title", ""), "company": job.get("company", ""),
                "location": job.get("location", ""), "url": job.get("url", ""),
                "tier": item.get("tier"), "status": item.get("status"),
                "reason": item.get("reason", ""),
            })
    report = {
        "ok": True,
        "profile_root": str(profile_paths.profile_root(root)),
        "ranked": summaries,
        "omitted": omitted_summary,
        "filtered": state.get("filtered", []) if show_omitted else [],
        "filters": {"tiers": sorted(tiers) if tiers else None, "min_score": min_score,
                    "include_incomplete": include_incomplete},
        "last_discovery": state.get("last_discovery", {}),
    }
    report["text"] = render_review_text(report)
    return report


def render_review_text(report: dict) -> str:
    lines = []
    if not report.get("ranked"):
        lines.append("No opportunities to review.")
    for item in report.get("ranked", []):
        lines.append(
            f"{item.get('ranking', {}).get('rank', '?')}. {item.get('title', '?')} "
            f"@ {item.get('company', '?')} — {item.get('location', '?')} "
            f"[{item.get('work_mode', 'unknown')}]"
        )
        lines.append(f"   URL: {item.get('url', '') or '(none)'}")
        lines.append(
            f"   Tier: {item.get('tier') or 'Incomplete'} ({item.get('tier_label')}) | "
            f"Score: {item.get('match_score') if item.get('match_score') is not None else 'n/a'}"
            f" | Analysis: {item.get('analysis_completeness')} | Status: {item.get('status')}"
        )
        lines.append(f"   Key: {item.get('workflow_key')} | State: {item.get('workflow_state')}")
        for label, field in (
            ("Strong matches", "strong_matching_qualifications"),
            ("Transferable", "transferable_experience"),
            ("Missing mandatory", "mandatory_requirement_gaps"),
            ("Preferred gaps", "preferred_qualification_gaps"),
            ("Needs confirmation", "items_requiring_confirmation"),
        ):
            value = item.get(field) or []
            if value:
                lines.append(f"   {label}: " + "; ".join(str(v) for v in value[:6]))
        if item.get("ranking_reason"):
            lines.append(f"   Ranking: {item['ranking_reason']}")
        if item.get("explanation"):
            lines.append(f"   Explanation: {item['explanation']}")
    omitted = report.get("omitted") or []
    if omitted:
        lines.append(f"Omitted by explicit filters ({len(omitted)}):")
        for item in omitted:
            lines.append(f"  - {item.get('title', '?')} @ {item.get('company', '?')} "
                         f"({item.get('tier') or 'Incomplete'}): {item.get('reason')}")
    filtered = report.get("filtered") or []
    if filtered:
        lines.append(f"Filtered during discovery ({len(filtered)}):")
        for item in filtered[:20]:
            if not isinstance(item, dict):
                continue
            job = item.get("job") if isinstance(item.get("job"), dict) else {}
            lines.append(f"  - {job.get('title', '?')} @ {job.get('company', '?')}: "
                         f"{item.get('reason')}")
    return "\n".join(lines)


def inspect_opportunity(root=None, key=None) -> dict:
    state = load_workflow_state(root)
    entry = state["opportunities"].get(key)
    if not entry:
        return {"ok": False, "error": f"unknown opportunity: {key}"}
    return {
        "ok": True,
        "workflow_key": key,
        "workflow_state": entry.get("state"),
        "selected": bool(entry.get("selected")),
        "job": copy.deepcopy(entry.get("job") if isinstance(entry.get("job"), dict) else {}),
        "match": copy.deepcopy(
            entry.get("match") if isinstance(entry.get("match"), dict) else {}
        ),
        "jd_text": str(entry.get("jd_text") or ""),
        "jd_meta": copy.deepcopy(
            entry.get("jd_meta") if isinstance(entry.get("jd_meta"), dict) else {}
        ),
        "resume": copy.deepcopy(
            entry.get("resume") if isinstance(entry.get("resume"), dict) else {}
        ),
        "questions": copy.deepcopy(
            entry.get("questions") if isinstance(entry.get("questions"), list) else []
        ),
        "questions_reviewed": bool(entry.get("questions_reviewed")),
        "legal_confirmations": copy.deepcopy(
            entry.get("legal_confirmations")
            if isinstance(entry.get("legal_confirmations"), dict) else {}
        ),
        "submission": copy.deepcopy(
            entry.get("submission") if isinstance(entry.get("submission"), dict) else {}
        ),
        "post_submission_changes": copy.deepcopy(
            entry.get("post_submission_changes")
            if isinstance(entry.get("post_submission_changes"), list) else []
        ),
        "post_submission_review_required": bool(
            entry.get("post_submission_review_required")
        ),
        "follow_up_note": str(entry.get("follow_up_note") or ""),
        "folder": entry.get("folder", ""),
        "history": copy.deepcopy(
            entry.get("history") if isinstance(entry.get("history"), list) else []
        ),
        "created_at": entry.get("created_at", ""),
        "updated_at": entry.get("updated_at", ""),
    }


def _resolve_folder(entry: dict, root=None, today=None) -> Path:
    """Resolve a job's folder by stored pointer, then by identity search.

    A stored pointer that exists wins. A stale absolute pointer never wins
    blindly: the actual folder is located by folder name, then by manifest
    opportunity_key, across current/rejected/archive (new and legacy roots).
    Only when nothing is found does a new folder under job_search/current
    get derived from the stable folder name.
    """
    today = today or date.today()
    job = entry.get("job") if isinstance(entry.get("job"), dict) else {}
    stored = entry.get("folder") or job.get("folder")
    if stored:
        path = Path(stored)
        if path.exists():
            return path
        if path.is_absolute():
            found = _find_folder_by_name(path.name, root) or _find_folder_by_key(
                entry.get("key") or job.get("key"), root)
            if found is not None:
                return found
        else:
            for base in _job_search_roots(root):
                candidate = base / path
                if candidate.exists():
                    return candidate
            found = _find_folder_by_name(path.name, root)
            if found is not None:
                return found
    found = _find_folder_by_name(_folder_name(job, today, root=root), root) \
        or _find_folder_by_key(entry.get("key") or job.get("key"), root)
    if found is not None:
        return found
    return profile_paths.job_search_current_dir(root) / _folder_name(job, today, root=root)



def _write_job_artifacts(entry: dict, folder: Path, root=None) -> dict:
    """Write only the minimal visible job-folder files: JD text + posting URL.

    All internal identity/match/question state lives in centralized
    ``runtime/workflow.json``, never as per-job metadata files. Existing legacy report files
    in a folder are left untouched (never deleted here). The single
    documented builder dependency is ``tailoring.json``, written by
    ``prepare_resume``/``save_tailoring_config`` because the build_all/gen
    subprocess reads it from the job folder — the smallest safe exception;
    every other preparation output is ``resume.pdf``/``cover_letter.pdf``.
    """
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    written = {}
    jd_path = folder / "job_description.txt"
    jd_path.write_text(str(entry.get("jd_text") or ""), encoding="utf-8", newline="\n")
    written["job_description"] = str(jd_path)
    url_path = folder / "job_posting.url"
    url = str((entry.get("job") or {}).get("url") or "")
    # Valid Windows Internet Shortcut format (plain URL text is rejected by
    # Explorer as "shortcut is not valid").
    shortcut = f"[InternetShortcut]\r\nURL={url}\r\n" if url else ""
    url_path.write_text(shortcut, encoding="utf-8", newline="")
    written["job_posting_url"] = str(url_path)
    return written


def _refresh_minimal_job_files(entry: dict, folder: Path, root=None) -> bool:
    """Refresh minimal files only on minimal-style folders.

    Legacy folders (identified by a pre-existing ``job-description.md`` and
    no minimal files) are left untouched so user-created work is never
    overwritten by discovery/attach refreshes.
    """
    folder = Path(folder)
    if not folder.is_dir():
        return False
    if ((folder / "job_description.txt").is_file()
            or (folder / "job_posting.url").is_file()
            or not (folder / "job-description.md").is_file()):
        _write_job_artifacts(entry, folder, root)
        return True
    return False


@_serialized_workflow_mutation
def select_opportunity(root=None, key=None, today=None) -> dict:
    state = load_workflow_state(root)
    entry = state["opportunities"].get(key)
    if not entry:
        return {"ok": False, "error": f"unknown opportunity: {key}"}
    blocked = _protected_mutation_blocked(entry, key, "select this opportunity")
    if blocked:
        return blocked
    folder = _resolve_folder(entry, root, today)
    written = _write_job_artifacts(entry, folder, root)
    for other_key, other in state["opportunities"].items():
        if other_key == key or is_submission_protected(other):
            continue
        other["selected"] = False
    state["active_job"] = key
    entry["folder"] = str(folder)
    entry["selected"] = True
    entry["updated_at"] = _now()
    save_workflow_state(state, root)
    return {
        "ok": True,
        "workflow_key": key,
        "workflow_state": entry["state"],
        "folder": str(folder),
        "artifacts": written,
        "next_steps": [
            "review the full match analysis and tailoring brief",
            "prepare the tailored resume for this job folder",
            "review application questions and require explicit answer confirmation",
            "run submission review and obtain explicit human approval before submitting",
        ],
    }


def _tailoring_brief(entry: dict, evidence: dict) -> dict:
    result = entry.get("match", {})
    strong = list(result.get("strong_matching_qualifications", []))
    transferable = list(result.get("transferable_experience", []))
    gaps = list(dict.fromkeys([
        *result.get("missing_qualifications", []),
        *result.get("mandatory_requirement_gaps", []),
        *result.get("preferred_qualification_gaps", []),
    ]))
    job_for_analysis = entry.get("job", {}) if isinstance(entry.get("job"), dict) else {}
    try:
        _analysis = jd_analysis_service.analyze_job_description(
            entry.get("jd_text") or "",
            title=str(job_for_analysis.get("title") or ""),
            company=str(job_for_analysis.get("company") or ""),
            location=str(job_for_analysis.get("location") or ""),
            url=str(job_for_analysis.get("url") or ""),
            job_id=str(job_for_analysis.get("job_id") or ""),
        )
    except Exception:
        _analysis = {}

    def _bounded_texts(section, limit=12):
        items = (section or {}).get("items") or [] if isinstance(section, dict) else []
        return [
            str(item.get("text")) for item in items[:limit]
            if isinstance(item, dict) and item.get("text")
        ]

    _required = _analysis.get("required") or {}
    _preferred = _analysis.get("preferred") or {}
    job_analysis = {
        "completeness": _analysis.get("analysis_completeness"),
        "notes": list(_analysis.get("analysis_notes") or []),
        "required_skills": list(_required.get("skills") or []),
        "required_tools": list(_required.get("tools") or []),
        "required_domain": list(_required.get("domain_knowledge") or []),
        "required_experience": list(_required.get("experience") or []),
        "preferred_skills": list(_preferred.get("skills") or []),
        "preferred_domain": list(_preferred.get("domain_knowledge") or []),
        "responsibilities": list(_analysis.get("responsibilities") or [])[:12],
        "required_items": _bounded_texts(_required),
        "preferred_items": _bounded_texts(_preferred),
    }
    return {
        "schema_version": 1,
        "workflow_key": entry.get("key"),
        "job": copy.deepcopy(entry.get("job", {})),
        "job_analysis": job_analysis,
        "verified_evidence": {
            "skills": list(evidence.get("skills", [])),
            "titles": list(evidence.get("titles", [])),
            "employers": list(evidence.get("employers", [])),
            "education": list(evidence.get("education", [])),
            "certifications": list(evidence.get("certifications", [])),
            "projects": list(evidence.get("projects", [])),
            "experience": copy.deepcopy(evidence.get("experience", [])),
            "terms": list(evidence.get("terms", [])),
            "domain_terms": list(evidence.get("domain_terms", [])),
        },
        "match": {key: result.get(key) for key in (
            "tier", "tier_label", "match_score", "status",
            *REVIEW_FIELDS,
        )},
        "recommendations": {
            "emphasize": [
                {"item": item, "basis": "matched directly to confirmed candidate evidence"}
                for item in strong
            ],
            "transferable": [
                {"item": item, "basis": "related confirmed candidate evidence; label clearly"}
                for item in transferable
            ],
            "do_not_add": [
                {"item": item, "basis": "no verified candidate evidence; do not claim this"}
                for item in gaps
            ],
        },
        "rules": [
            "Use only verified candidate evidence from the confirmed profile/master resume.",
            "Never add skills, accomplishments, responsibilities, or experience not present in "
            "verified evidence.",
            "Do not insert missing/preferred JD keywords to inflate the match score.",
            "Keep the original master resume unchanged; review generated PDFs before use.",
        ],
    }


_STRUCTURAL_CONFIG_KEYS = {
    "key", "folder", "job_id", "url", "company", "title", "location", "posted", "source",
}


def validate_tailoring_config(config: dict, evidence: dict) -> dict:
    """Reject technical terms in a tailoring config that have no verified candidate evidence."""
    if not isinstance(config, dict):
        return {"valid": False, "unsupported_terms": ["config must be a JSON object"]}
    strings = []

    def collect(value, key=None):
        if key in _STRUCTURAL_CONFIG_KEYS:
            return
        if isinstance(value, str):
            strings.append(value)
        elif isinstance(value, dict):
            for nested_key, nested in value.items():
                collect(nested, nested_key)
        elif isinstance(value, list):
            for nested in value:
                collect(nested)

    collect(config)
    text = "\n".join(strings)
    terms = list(dict.fromkeys(
        jd_analysis_service.terms_in(text, jd_analysis_service.TECH_TERMS)
        + jd_analysis_service.terms_in(text, jd_analysis_service.DOMAIN_TERMS)
    ))
    unsupported = sorted(term for term in terms
                         if not matching_service._has_term(evidence, term))
    roles = experience_model.normalize_experience_records(evidence.get("experience", []))
    known_projects = {
        experience_model.normalized_project_name(project.get("name", ""))
        for role in roles for project in role.get("projects", [])
        if experience_model.normalized_project_name(project.get("name", ""))
    }
    invalid_projects = []
    config_error = ""
    requested = config.get("experience_project_order")
    if requested is not None and not isinstance(requested, list):
        config_error = "experience_project_order must be a list of exact project names"
    elif isinstance(requested, list):
        for item in requested:
            if not isinstance(item, str):
                config_error = "experience_project_order must be a list of strings"
                break
            name = item.strip()
            if (name
                    and experience_model.normalized_project_name(name) not in known_projects
                    and name not in invalid_projects):
                invalid_projects.append(name)
    result = {"valid": not unsupported and not invalid_projects and not config_error,
              "unsupported_terms": unsupported}
    if config_error:
        result["error"] = config_error
    if invalid_projects:
        result["invalid_project_names"] = invalid_projects
        result["error"] = ("unknown experience_project_order project(s): "
                           + ", ".join(invalid_projects))
    return result


_SKILL_CATEGORY_KEYWORDS = (
    ("Validation", ("valid", "regression", "hil", "sil", "v&v", "traceab", "defect",
                    "triage", "hld", "poc", "stability", "test case", "scenario",
                    "camera", "perception", "sensor fusion")),
    ("Vehicle Networks & Protocols", ("can", "lin", "ethernet", "some/ip", "uds",
                                      "doip", "autosar", "dds")),
    ("Automation & Programming", ("python", "matlab", "simulink", "labview",
                                  "automation", "script", "gherkin", "appium")),
    ("Validation Tools", ("canoe", "canalyzer", "vehicle spy", "jenkins", "jira",
                          "git", "doors", "testrail", "confluence", "nexus", "jfrog",
                          "mx-suite", "mxvdev", "radmoon", "rad-galaxy", "valuecan",
                          "pycharm")),
    ("Embedded Platforms", ("qnx", "android", "aosp", "embedded", "ecu", "multi-os",
                            "vhal", "ivi", "infotainment", "connectivity")),
    ("Systems & Quality", ("requirement", "rca", "fault", "fishbone", "iso 26262",
                            "fmvss", "signal monitoring", "sensor")),
)
_SKILL_FRAGMENT_PREFIXES = (
    "validation tools:", "engineering tools:", "automation & programming:",
    "automation and programming:", "vehicle networks & protocols:",
    "embedded platforms:", "systems & quality:", "automotive validation:",
    "ai-assisted engineering:",
)
_TERM_DISPLAY = {
    "hil": "HIL", "sil": "SIL", "adas": "ADAS", "ecu": "ECU", "ivI": "IVI",
    "iso 26262": "ISO 26262", "v&v": "V&V",
}


def _clean_skill_fragment(fragment) -> str:
    text = " ".join(str(fragment or "").split()).strip(" ,")
    lowered = text.casefold()
    for prefix in _SKILL_FRAGMENT_PREFIXES:
        if lowered.startswith(prefix):
            return text[len(prefix):].strip(" :")
    return text


def _jd_overlap(text, jd_tokens: set) -> int:
    return len(experience_model.relevance_tokens(str(text or "")) & jd_tokens)


def _detail_sentence(detail, limit: int = 260) -> str:
    text = " ".join(str(detail or "").replace("\u2022", " ").split()).strip()
    if len(text) > limit:
        cut = text[:limit]
        boundary = max(cut.rfind(". "), cut.rfind(", "))
        text = cut[:boundary + 1] if boundary > 80 else cut.rstrip()
    if text and not text.endswith("."):
        text += "."
    return text


def build_tailoring_config(entry: dict, evidence: dict) -> dict:
    """Build a JD-driven tailoring config from verified evidence only.

    Analyzes the stored job description, maps its requirements to verified
    skills/projects, and produces a job-specific summary, grouped skills,
    cover letter, and relevance-ordered project list. Every technical term
    is drawn from evidence-supported vocabulary (enforced again by
    ``validate_tailoring_config``); no facts are invented.
    """
    job = entry.get("job", {}) if isinstance(entry.get("job"), dict) else {}
    jd_text = str(entry.get("jd_text") or "")
    jd_tokens = experience_model.relevance_tokens(jd_text)
    titles = [t for t in (evidence.get("titles") or []) if isinstance(t, str) and t.strip()]
    title0 = titles[0] if titles else "Candidate"

    supported_terms: list[str] = []
    for term in (
        jd_analysis_service.terms_in(jd_text, jd_analysis_service.DOMAIN_TERMS)
        + jd_analysis_service.terms_in(jd_text, jd_analysis_service.TECH_TERMS)
    ):
        if term not in supported_terms and matching_service._has_term(evidence, term):
            supported_terms.append(term)
    supported_terms.sort(key=lambda t: -jd_text.casefold().count(t.casefold()))
    jd_low = jd_text.casefold()
    supported_folded = {t.casefold() for t in supported_terms}

    def _supported(term: str) -> bool:
        return term in supported_folded or matching_service._has_term(evidence, term)

    display_terms = []
    if _supported("adas") and "adas" in jd_low:
        display_terms.append("ADAS validation")
    if _supported("infotainment") and "infotainment" in jd_low:
        display_terms.append("infotainment validation")
    if "validation" in supported_folded and not any(
        "validation" in phrase for phrase in display_terms
    ):
        display_terms.append(
            "automotive validation" if "automotive" in supported_folded else "validation"
        )
    if _supported("integration") and "integration" in jd_low:
        display_terms.append("vehicle integration")
    if _supported("hil") and "hil" in jd_low:
        display_terms.append("HIL testing")
    if _supported("simulation") and "simulation" in jd_low:
        display_terms.append("simulation")
    if _supported("camera") and "camera" in jd_low:
        display_terms.append("camera systems")
    display_terms = display_terms[:3]
    master_summary = " ".join(str(evidence.get("professional_summary") or "").split()).strip()
    if master_summary:
        # Preserve the confirmed master-resume summary substance verbatim;
        # tailoring emphasis lives in skills/experience ordering and cover.
        summary = master_summary
    elif display_terms:
        joined = (
            display_terms[0] if len(display_terms) == 1
            else ", ".join(display_terms[:-1]) + f" and {display_terms[-1]}"
        )
        subject = titles[0] if titles else "Professional"
        summary = f"{subject} with experience in {joined}."
    else:
        summary = "Professional summary to be completed from confirmed profile evidence."

    # Preserve the full confirmed skill inventory: use the master-resume
    # category groups as stored (evidence.skill_groups / parse_skill_groups)
    # and only reorder categories/items by JD relevance. Nothing is dropped
    # for low keyword overlap. Flat ungrouped inventories fall back to
    # keyword categories, still preserving every item.
    skill_groups = evidence.get("skill_groups")
    if not (isinstance(skill_groups, list) and skill_groups):
        try:
            skill_groups = evidence_service.parse_skill_groups(evidence.get("skills") or [])
        except Exception:
            skill_groups = []
    group_rows = []
    for group_index, group in enumerate(skill_groups or []):
        if isinstance(group, (list, tuple)) and len(group) == 2:
            label, items = str(group[0]), list(group[1] or [])
        elif isinstance(group, dict):
            label = str(group.get("label") or group.get("name") or "Skills")
            items = list(group.get("items") or group.get("skills") or [])
        else:
            continue
        scored = [
            (_jd_overlap(str(item), jd_tokens), order, _clean_skill_fragment(item))
            for order, item in enumerate(items) if _clean_skill_fragment(item)
        ]
        scored.sort(key=lambda item: (-item[0], item[1]))
        if scored:
            group_rows.append((label, sum(i[0] for i in scored), group_index, scored))
    if len(group_rows) == 1 and group_rows[0][0] == "Skills":
        grouped: dict[str, list[tuple[int, int, str]]] = {
            name: [] for name, _ in _SKILL_CATEGORY_KEYWORDS
        }
        extras: list[tuple[int, int, str]] = []
        for _score, order, cleaned in group_rows[0][3]:
            lowered = cleaned.casefold()
            category = None
            for name, keywords in _SKILL_CATEGORY_KEYWORDS:
                if any(
                    re.search(rf"(?<![a-z0-9]){re.escape(kw)}(?![a-z0-9])", lowered)
                    if len(kw) <= 4 else kw in lowered
                    for kw in keywords
                ):
                    category = name
                    break
            score = _jd_overlap(cleaned, jd_tokens)
            item = (score, order, cleaned)
            (grouped[category] if category else extras).append(item)
        fallback_rows = []
        for name, items in grouped.items():
            items.sort(key=lambda item: (-item[0], item[1]))
            if items:
                fallback_rows.append((name, sum(i[0] for i in items), items))
        fallback_rows.sort(key=lambda row: -row[1])
        group_rows = [
            (name, score, index, items)
            for index, (name, score, items) in enumerate(fallback_rows)
        ]
        if extras:
            extras.sort(key=lambda item: (-item[0], item[1]))
            group_rows.append((
                "Additional Relevant Skills", sum(i[0] for i in extras),
                len(group_rows), extras,
            ))
    group_rows.sort(key=lambda row: (-row[1], row[2]))
    skills_pairs = [
        [name, ", ".join(text for _, _, text in items)]
        for name, _score, _index, items in group_rows if items
    ]

    roles = experience_model.normalize_experience_records(evidence.get("experience") or [])
    project_rows = []
    for role in roles:
        for project in role.get("projects", []) or []:
            overlap = _jd_overlap(
                " ".join([str(project.get("name", "")), *(project.get("details") or [])]),
                jd_tokens,
            )
            project_rows.append((overlap, role, project))
    project_rows.sort(key=lambda row: -row[0])
    experience_project_order = [
        str(project.get("name")) for _, _, project in project_rows if project.get("name")
    ]

    company = str(job.get("company") or "the company")
    company = company.title() if company.islower() else company
    job_title = str(job.get("title") or "the open role")
    top_terms = display_terms[:2]
    if top_terms:
        focus_joined = top_terms[0] if len(top_terms) == 1 else " and ".join(top_terms)
        focus_verb = "aligns" if len(top_terms) == 1 else "align"
        if titles:
            intro = (
                f"I am applying for the {job_title} role at {company}. "
                f"I currently work as a {title0}, and I am drawn to this role because "
                f"{focus_joined} {focus_verb} closely with my professional background."
            )
        else:
            intro = (
                f"I am applying for the {job_title} role at {company}. "
                f"I am drawn to this role because {focus_joined} {focus_verb} "
                f"closely with my professional background."
            )
    else:
        intro = (
            f"I am applying for the {job_title} role at {company}. "
            f"I would welcome the opportunity to bring my confirmed background "
            f"to this role."
        )
    cover_paras = [intro]
    used_projects = set()
    for _overlap, role, project in project_rows:
        if len(cover_paras) >= 3:
            break
        details = project.get("details") or []
        if not details:
            continue
        best_detail = max(details, key=lambda d: _jd_overlap(d, jd_tokens))
        sentence = _detail_sentence(best_detail)
        if not sentence:
            continue
        name = project.get("name")
        used_projects.add(name)
        employer = str(role.get("employer") or "").strip()
        dates = str(project.get("dates") or "").strip()
        where = f"{name} ({dates})" if dates else str(name)
        lowered = sentence[0].lower() + sentence[1:] if len(sentence) > 1 else sentence
        opener = f"At {employer} on {where}," if employer else f"On {where},"
        if lowered[:2].casefold() == "i ":
            body = lowered
        else:
            body = f"I {lowered}"
        cover_paras.append(f"{opener} {body}")
    if len(cover_paras) < 3:
        for role in roles:
            if len(cover_paras) >= 3:
                break
            for detail in role.get("details", []) or []:
                sentence = _detail_sentence(detail)
                if sentence:
                    cover_paras.append(f"My background also includes this work: {sentence}")
                    break
    if top_terms:
        closing_top = " and ".join(top_terms)
        cover_paras.append(
            f"I would welcome the opportunity to discuss how my experience with "
            f"{closing_top} could contribute to {company}. Thank you for your consideration."
        )
    else:
        cover_paras.append(
            f"I would welcome the opportunity to discuss how my background could "
            f"contribute to {company}. Thank you for your consideration."
        )

    return {
        "summary": summary,
        "cover_company": company,
        "cover_addr": "",
        "skills": skills_pairs,
        "project_order": [],
        "experience_project_order": experience_project_order,
        "cover_paras": cover_paras,
    }


def _default_build_documents(folder: Path, root=None) -> dict:
    env = dict(os.environ)
    env["JOB_AGENT_PROFILE_DIR"] = str(profile_paths.profile_root(root))
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    try:
        completed = subprocess.run(
            [sys.executable, "-B", str(BUILD_ALL), str(folder)],
            cwd=str(ROOT), env=env, capture_output=True, text=True, check=False, timeout=180,
        )
    except Exception as error:
        return {"ok": False,
                "error": "resume build failed to start: "
                         + privacy.redact_text(str(error), root=profile_paths.profile_root(root)),
                "generated_files": []}
    files = sorted(str(path) for path in folder.glob("*.pdf"))
    if completed.returncode != 0:
        return {
            "ok": False,
            "error": privacy.redact_text(
                (completed.stderr or completed.stdout or "resume build failed").strip()[-600:],
                root=profile_paths.profile_root(root),
            ),
            "generated_files": files,
        }
    return {"ok": True, "generated_files": files,
            "stdout": completed.stdout.strip()[-400:]}


def _document_name_stem(root=None) -> str:
    """Title-cased ``First_Last`` stem for tailored document filenames."""
    legal = ""
    try:
        from . import profile_service as _profile_service
        profile = _profile_service.load_profile(root, default={}) or {}
        legal = str((profile.get("identity") or {}).get("legal_name") or "").strip()
    except Exception:
        legal = ""
    parts = legal.split()
    if len(parts) >= 2:
        return f"{parts[0].title()}_{parts[-1].title()}"
    return "Applicant"


def _normalize_generated_pdfs(folder: Path, generated, root=None) -> list[str]:
    """Expose builder outputs in the job folder with the applicant's name.

    Tailored PDFs in the job folder are named
    ``<First>_<Last>_Resume.pdf`` / ``<First>_<Last>_Cover_Letter.pdf``
    (the user's chosen convention); legacy plain names are renamed to the
    named pattern. There is no generated/ mirror.
    """
    stem = _document_name_stem(root)
    resume_name = f"{stem}_Resume.pdf"
    cover_name = f"{stem}_Cover_Letter.pdf"
    folder = Path(folder)
    try:
        folder_resolved = folder.resolve()
    except OSError:
        folder_resolved = folder
    normalized: list[str] = []
    produced_kinds = set()
    for raw in generated or []:
        path = Path(str(raw))
        try:
            in_folder = path.is_file() and path.resolve().parent == folder_resolved
        except OSError:
            in_folder = False
        if not in_folder:
            # A builder file renamed above no longer exists at its old path;
            # its normalized target already represents that document.
            if not path.is_file():
                lname = path.name.casefold()
                kind = ("cover" if "cover" in lname else
                        "resume" if ("resume" in lname or "cv" in lname) else None)
                if kind is not None and kind in produced_kinds:
                    continue
            if str(raw) not in normalized:
                normalized.append(str(raw))
            continue
        name = path.name.casefold()
        if name == resume_name.casefold() or name == "resume.pdf":
            target = folder / resume_name
        elif "cover" in name:
            target = folder / cover_name
        elif "resume" in name or "cv" in name:
            target = folder / resume_name
        else:
            if str(path) not in normalized:
                normalized.append(str(path))
            continue
        if target != path:
            try:
                shutil.copyfile(str(path), str(target))
                path.unlink(missing_ok=True)
            except OSError:
                if str(path) not in normalized:
                    normalized.append(str(path))
                continue
        produced_kinds.add("cover" if target.name == cover_name else "resume")
        if str(target) not in normalized:
            normalized.append(str(target))
    return normalized


def _snapshot_generated_documents(entry: dict, folder: Path, root=None):
    """Preserve every distinct valid generated PDF path before regeneration."""
    roots = _allowed_document_roots(root)
    unique: list[Path] = []
    seen: set[str] = set()
    for candidate in _document_candidates(entry, folder, root):
        try:
            if not candidate.is_file():
                continue
            if not _inside_roots(candidate, roots):
                continue
            if not _safe_document_name(candidate.name):
                continue
            resolved = str(candidate.resolve())
        except OSError:
            continue
        if resolved in seen:
            continue
        seen.add(resolved)
        unique.append(candidate)
    existing_paths = set(seen)
    if not unique:
        return None, [], existing_paths
    # Prior-version snapshots are centralized runtime state, never visible
    # job-folder files.
    versions_dir = profile_paths.runtime_dir(root) / "document_versions" / folder.name
    try:
        versions_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().astimezone().strftime("%Y%m%d-%H%M%S")
        archive = Path(tempfile.mkdtemp(prefix=f"{stamp}-", dir=str(versions_dir)))
    except OSError:
        return None, [], existing_paths
    try:
        folder_resolved = folder.resolve()
    except OSError:
        folder_resolved = folder
    generated_locations = []
    for base, label in (
        (profile_paths.generated_resumes(root), "resumes"),
        (profile_paths.generated_cover_letters(root), "covers"),
    ):
        try:
            generated_locations.append((base.resolve(), label))
        except OSError:
            generated_locations.append((base, label))
    pairs: list[tuple[Path, Path]] = []
    files: list[str] = []
    for index, source in enumerate(unique):
        try:
            resolved_source = source.resolve()
            if resolved_source.parent == folder_resolved:
                relative = Path(source.name)
            else:
                relative = None
                for base, label in generated_locations:
                    try:
                        if resolved_source == base or base in resolved_source.parents:
                            relative = Path(label) / source.name
                            break
                    except ValueError:
                        continue
                if relative is None:
                    relative = Path("other") / f"{index:02d}_{source.name}"
                if (archive / relative).exists():
                    relative = relative.parent / f"{index:02d}_{source.name}"
            destination = archive / relative
            if not _inside_roots(destination, [archive]):
                continue
            destination.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, destination)
            pairs.append((source, destination))
            files.append(relative.as_posix())
        except (OSError, ValueError):
            continue
    if not files:
        shutil.rmtree(archive, ignore_errors=True)
        return None, [], existing_paths
    meta = {"version": archive.name, "archived_at": _now(), "files": files}
    return meta, pairs, existing_paths


def _restore_snapshot(pairs: list[tuple[Path, Path]], root=None) -> None:
    roots = _allowed_document_roots(root)
    for original, backup in pairs:
        try:
            if not backup.is_file():
                continue
            if not _safe_document_name(original.name):
                continue
            if not _inside_roots(original, roots) or not _inside_roots(backup, roots):
                continue
            original.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(backup, original)
        except OSError:
            pass


def _cleanup_new_documents(entry: dict, folder: Path, root, existing_paths: set[str]) -> None:
    roots = _allowed_document_roots(root)
    for candidate in _document_candidates(entry, folder, root):
        try:
            if not candidate.is_file() or not _safe_document_name(candidate.name):
                continue
            if not _inside_roots(candidate, roots):
                continue
            resolved = str(candidate.resolve())
            if resolved in existing_paths:
                continue
            candidate.unlink()
        except OSError:
            continue


@_serialized_workflow_mutation
def prepare_resume(root=None, key=None, *, builder=None, render=True,
                   today=None) -> dict:
    """Prepare the selected job workspace and generate reviewed resume artifacts."""
    state = load_workflow_state(root)
    entry = state["opportunities"].get(key)
    if not entry:
        return {"ok": False, "error": f"unknown opportunity: {key}"}
    blocked = _protected_mutation_blocked(entry, key, "prepare a resume")
    if blocked:
        return blocked
    if not entry.get("selected") and not entry.get("folder"):
        selected = select_opportunity(root, key, today=today)
        if not selected.get("ok"):
            return selected
        state = load_workflow_state(root)
        entry = state["opportunities"][key]
    if entry.get("match", {}).get("analysis_completeness") == "missing":
        return {"ok": False, "error": "full job description unavailable; attach JD before tailoring",
                "workflow_key": key, "workflow_state": entry.get("state")}
    evidence = evidence_service.load_candidate_evidence(root)
    if not evidence.get("usable"):
        return {"ok": False, "error": "confirmed profile has no usable evidence for tailoring",
                "workflow_key": key, "workflow_state": entry.get("state"),
                "candidate_warnings": evidence.get("warnings", [])}
    folder = _resolve_folder(entry, root, today)
    entry["folder"] = str(folder)
    artifacts = _write_job_artifacts(entry, folder, root)
    # The brief is centralized workflow state, not a per-job folder file.
    entry["resume"]["tailoring_brief"] = _tailoring_brief(entry, evidence)
    entry["resume"]["brief"] = ""
    artifacts["tailoring_brief"] = ""
    config_path = folder / "tailoring.json"
    config = storage.read_json(config_path, default=None)
    if not isinstance(config, dict):
        # JD-driven auto-tailoring: build a grounded config from the stored
        # JD + verified evidence instead of requiring a hand-authored file.
        built = build_tailoring_config(entry, evidence)
        cleaned, clean_error = _clean_tailoring_config(built)
        built_validation = (
            validate_tailoring_config(cleaned, evidence) if cleaned is not None else {"valid": False}
        )
        if cleaned is None or not built_validation.get("valid"):
            state["opportunities"][key] = entry
            save_workflow_state(state, root)
            return {
                "ok": False,
                "status": "Needs tailoring config",
                "workflow_key": key,
                "workflow_state": entry.get("state"),
                "folder": str(folder),
                "artifacts": artifacts,
                "error": clean_error or "auto-generated tailoring config failed validation",
                "unsupported_terms": built_validation.get("unsupported_terms", []),
                "recovery": "Write tailoring.json from confirmed master-resume content only, "
                            "then rerun prepare-resume. No PDFs were generated and workflow "
                            "state is kept.",
            }
        payload = dict(cleaned)
        payload["key"] = folder.name
        payload["folder"] = folder.name
        storage.write_json(config_path, payload)
        artifacts["tailoring_config"] = str(config_path)
        config = payload
    validation = validate_tailoring_config(config, evidence)
    if not validation["valid"]:
        if validation.get("invalid_project_names"):
            error = validation.get("error", "unknown experience_project_order project(s)")
            entry["resume"]["last_error"] = error
            state["opportunities"][key] = entry
            save_workflow_state(state, root)
            return {
                "ok": False,
                "status": "Needs review",
                "workflow_key": key,
                "workflow_state": entry.get("state"),
                "folder": str(folder),
                "artifacts": artifacts,
                "error": error,
                "invalid_project_names": validation["invalid_project_names"],
                "recovery": "Update experience_project_order to exact verified nested project "
                            "names from the confirmed profile, or remove the field to use all "
                            "projects with automatic relevance ordering.",
            }
        if validation.get("error") and not validation.get("unsupported_terms"):
            error = validation["error"]
            entry["resume"]["last_error"] = error
            state["opportunities"][key] = entry
            save_workflow_state(state, root)
            return {
                "ok": False,
                "status": "Needs review",
                "workflow_key": key,
                "workflow_state": entry.get("state"),
                "folder": str(folder),
                "artifacts": artifacts,
                "error": error,
                "recovery": "Fix experience_project_order in tailoring.json to be a list of "
                            "exact verified nested project names, then retry.",
            }
        entry["resume"]["last_error"] = \
            "unsupported tailoring terms: " + ", ".join(validation["unsupported_terms"])
        state["opportunities"][key] = entry
        save_workflow_state(state, root)
        return {
            "ok": False,
            "status": "Needs review",
            "workflow_key": key,
            "workflow_state": entry.get("state"),
            "folder": str(folder),
            "artifacts": artifacts,
            "error": "tailoring.json contains unsupported terms with no verified candidate "
                     "evidence",
            "unsupported_terms": validation["unsupported_terms"],
            "recovery": "Remove unsupported claims/keywords from tailoring.json; the match score "
                        "is computed from profile/JD evidence and must not be inflated.",
        }
    if not render:
        state["opportunities"][key] = entry
        save_workflow_state(state, root)
        return {
            "ok": True,
            "rendered": False,
            "status": "Tailoring brief ready",
            "workflow_key": key,
            "workflow_state": entry.get("state"),
            "folder": str(folder),
            "artifacts": artifacts,
            "requires_review": True,
            "next_steps": ["review the tailoring brief and tailoring.json",
                           "rerun prepare-resume without --no-render to generate PDFs"],
        }
    snapshot_meta, snapshot_pairs, before_paths = _snapshot_generated_documents(
        entry, folder, root
    )
    if snapshot_meta:
        versions = entry.setdefault("resume", {}).setdefault("previous_versions", [])
        versions.append(snapshot_meta)
        entry["resume"]["previous_versions"] = versions[-10:]
    try:
        outcome = (builder or _default_build_documents)(folder, root)
    except Exception as error:
        outcome = {"ok": False,
                   "error": privacy.redact_text(str(error), root=profile_paths.profile_root(root)),
                   "generated_files": []}
    if not isinstance(outcome, dict):
        outcome = {"ok": False, "error": "document builder returned an invalid result",
                   "generated_files": []}
    if not outcome.get("ok"):
        if snapshot_pairs:
            _restore_snapshot(snapshot_pairs, root=root)
        _cleanup_new_documents(entry, folder, root, before_paths)
        entry["resume"]["last_error"] = privacy.redact_text(
            str(outcome.get("error", "document generation failed")), root=root
        )
        state["opportunities"][key] = entry
        save_workflow_state(state, root)
        return {
            "ok": False,
            "status": "Resume generation failed",
            "workflow_key": key,
            "workflow_state": entry.get("state"),
            "folder": str(folder),
            "artifacts": artifacts,
            "error": entry["resume"]["last_error"],
            "recovery": "Fix the reported generation issue and rerun prepare-resume; previous "
                        "workflow state and artifacts were preserved.",
        }
    generated = outcome.get("generated_files") or sorted(str(p) for p in folder.glob("*.pdf"))
    if not generated:
        if snapshot_pairs:
            _restore_snapshot(snapshot_pairs, root=root)
        _cleanup_new_documents(entry, folder, root, before_paths)
        entry["resume"]["last_error"] = "document builder reported success but generated no files"
        state["opportunities"][key] = entry
        save_workflow_state(state, root)
        return {
            "ok": False,
            "status": "Resume generation failed",
            "workflow_key": key,
            "workflow_state": entry.get("state"),
            "folder": str(folder),
            "artifacts": artifacts,
            "error": entry["resume"]["last_error"],
            "recovery": "Check the tailoring config/renderer and rerun prepare-resume; previous "
                        "workflow state was preserved.",
        }
    generated = _normalize_generated_pdfs(folder, generated, root=root)
    if not generated:
        if snapshot_pairs:
            _restore_snapshot(snapshot_pairs, root=root)
        entry["resume"]["last_error"] = "document builder reported success but generated no files"
        state["opportunities"][key] = entry
        save_workflow_state(state, root)
        return {
            "ok": False,
            "status": "Resume generation failed",
            "workflow_key": key,
            "workflow_state": entry.get("state"),
            "folder": str(folder),
            "artifacts": artifacts,
            "error": entry["resume"]["last_error"],
            "recovery": "Check the tailoring config/renderer and rerun prepare-resume; previous "
                        "workflow state was preserved.",
        }
    entry["resume"].update({
        "prepared": True,
        "reviewed": False,
        "generated_files": list(generated),
        "last_error": "",
        "prepared_at": _now(),
        "brief": "",
        "rejected_at": "",
        "reject_note": "",
    })
    _transition(entry, STAGE_RESUME_PREPARED, "resume documents generated")
    state["opportunities"][key] = entry
    save_workflow_state(state, root)
    return {
        "ok": True,
        "status": STAGE_RESUME_PREPARED,
        "workflow_key": key,
        "workflow_state": entry["state"],
        "folder": str(folder),
        "artifacts": artifacts,
        "generated_files": entry["resume"]["generated_files"],
        "requires_review": True,
        "next_steps": [
            "review the generated resume/cover letter in the job folder and generated folders",
            "then explicitly approve the resume review with review-resume --approve",
            "review application questions before submission review",
        ],
    }


@_serialized_workflow_mutation
def approve_resume(root=None, key=None, approve=False, note="") -> dict:
    if not approve:
        return {"ok": False, "error": "explicit approval required: review the generated resume, "
                                      "then call with approve=True/--approve"}
    state = load_workflow_state(root)
    entry = state["opportunities"].get(key)
    if not entry:
        return {"ok": False, "error": f"unknown opportunity: {key}"}
    blocked = _protected_mutation_blocked(entry, key, "approve the resume")
    if blocked:
        return blocked
    if not entry.get("resume", {}).get("prepared"):
        return {"ok": False, "error": "no generated resume to review yet; run prepare-resume first"}
    entry["resume"]["reviewed"] = True
    entry["resume"]["reviewed_at"] = _now()
    entry["resume"]["review_note"] = str(note or "")
    entry["resume"]["invalidated_at"] = ""
    entry["resume"]["invalidated_reason"] = ""
    if entry.get("questions_reviewed"):
        _transition(entry, STAGE_QUESTIONS_REVIEWED, "resume and questions reviewed")
    entry["updated_at"] = _now()
    state["opportunities"][key] = entry
    save_workflow_state(state, root)
    return {"ok": True, "workflow_key": key, "workflow_state": entry["state"],
            "resume_reviewed": True,
            "generated_files": entry["resume"].get("generated_files", [])}


_TAILORING_EDITABLE_KEYS = (
    "summary", "skills", "project_order", "experience_project_order",
    "cover_paras", "cover_company", "cover_addr",
)
_TAILORING_STRUCTURAL_KEYS = {"key", "folder"}


def _clean_tailoring_config(config) -> tuple[dict | None, str]:
    if not isinstance(config, dict):
        return None, "tailoring config must be a JSON object"
    unknown = sorted(
        set(config) - set(_TAILORING_EDITABLE_KEYS) - _TAILORING_STRUCTURAL_KEYS
    )
    if unknown:
        return None, "unexpected tailoring fields: " + ", ".join(unknown)
    cleaned: dict = {}
    for key in ("summary", "cover_company", "cover_addr"):
        value = config.get(key, "")
        if value is None:
            value = ""
        if not isinstance(value, str):
            return None, f"{key} must be a string"
        cleaned[key] = value.strip()
    skills = config.get("skills", [])
    if skills is None:
        skills = []
    if not isinstance(skills, list):
        return None, "skills must be a list of [label, text] pairs"
    cleaned_skills = []
    for index, item in enumerate(skills):
        if isinstance(item, dict):
            label = item.get("label", item.get("name", ""))
            text = item.get("text", item.get("value", ""))
        elif isinstance(item, (list, tuple)) and len(item) == 2:
            label, text = item
        else:
            return None, f"skills[{index}] must be a [label, text] pair"
        if not isinstance(label, str) or not isinstance(text, str):
            return None, f"skills[{index}] must contain text values"
        label = label.strip()
        text = text.strip()
        if not label and not text:
            continue
        if not label or not text:
            return None, f"skills[{index}] requires both a label and text"
        cleaned_skills.append([label, text])
    cleaned["skills"] = cleaned_skills
    for key in ("project_order", "experience_project_order", "cover_paras"):
        value = config.get(key, [])
        if value is None:
            value = []
        if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
            return None, f"{key} must be a list of strings"
        cleaned[key] = [item.strip() for item in value if item.strip()]
    return cleaned, ""


@_serialized_workflow_mutation
def ensure_tailoring_brief(root=None, key=None, today=None) -> dict:
    """Write the job workspace + tailoring brief from verified evidence without needing config."""
    state = load_workflow_state(root)
    entry = state["opportunities"].get(key)
    if not entry:
        return {"ok": False, "error": f"unknown opportunity: {key}"}
    blocked = _protected_mutation_blocked(entry, key, "create a tailoring brief")
    if blocked:
        return blocked
    if entry.get("match", {}).get("analysis_completeness") == "missing":
        return {"ok": False, "error": "full job description unavailable; attach JD before tailoring",
                "workflow_key": key, "workflow_state": entry.get("state")}
    evidence = evidence_service.load_candidate_evidence(root)
    if not evidence.get("usable"):
        return {"ok": False, "error": "confirmed profile has no usable evidence for tailoring",
                "workflow_key": key, "workflow_state": entry.get("state"),
                "candidate_warnings": evidence.get("warnings", [])}
    folder = _resolve_folder(entry, root, today)
    entry["folder"] = str(folder)
    artifacts = _write_job_artifacts(entry, folder, root)
    brief = _tailoring_brief(entry, evidence)
    artifacts["tailoring_brief"] = ""
    resume = entry.setdefault("resume", {})
    resume["tailoring_brief"] = brief
    resume["brief"] = ""
    entry["updated_at"] = _now()
    state["opportunities"][key] = entry
    save_workflow_state(state, root)
    return {
        "ok": True,
        "workflow_key": key,
        "workflow_state": entry.get("state"),
        "status": "Tailoring brief ready",
        "brief": brief,
        "artifacts": artifacts,
    }


@_serialized_workflow_mutation
def save_tailoring_config(root=None, key=None, config=None, today=None) -> dict:
    """Validate a reviewable tailoring config against verified evidence and store tailoring.json."""
    state = load_workflow_state(root)
    entry = state["opportunities"].get(key)
    if not entry:
        return {"ok": False, "error": f"unknown opportunity: {key}"}
    blocked = _protected_mutation_blocked(entry, key, "save tailoring configuration")
    if blocked:
        return blocked
    cleaned, error = _clean_tailoring_config(config)
    if cleaned is None:
        return {"ok": False, "error": error}
    evidence = evidence_service.load_candidate_evidence(root)
    validation = validate_tailoring_config(cleaned, evidence)
    if not validation["valid"]:
        if validation.get("invalid_project_names"):
            return {
                "ok": False,
                "error": validation.get("error", "unknown experience_project_order project(s)"),
                "invalid_project_names": validation["invalid_project_names"],
                "unsupported_terms": validation.get("unsupported_terms", []),
            }
        return {
            "ok": False,
            "error": "tailoring contains unsupported terms with no verified candidate evidence: "
                     + ", ".join(validation["unsupported_terms"]),
            "unsupported_terms": validation["unsupported_terms"],
        }
    if not entry.get("selected") and not entry.get("folder"):
        selected = select_opportunity(root, key, today=today)
        if not selected.get("ok"):
            return selected
        state = load_workflow_state(root)
        entry = state["opportunities"][key]
    folder = _resolve_folder(entry, root, today)
    folder.mkdir(parents=True, exist_ok=True)
    payload = dict(cleaned)
    payload["key"] = folder.name
    payload["folder"] = folder.name
    # Documented dependency (smallest safe exception to minimal folders):
    # the build_all/gen subprocess reads <folder>/tailoring.json, so this one
    # intermediate must live in the job folder for rendering to work.
    storage.write_json(folder / "tailoring.json", payload)
    entry["folder"] = str(folder)
    entry["updated_at"] = _now()
    state["opportunities"][key] = entry
    save_workflow_state(state, root)
    return {"ok": True, "workflow_key": key, "config": payload, "validation": validation}


@_serialized_workflow_mutation
def reject_resume(root=None, key=None, note="") -> dict:
    """Return a generated resume to editing without approving it; keeps artifacts/config intact."""
    state = load_workflow_state(root)
    entry = state["opportunities"].get(key)
    if not entry:
        return {"ok": False, "error": f"unknown opportunity: {key}"}
    blocked = _protected_mutation_blocked(entry, key, "reject the resume")
    if blocked:
        return blocked
    submission = entry.get("submission") or {}
    if submission.get("approved"):
        return {"ok": False,
                "error": "cannot reject a resume after submission approval or submission"}
    resume = entry.setdefault("resume", {})
    if not resume.get("prepared"):
        return {"ok": False, "error": "no generated resume to reject"}
    resume["prepared"] = False
    resume["reviewed"] = False
    resume["rejected_at"] = _now()
    resume["reject_note"] = str(note or "")
    if entry.get("state") in (STAGE_RESUME_PREPARED, STAGE_QUESTIONS_REVIEWED):
        _transition(entry, STAGE_READY_REVIEW, "generated resume rejected; returned to editing")
    entry["updated_at"] = _now()
    state["opportunities"][key] = entry
    save_workflow_state(state, root)
    return {
        "ok": True,
        "workflow_key": key,
        "workflow_state": entry.get("state"),
        "resume_reviewed": False,
        "rejected_at": resume["rejected_at"],
    }


def _safe_document_name(value) -> str | None:
    name = str(value or "").strip()
    if not name or name != Path(name).name or "/" in name or "\\" in name:
        return None
    if name in (".", "..") or "\x00" in name or ".." in name:
        return None
    if Path(name).suffix.lower() != ".pdf":
        return None
    return name


def _inside_roots(path: Path, roots: list[Path]) -> bool:
    try:
        resolved = path.resolve()
    except OSError:
        return False
    for root in roots:
        try:
            root_resolved = Path(root).resolve()
        except OSError:
            continue
        if resolved == root_resolved or root_resolved in resolved.parents:
            return True
    return False


def _allowed_document_roots(root=None) -> list[Path]:
    return [
        profile_paths.runtime_dir(root) / "document_versions",
        profile_paths.job_search_current_dir(root),
        profile_paths.job_search_rejected_dir(root),
        profile_paths.job_search_archive_dir(root),
        profile_paths.current_dir(root),
        profile_paths.archive_dir(root),
        profile_paths.generated_resumes(root),
        profile_paths.generated_cover_letters(root),
    ]


def _document_candidates(entry: dict, folder: Path, root=None) -> list[Path]:
    out: list[Path] = []
    folder_name = folder.name
    for base in (folder,
                 profile_paths.generated_resumes(root) / folder_name,
                 profile_paths.generated_cover_letters(root) / folder_name):
        if base.is_dir():
            try:
                out.extend(sorted(base.glob("*.pdf")))
            except OSError:
                pass
    for raw in (entry.get("resume") or {}).get("generated_files") or []:
        if isinstance(raw, str) and raw.strip():
            out.append(Path(raw))
    return out


def generated_documents(root=None, key=None, today=None) -> dict:
    """Safe metadata for the generated resume/cover-letter PDFs tied to one opportunity."""
    state = load_workflow_state(root)
    entry = state["opportunities"].get(key)
    if not entry:
        return {"ok": False, "error": f"unknown opportunity: {key}"}
    folder = _resolve_folder(entry, root, today)
    roots = _allowed_document_roots(root)
    docs: dict[str, dict] = {}
    for candidate in _document_candidates(entry, folder, root):
        name = _safe_document_name(candidate.name)
        if not name or name in docs:
            continue
        if not _inside_roots(candidate, roots) or not candidate.is_file():
            continue
        kind = "Cover letter" if "cover" in name.lower() else "Resume"
        try:
            size = candidate.stat().st_size
            updated = datetime.fromtimestamp(candidate.stat().st_mtime).astimezone().isoformat(
                timespec="seconds"
            )
        except OSError:
            size = 0
            updated = ""
        docs[name] = {"name": name, "kind": kind, "available": True,
                      "size_bytes": size, "updated_at": updated}
    resume = entry.get("resume") or {}
    return {
        "ok": True,
        "workflow_key": key,
        "documents": sorted(docs.values(),
                            key=lambda item: (0 if item["kind"] == "Resume" else 1,
                                              item["name"])),
        "resume": {
            "prepared": bool(resume.get("prepared")),
            "reviewed": bool(resume.get("reviewed")),
            "prepared_at": resume.get("prepared_at", ""),
            "reviewed_at": resume.get("reviewed_at", ""),
            "review_note": resume.get("review_note", ""),
            "rejected_at": resume.get("rejected_at", ""),
            "reject_note": resume.get("reject_note", ""),
            "invalidated_at": resume.get("invalidated_at", ""),
            "invalidated_reason": resume.get("invalidated_reason", ""),
            "previous_versions": copy.deepcopy(resume.get("previous_versions", [])),
            "last_error": str(resume.get("last_error") or ""),
            "requires_review": bool(resume.get("prepared") and not resume.get("reviewed")),
            "has_brief": bool(resume.get("tailoring_brief")
                              or (folder / "tailoring-brief.json").is_file()),
            "has_config": bool((folder / "tailoring.json").is_file()),
        },
    }


def resolve_document(root=None, key=None, name=None, today=None) -> dict:
    """Resolve one generated PDF by safe basename under approved profile directories."""
    safe_name = _safe_document_name(name)
    if not safe_name:
        return {"ok": False, "error": "invalid document name"}
    info = generated_documents(root, key, today)
    if not info.get("ok"):
        return info
    if safe_name not in {document["name"] for document in info["documents"]}:
        return {"ok": False, "error": "document not found"}
    state = load_workflow_state(root)
    entry = state["opportunities"][key]
    folder = _resolve_folder(entry, root, today)
    roots = _allowed_document_roots(root)
    for candidate in _document_candidates(entry, folder, root):
        if candidate.name != safe_name:
            continue
        if not _inside_roots(candidate, roots) or not candidate.is_file():
            continue
        kind = "Cover letter" if "cover" in safe_name.lower() else "Resume"
        return {"ok": True, "name": safe_name, "kind": kind, "path": str(candidate)}
    return {"ok": False, "error": "document not available"}


def tailoring_workspace(root=None, key=None, today=None) -> dict:
    """Reviewable tailoring state (brief, config, validation, generated docs) with no raw paths."""
    state = load_workflow_state(root)
    entry = state["opportunities"].get(key)
    if not entry:
        return {"ok": False, "error": f"unknown opportunity: {key}"}
    folder = _resolve_folder(entry, root, today)
    brief = (entry.get("resume") or {}).get("tailoring_brief")
    if not isinstance(brief, dict):
        brief = storage.read_json(folder / "tailoring-brief.json", default=None)
    if not isinstance(brief, dict):
        brief = None
    config = storage.read_json(folder / "tailoring.json", default=None)
    if not isinstance(config, dict):
        config = None
    evidence = evidence_service.load_candidate_evidence(root)
    validation = validate_tailoring_config(config, evidence) if config is not None else None
    base = storage.read_json(profile_paths.tailoring_base(root), default=None)
    project_keys = sorted(base["PROJECTS"].keys()) if (
        isinstance(base, dict) and isinstance(base.get("PROJECTS"), dict)
    ) else []
    experience_roles = experience_model.normalize_experience_records(
        evidence.get("experience", [])
    )
    experience_project_keys = []
    seen_experience_projects = set()
    for role in experience_roles:
        for project in role.get("projects", []):
            name = project.get("name", "")
            key = experience_model.normalized_project_name(name)
            if name and key not in seen_experience_projects:
                seen_experience_projects.add(key)
                experience_project_keys.append(name)
    docs_info = generated_documents(root, key, today)
    return {
        "ok": True,
        "workflow_key": key,
        "workflow_state": entry.get("state"),
        "job": copy.deepcopy(entry.get("job", {})),
        "brief": brief,
        "config": config,
        "config_validation": validation,
        "project_keys": project_keys,
        "experience_project_keys": experience_project_keys,
        "structured_experience_available": experience_model.experience_has_structured_projects(
            evidence.get("experience", [])
        ),
        "tailoring_base_present": isinstance(base, dict),
        "documents": docs_info.get("documents", []) if docs_info.get("ok") else [],
        "resume": docs_info.get("resume", {}) if docs_info.get("ok") else {},
    }


def _question_record(entry: dict, question: str) -> dict | None:
    records = entry.get("questions")
    if not isinstance(records, list):
        return None
    for record in records:
        if isinstance(record, dict) and record.get("question") == question:
            return record
    return None


def _upsert_question(entry: dict, question: str, update: dict) -> dict:
    if not isinstance(entry.get("questions"), list):
        entry["questions"] = []
    record = _question_record(entry, question)
    if record is None:
        record = {"question": question, "created_at": _now()}
        entry["questions"].append(record)
    update = dict(update)
    for _field in ("proposed_answer", "answer"):
        if _field in update and update[_field] is not None \
                and not isinstance(update[_field], str):
            update[_field] = _answer_display_text(update[_field])
    confirming_for_job = update.get("confirmed_for_job") is True
    approved_reuse = (
        update.get("status") == "approved"
        and update.get("requires_user_confirmation") is False
        and update.get("auto_reusable") is True
        and (update.get("sensitive") is not True or update.get("global_approval") is True)
    )
    if not confirming_for_job and not approved_reuse:
        update["requires_user_confirmation"] = True
        update["auto_reusable"] = False
    _before = {f: record.get(f) for f in (
        "proposed_answer", "answer", "status", "confirmed_for_job",
        "requires_user_confirmation", "auto_reusable", "sensitive")}
    _was_reviewed = entry.get("questions_reviewed")
    record.update(update)
    if not isinstance(update.get("approval"), dict):
        record.pop("approval", None)
    if confirming_for_job:
        record["confirmed_for_job"] = True
        record["jd_fingerprint"] = _entry_jd_fingerprint(entry)
    else:
        record["confirmed_for_job"] = False
        record["confirmed_at"] = ""
        if approved_reuse:
            record["jd_fingerprint"] = _entry_jd_fingerprint(entry)
        else:
            record["jd_fingerprint"] = ""
    record["updated_at"] = _now()
    # A substantively identical refresh (e.g. re-reviewing an already
    # approved bank answer during a fill) does not invalidate the user's
    # completed questions review; any real change still resets it.
    _after = {f: record.get(f) for f in _before}
    entry["questions_reviewed"] = _was_reviewed if _before == _after else False
    return record


def _question_answer_text(record) -> str | None:
    """Return the first non-empty stored answer without rewriting legacy records."""
    if not isinstance(record, dict):
        return None
    for field in ("proposed_answer", "answer"):
        value = record.get(field)
        if isinstance(value, str) and value.strip():
            return value
        if value is not None and not isinstance(value, str):
            text = _answer_display_text(value)
            if text.strip():
                return text
    return None


def _record_is_pure_answer_bank_suggestion(record) -> bool:
    """True only for the narrow record shapes created for unapplied suggestions."""
    if not isinstance(record, dict):
        return False
    if record.get(APPLICATION_ANSWER_MARKER) is True:
        return False
    if record.get("confirmed_for_job") is True or record.get("status") == "confirmed_for_job":
        return False
    source = record.get("source")
    if not isinstance(source, dict) or str(source.get("type") or "") != "answer_bank":
        return False
    status = record.get("status")
    requires = record.get("requires_user_confirmation")
    auto = record.get("auto_reusable")
    sensitive = record.get("sensitive")
    if status == "approved":
        return requires is False and auto is True and sensitive is not True
    if status == "needs_confirmation":
        return requires is True and auto is False and sensitive is not True
    if status == "restricted":
        return requires is True and auto is False and sensitive is True
    return False


def _record_has_application_answer(record) -> bool:
    """True when a workflow question record contains an application-specific answer."""
    if not isinstance(record, dict):
        return False
    if _question_answer_text(record) is None:
        return False
    marker = record.get(APPLICATION_ANSWER_MARKER)
    if marker is True:
        return True
    if record.get("confirmed_for_job") is True or record.get("status") == "confirmed_for_job":
        return True
    if marker is not None and not isinstance(marker, bool):
        return True
    source = record.get("source")
    source_type = str(source.get("type") or "") if isinstance(source, dict) else ""
    if marker is False:
        # Respect an explicit unapplied-suggestion marker only while the record still has
        # pure-suggestion shape; conflicting/corrupt metadata fails closed as an answer.
        return not _record_is_pure_answer_bank_suggestion(record)
    if source_type != "answer_bank":
        return True
    # Legacy unmarked Answer Bank-origin records with an invalidation history are ambiguous
    # and must preserve the saved answer rather than being treated as fresh suggestions.
    if record.get("invalidated_at") or record.get("invalidated_reason"):
        return True
    # Positive identification of legacy pure suggestions; all other shapes fail closed.
    return not _record_is_pure_answer_bank_suggestion(record)


def _existing_application_answer_text(record) -> str | None:
    """Return saved answer text only for a genuine application-scoped answer record.

    Read-only Answer Bank suggestions are never application answers, even when they carry
    proposed answer text, a status such as ``approved``/``restricted``, or an existing
    suggestion record. Callers that require approval content must use this helper rather
    than ``_question_answer_text`` alone.
    """
    if not isinstance(record, dict):
        return None
    if _record_is_pure_answer_bank_suggestion(record):
        return None
    if not _record_has_application_answer(record):
        return None
    saved = _question_answer_text(record)
    if saved is None:
        return None
    stripped = saved.strip()
    return stripped or None


def _application_question_meta(question: str, matched=None,
                               catalog_version: str = "",
                               source: str = "application") -> dict:
    matched = matched if isinstance(matched, dict) else {}
    return {
        "question_id": str(matched.get("id") or ""),
        "original_question": str(question or ""),
        "category": str(matched.get("category_id") or ""),
        "answer_type": str(matched.get("answer_type") or ""),
        "sensitivity": str(matched.get("sensitivity") or ""),
        "reuse_policy": str(matched.get("reuse_policy") or ""),
        "explicit_confirmation_required": bool(
            matched.get("explicit_confirmation_required")
        ),
        "source": str(source or "application"),
        "scope": banks.SCOPE_APPLICATION,
        "catalog_version": str(catalog_version or ""),
    }


def _application_approval_bind_kwargs(entry: dict, key: str, question: str,
                                      answer: str, *, matched=None, meta=None,
                                      catalog_version: str | None = None) -> dict:
    catalog = catalog_service.load_catalog()
    matched = matched if isinstance(matched, dict) else catalog_service.match_question_reference(
        question, catalog
    )
    if catalog_version is None:
        catalog_version = str(catalog.get("catalog_version") or "") if matched else ""
    if not isinstance(meta, dict):
        source = "application"
        meta = _application_question_meta(question, matched, catalog_version, source)
    question_id = str((matched or {}).get("id") or meta.get("question_id") or "")
    source_identity = {
        "source_type": "application_answer",
        "source_id": f"{key}:{question}",
        "application_key": str(key or ""),
        "question_id": question_id,
        "jd_fingerprint": _entry_jd_fingerprint(entry),
    }
    return {
        "answer": str(answer or ""),
        "answer_type": str((matched or {}).get("answer_type") or meta.get("answer_type") or ""),
        "question_text": str(question or ""),
        "metadata": meta,
        "catalog_question": matched,
        "catalog_version": str(catalog_version or ""),
        "conditional_dependency": None,
        "source_identity": source_identity,
        "scope": banks.SCOPE_APPLICATION,
        "application_key": str(key or ""),
        "policy_restriction_reason": banks._authoritative_restriction_reason(question, meta),
    }


def _application_approval_record(entry: dict, key: str, question: str, answer: str,
                                 *, source: str = "application") -> dict:
    catalog = catalog_service.load_catalog()
    matched = catalog_service.match_question_reference(question, catalog)
    catalog_version = str(catalog.get("catalog_version") or "") if matched else ""
    meta = _application_question_meta(question, matched, catalog_version, source)
    kwargs = _application_approval_bind_kwargs(
        entry, key, question, answer, matched=matched, meta=meta,
        catalog_version=catalog_version,
    )
    now = _now()
    return approval.build_approval(
        **kwargs,
        approved_at=now,
        approved_at_iso=now,
        question_id=str((matched or {}).get("id") or ""),
        sensitivity=str((matched or {}).get("sensitivity") or ""),
        reuse_policy=str((matched or {}).get("reuse_policy") or ""),
    )


def _application_approval_valid(entry: dict, record: dict) -> tuple[bool, dict]:
    raw = record.get("approval") if isinstance(record, dict) else None
    if not isinstance(raw, dict):
        return False, {
            "valid": False,
            "code": "approval_missing",
            "reason": "application answer lacks content-bound approval",
        }
    answer = _question_answer_text(record) or ""
    question = str(record.get("question") or "")
    key = str(entry.get("key") or "")
    kwargs = _application_approval_bind_kwargs(entry, key, question, answer)
    result = approval.validate_approval(raw, **kwargs)
    return bool(result.get("valid") is True), result


def _unified_candidate_source(candidate: dict) -> dict:
    candidate = candidate if isinstance(candidate, dict) else {}
    return {
        "type": "answer_bank",
        "source_type": candidate.get("source_type", ""),
        "answer_id": candidate.get("answer_id", ""),
        "question": candidate.get("question", ""),
        "status": candidate.get("status", ""),
        "score": candidate.get("score"),
        "reuse_authorized": bool(candidate.get("reuse_authorized")),
        "exact_match": bool(candidate.get("exact_match")),
        "verified_semantic": bool(candidate.get("verified_semantic")),
        "match_classification": candidate.get("match_classification", ""),
        "approval_fingerprint": candidate.get("approval_fingerprint", ""),
        "approval_id": candidate.get("approval_id", ""),
        "scope": candidate.get("scope", ""),
    }


def _review_answer_bank_suggestion(candidates: list, sensitive: bool) -> dict | None:
    """Build a read-only unified Answer Bank candidate suggestion separate from app answers."""
    candidates = candidates if isinstance(candidates, list) else []
    if sensitive:
        candidate = next(
            (item for item in candidates if item.get("status") == "restricted"), None
        )
        if candidate is None:
            candidate = candidates[0] if candidates else None
    else:
        candidate = next(
            (item for item in candidates if item.get("reuse_authorized") is True), None
        )
        if candidate is None:
            candidate = candidates[0] if candidates else None
    if not candidate:
        return None
    answer = candidate.get("answer")
    if not isinstance(answer, str) or not answer.strip():
        return None
    authorized = bool(candidate.get("reuse_authorized"))
    source = _unified_candidate_source(candidate)
    return {
        "available": True,
        "read_only": True,
        "requires_explicit_user_action": True,
        "auto_reusable": False,
        "answer": answer,
        "proposed_answer": answer,
        "question": candidate.get("question", ""),
        "status": candidate.get("status", ""),
        "approved": authorized,
        "reuse_authorized": authorized,
        "exact_match": bool(candidate.get("exact_match")),
        "match_classification": candidate.get("match_classification", ""),
        "sensitive": bool(
            sensitive or candidate.get("status") == "restricted"
            or candidate.get("sensitive")
        ),
        "score": candidate.get("score"),
        "source": source,
        "reason": "read-only Answer Bank candidate; applying it requires explicit "
                  "application-specific save/confirmation",
    }


@_serialized_workflow_mutation
def review_question(root=None, key=None, question="", min_relevance=0.75) -> dict:
    """Search the unified Answer Bank and return a proposal or need for user input.

    Existing application-specific answers are authoritative and are never overwritten by
    Answer Bank suggestions. Only exact trusted matches with valid approval are authorized
    for automatic reuse; lexical scores never authorize reuse.
    """
    question = str(question or "").strip()
    if not question:
        return {"ok": False, "error": "question is required"}
    state = load_workflow_state(root)
    entry = state["opportunities"].get(key)
    if not entry:
        return {"ok": False, "error": f"unknown opportunity: {key}"}
    blocked = _protected_mutation_blocked(entry, key, "review application questions")
    if blocked:
        return blocked
    existing = _question_record(entry, question)
    sensitive = banks.question_requires_restriction(question)
    candidates = unified_answer_service.retrieve_answers(
        question, root=root, limit=5,
        include_global=True, include_profile=True, include_application=False,
        include_unapproved=True,
    )
    authorized_relevant = [
        candidate for candidate in candidates
        if candidate.get("reuse_authorized") is True
        and (candidate.get("exact_match") is True
             or candidate.get("verified_semantic") is True)
        and candidate.get("approval_valid") is True
    ]
    suggestion = _review_answer_bank_suggestion(candidates, sensitive)
    suggestion_fields = {
        "application_answer_present": False,
        "existing_application_answer": False,
        "suggestion": suggestion,
        "answer_bank_suggestion": copy.deepcopy(suggestion) if suggestion else None,
        "suggestion_requires_explicit_user_action": bool(suggestion),
        "requires_explicit_user_action": bool(suggestion),
    }

    if existing and _record_has_application_answer(existing):
        existing_answer = _question_answer_text(existing)
        existing_source = existing.get("source") or {
            "type": "user",
            "status": existing.get("status", "needs_review"),
            "question": question,
        }
        if question_confirmation_valid(entry, existing):
            response = {
                "ok": True,
                "job_key": key,
                "question": question,
                "sensitive": sensitive,
                "min_relevance": min_relevance,
                "status": existing.get("status", "confirmed_for_job"),
                "proposed_answer": existing_answer,
                "source": existing_source,
                "requires_user_confirmation": False,
                "auto_reusable": False,
                "confirmed_for_job": True,
                "record": copy.deepcopy(existing),
                "message": "this question already has explicit per-job confirmation; any "
                           "Answer Bank suggestion is read-only and separate",
            }
            response.update(suggestion_fields)
            response["application_answer_present"] = True
            response["existing_application_answer"] = True
            return response

        # Globally approved reuse stays valid across reviews while the same
        # content-bound approval still verifies against current candidates.
        matching_authorized = next(
            (c for c in authorized_relevant if c.get("answer") == existing_answer),
            None,
        )
        if matching_authorized is not None:
            response = {
                "ok": True,
                "job_key": key,
                "question": question,
                "sensitive": bool(sensitive or existing.get("sensitive")),
                "min_relevance": min_relevance,
                "status": "approved",
                "proposed_answer": existing_answer,
                "source": existing_source,
                "requires_user_confirmation": False,
                "auto_reusable": True,
                "confirmed_for_job": bool(existing.get("confirmed_for_job")),
                "record": copy.deepcopy(existing),
                "message": "globally approved answer still verified; reusable without "
                           "per-application confirmation",
            }
            response.update(suggestion_fields)
            response["application_answer_present"] = True
            response["existing_application_answer"] = True
            return response

        # Clear a stale/invalid confirmation without overwriting the saved answer or silently
        # promoting it; fresh explicit confirmation remains required.
        needs_stale_clear = bool(
            existing.get("confirmed_for_job") is True
            or existing.get("status") in ("confirmed_for_job", "approved")
            or existing.get("requires_user_confirmation") is False
        )
        primary = existing
        if needs_stale_clear:
            stale_sensitive = bool(sensitive or existing.get("sensitive"))
            stale_status = "restricted" if stale_sensitive else "needs_review"
            primary = _upsert_question(entry, question, {
                "status": stale_status,
                "proposed_answer": existing_answer,
                "source": existing_source,
                "requires_user_confirmation": True,
                "auto_reusable": False,
                "sensitive": stale_sensitive,
                "confirmed_for_job": False,
                "confirmed_at": "",
                APPLICATION_ANSWER_MARKER: True,
                "reason": "existing application answer preserved; previous confirmation is "
                          "stale or invalid for the current job description and requires "
                          "fresh explicit confirmation",
            })
            state["opportunities"][key] = entry
            save_workflow_state(state, root)

        primary_answer = _question_answer_text(primary) or existing_answer
        response = {
            "ok": True,
            "job_key": key,
            "question": question,
            "sensitive": sensitive,
            "min_relevance": min_relevance,
            "status": primary.get("status") or "needs_review",
            "proposed_answer": primary_answer,
            "source": primary.get("source") or existing_source,
            "requires_user_confirmation": bool(
                primary.get("requires_user_confirmation", True)
            ),
            "auto_reusable": bool(primary.get("auto_reusable", False)),
            "confirmed_for_job": bool(primary.get("confirmed_for_job", False)),
            "record": copy.deepcopy(primary),
            "message": (
                "existing application answer preserved for this application; "
                + ("Answer Bank suggestion is separate, read-only, and not applied"
                   if suggestion else "no Answer Bank suggestion available")
            ),
        }
        response.update(suggestion_fields)
        response["application_answer_present"] = True
        response["existing_application_answer"] = True
        return response

    existing_answer = None
    if existing:
        saved = _question_answer_text(existing)
        if saved is not None:
            existing_answer = saved.strip()
    existing_source_type = ((existing or {}).get("source") or {}).get("type", "")
    response = {
        "ok": True,
        "job_key": key,
        "question": question,
        "sensitive": sensitive,
        "min_relevance": min_relevance,
        "requires_user_confirmation": True,
        "auto_reusable": False,
    }
    response.update(suggestion_fields)
    if sensitive and not authorized_relevant:
        restricted = [c for c in candidates if c.get("status") == "restricted"]
        proposed = restricted[0] if restricted else (
            authorized_relevant[0] if authorized_relevant else None
        )
        status = "restricted"
        if proposed:
            proposed_answer = proposed.get("answer")
            source = _unified_candidate_source(proposed)
        elif existing_answer:
            proposed_answer = existing_answer
            source = existing.get("source") or {
                "type": "user", "status": "restricted", "question": question
            }
        else:
            proposed_answer = None
            source = {"type": "user_input", "status": "required"}
        update = {
            "status": status,
            "proposed_answer": proposed_answer,
            "source": source,
            "requires_user_confirmation": True,
            "auto_reusable": False,
            "sensitive": True,
            "confirmed_for_job": False,
            "confirmed_at": "",
            APPLICATION_ANSWER_MARKER: False,
            "reason": "legal/immigration/sensitive question requires explicit per-use confirmation",
        }
        message = ("restricted/legal question: ask the user and confirm explicitly for this job; "
                   "never auto-answer or infer eligibility")
    elif authorized_relevant:
        match = authorized_relevant[0]
        status = "approved"
        match_sensitive = bool(
            sensitive
            or match.get("sensitivity") in catalog_service.SENSITIVE_SENSITIVITIES
            or match.get("status") == "restricted"
        )
        match_kind = (
            "exact matching" if match.get("exact_match") is True
            else "verified semantic equivalent matching"
        )
        update = {
            "status": status,
            "proposed_answer": match.get("answer"),
            "source": _unified_candidate_source(match),
            "requires_user_confirmation": False,
            "auto_reusable": True,
            "sensitive": match_sensitive,
            "global_approval": True,
            APPLICATION_ANSWER_MARKER: False,
            "reason": f"{match_kind} globally approved answer",
        }
        message = "globally approved answer found; shows answer and source to the user"
    else:
        candidate = candidates[0] if candidates else None
        preserve_existing = bool(
            existing_answer and existing_source_type not in ("answer_bank", "")
        )
        if preserve_existing:
            status = "needs_review"
            reason = ("existing application answer preserved in the job workspace; "
                      "explicit confirmation required")
            proposed_answer = existing_answer
            source = existing.get("source") or {
                "type": "user", "status": "needs_review", "question": question
            }
            answer_marker = True
        elif candidate:
            status = "needs_confirmation"
            if candidate.get("exact_match") is not True and candidate.get("verified_semantic") is not True:
                reason = ("no exact trusted question match; candidate is informational "
                          "only and requires user confirmation")
            elif candidate.get("approval_valid") is not True or not candidate.get("approved"):
                reason = "candidate answer is not approved; ask the user before reuse"
            else:
                reason = "candidate is not authorized for automatic reuse; ask the user"
            proposed_answer = candidate.get("answer")
            source = _unified_candidate_source(candidate)
            answer_marker = False
        else:
            status = "new_question"
            reason = "no exact trusted approved answer; ask the user for input"
            proposed_answer = None
            source = {"type": "user_input", "status": "required"}
            answer_marker = False
        update = {
            "status": status,
            "proposed_answer": proposed_answer,
            "source": source,
            "requires_user_confirmation": True,
            "auto_reusable": False,
            "sensitive": False,
            APPLICATION_ANSWER_MARKER: answer_marker,
            "reason": reason,
        }
        message = reason
    record = _upsert_question(entry, question, update)
    state["opportunities"][key] = entry
    save_workflow_state(state, root)
    response.update({
        "status": update["status"],
        "proposed_answer": update["proposed_answer"],
        "source": update["source"],
        "requires_user_confirmation": update["requires_user_confirmation"],
        "auto_reusable": update["auto_reusable"],
        "message": message,
        "record": copy.deepcopy(record),
    })
    return response


@_serialized_workflow_mutation
def save_question_answer(root=None, key=None, question="", answer="", approve=False) -> dict:
    """Save a per-opportunity application answer without touching the global Answer Bank."""
    question = str(question or "").strip()
    answer = str(answer or "").strip()
    if not question or not answer:
        return {"ok": False, "error": "question and answer must not be empty"}
    state = load_workflow_state(root)
    entry = state["opportunities"].get(key)
    if not entry:
        return {"ok": False, "error": f"unknown opportunity: {key}"}
    blocked = _protected_mutation_blocked(entry, key, "save an application answer")
    if blocked:
        return blocked
    sensitive = banks.question_requires_restriction(question)
    status = "restricted" if sensitive else "needs_review"
    update = {
        "status": status,
        "proposed_answer": answer,
        "source": {"type": "user", "status": status, "question": question},
        "requires_user_confirmation": True,
        "auto_reusable": False,
        "sensitive": bool(sensitive),
        "confirmed_for_job": False,
        APPLICATION_ANSWER_MARKER: True,
        "reason": (
            "legal/immigration/sensitive answer saved for this application only as "
            "restricted; explicit per-use confirmation still required and global "
            "Answer Bank was not changed"
            if sensitive else
            "answer saved for this application only as needs_review; it stays in the "
            "job workspace and is not written to the global Answer Bank"
        ),
    }
    record = _upsert_question(entry, question, update)
    state["opportunities"][key] = entry
    save_workflow_state(state, root)
    return {
        "ok": True,
        "job_key": key,
        "question": question,
        "answer": answer,
        "scope": "application",
        "stored_in_answer_bank": False,
        "answer_bank_status": status,
        "answer_bank": {
            "ok": True,
            "persisted": False,
            "scope": "application-only",
            "status": status,
            "question": question,
            "answer": answer,
            "global_entry_unchanged": True,
        },
        "status": status,
        "requires_user_confirmation": update["requires_user_confirmation"],
        "auto_reusable": update["auto_reusable"],
        "record": copy.deepcopy(record),
    }


@_serialized_workflow_mutation
def discard_question_record(root=None, key=None, question=""):
    """Remove one spurious question record (a non-question label).

    Only the question record is removed; application records and history
    are never touched.
    """
    question = str(question or "").strip()
    if not question:
        return {"ok": False, "error": "question is required"}
    state = load_workflow_state(root)
    entry = state["opportunities"].get(key)
    if not entry:
        return {"ok": False, "error": f"unknown opportunity: {key}"}
    blocked = _protected_mutation_blocked(entry, key, "discard a question record")
    if blocked:
        return blocked
    records = entry.get("questions") or []
    kept = [r for r in records if str(r.get("question") or "").strip() != question]
    if len(kept) == len(records):
        return {"ok": False, "error": f"question record not found: {question}"}
    entry["questions"] = kept
    state["opportunities"][key] = entry
    save_workflow_state(state, root)
    return {"ok": True, "job_key": key, "question": question,
            "discarded": len(records) - len(kept)}


@_serialized_workflow_mutation
def confirm_question_for_job(root=None, key=None, question="", approve=False,
                             answer=None) -> dict:
    """Explicit per-use confirmation kept only in this opportunity's workflow record."""
    question = str(question or "").strip()
    if not approve:
        return {"ok": False, "error": "explicit confirmation required for this question"}
    state = load_workflow_state(root)
    entry = state["opportunities"].get(key)
    if not entry:
        return {"ok": False, "error": f"unknown opportunity: {key}"}
    blocked = _protected_mutation_blocked(entry, key, "confirm an application answer")
    if blocked:
        return blocked
    existing = _question_record(entry, question)
    answer_text = str(answer).strip() if isinstance(answer, str) and answer.strip() else None
    if answer_text is None and existing:
        saved = _existing_application_answer_text(existing)
        if saved is not None:
            answer_text = saved
    if not answer_text:
        return {
            "ok": False,
            "code": "answer_required",
            "status": "restricted" if banks.question_requires_restriction(question)
            else "needs_review",
            "job_key": key,
            "question": question,
            "requires_user_confirmation": True,
            "auto_reusable": False,
            "error": "an explicit answer is required before confirming this question; "
                     "Answer Bank candidates are never auto-confirmed",
        }
    sensitive = (
        banks.question_requires_restriction(question)
        or bool(existing and existing.get("sensitive"))
    )
    approval_record = _application_approval_record(
        entry, key, question, answer_text, source="per_use_confirmation"
    )
    record = _upsert_question(entry, question, {
        "status": "confirmed_for_job",
        "proposed_answer": answer_text,
        "source": {"type": "per_use_confirmation", "question": question,
                   "status": "restricted" if sensitive else "confirmed_for_application"},
        "requires_user_confirmation": False,
        "auto_reusable": False,
        "sensitive": bool(sensitive),
        "confirmed_for_job": True,
        "confirmed_at": _now(),
        "approval": approval_record,
        APPLICATION_ANSWER_MARKER: True,
        "reason": "explicit per-use confirmation recorded for this application only; "
                  "global Answer Bank was not changed",
    })
    state["opportunities"][key] = entry
    save_workflow_state(state, root)
    answer_bank_status = "restricted" if sensitive else "not_modified"
    return {"ok": True, "job_key": key, "question": question, "status": "confirmed_for_job",
            "answer": answer_text, "scope": "application",
            "stored_in_answer_bank": False, "answer_bank_status": answer_bank_status,
            "requires_user_confirmation": False, "auto_reusable": False,
            "approval": copy.deepcopy(approval_record),
            "approval_fingerprint": approval_record["approval_fingerprint"],
            "approval_version": approval_record["approval_version"],
            "record": copy.deepcopy(record)}


@_serialized_workflow_mutation
def approve_question_answer(root=None, key=None, question="", approve=True) -> dict:
    """Approve/revoke a per-opportunity answer record without touching the global bank."""
    question = str(question or "").strip()
    state = load_workflow_state(root)
    entry = state["opportunities"].get(key)
    if not entry:
        return {"ok": False, "error": f"unknown opportunity: {key}"}
    blocked = _protected_mutation_blocked(entry, key, "change an answer approval")
    if blocked:
        return blocked
    existing = _question_record(entry, question)
    sensitive = (
        banks.question_requires_restriction(question)
        or bool(existing and existing.get("sensitive"))
    )
    existing_answer = _existing_application_answer_text(existing)
    if not existing or not existing_answer:
        return {
            "ok": False,
            "code": "answer_required",
            "status": "restricted" if sensitive else "needs_review",
            "job_key": key,
            "question": question,
            "requires_user_confirmation": True,
            "auto_reusable": False,
            "error": "an explicit application answer is required before approval; read-only "
                     "Answer Bank suggestions cannot be approved as application answers",
        }
    approval_record = None
    if approve:
        status = "approved"
        approval_record = _application_approval_record(
            entry, key, question, existing_answer, source="user"
        )
        update = {
            "status": status,
            "proposed_answer": existing_answer,
            "source": {"type": "user", "status": status, "question": question},
            "requires_user_confirmation": False,
            "auto_reusable": False,
            "sensitive": bool(sensitive),
            "confirmed_for_job": True,
            "confirmed_at": _now(),
            "approval": approval_record,
            APPLICATION_ANSWER_MARKER: True,
            "reason": "answer explicitly approved for this application only; global Answer Bank "
                      "was not changed",
        }
    else:
        status = "restricted" if sensitive else "needs_review"
        update = {
            "status": status,
            "proposed_answer": existing_answer,
            "source": {"type": "user", "status": status, "question": question},
            "requires_user_confirmation": True,
            "auto_reusable": False,
            "sensitive": bool(sensitive),
            "confirmed_for_job": False,
            "confirmed_at": "",
            APPLICATION_ANSWER_MARKER: True,
            "reason": "approval revoked for this application only; global Answer Bank "
                      "was not changed",
        }
    record = _upsert_question(entry, question, update)
    state["opportunities"][key] = entry
    save_workflow_state(state, root)
    result = {
        "ok": True,
        "job_key": key,
        "question": question,
        "status": status,
        "scope": "application",
        "stored_in_answer_bank": False,
        "answer_bank_status": "not_modified",
        "answer_bank": {"ok": True, "persisted": False, "status": "not_modified",
                        "scope": "application-only", "global_entry_unchanged": True},
        "record": copy.deepcopy(record),
    }
    if approval_record is not None:
        result.update({
            "approval": copy.deepcopy(approval_record),
            "approval_fingerprint": approval_record["approval_fingerprint"],
            "approval_version": approval_record["approval_version"],
        })
    return result


@_serialized_workflow_mutation
def edit_question_answer(root=None, key=None, question="", answer="") -> dict:
    """Edit a per-opportunity answer record without touching the global Answer Bank."""
    question = str(question or "").strip()
    answer = str(answer or "").strip()
    if not question or not answer:
        return {"ok": False, "error": "question and answer must not be empty"}
    state = load_workflow_state(root)
    entry = state["opportunities"].get(key)
    if not entry:
        return {"ok": False, "error": f"unknown opportunity: {key}"}
    blocked = _protected_mutation_blocked(entry, key, "edit an application answer")
    if blocked:
        return blocked
    existing = _question_record(entry, question)
    if existing is None:
        return {"ok": False, "error": "no saved application answer exists to edit"}
    sensitive = (
        banks.question_requires_restriction(question)
        or bool(existing.get("sensitive"))
    )
    status = "restricted" if sensitive else "needs_review"
    record = _upsert_question(entry, question, {
        "status": status,
        "proposed_answer": answer,
        "source": {"type": "user", "status": status, "question": question},
        "requires_user_confirmation": True,
        "auto_reusable": False,
        "sensitive": bool(sensitive),
        "confirmed_for_job": False,
        "confirmed_at": "",
        APPLICATION_ANSWER_MARKER: True,
        "reason": "edited application answer saved for this application only; explicit "
                  "confirmation required and global Answer Bank was not changed",
    })
    state["opportunities"][key] = entry
    save_workflow_state(state, root)
    return {
        "ok": True,
        "job_key": key,
        "question": question,
        "answer": answer,
        "status": status,
        "scope": "application",
        "stored_in_answer_bank": False,
        "answer_bank_status": status,
        "answer_bank": {"ok": True, "persisted": False, "status": status,
                        "scope": "application-only", "global_entry_unchanged": True},
        "record": copy.deepcopy(record),
    }


@_serialized_workflow_mutation
def mark_questions_reviewed(root=None, key=None, confirm=False) -> dict:
    if not confirm:
        return {"ok": False, "error": "explicit confirmation required to mark questions reviewed"}
    state = load_workflow_state(root)
    entry = state["opportunities"].get(key)
    if not entry:
        return {"ok": False, "error": f"unknown opportunity: {key}"}
    blocked = _protected_mutation_blocked(entry, key, "mark application questions reviewed")
    if blocked:
        return blocked
    blockers = []
    for record in entry.get("questions", []):
        if question_record_unresolved(entry, record):
            blockers.append(record.get("question", ""))
    if blockers:
        return {"ok": False, "error": "unresolved questions require explicit confirmation",
                "blockers": blockers, "questions": copy.deepcopy(entry["questions"])}
    entry["questions_reviewed"] = True
    entry["questions_reviewed_at"] = _now()
    if entry.get("resume", {}).get("reviewed"):
        _transition(entry, STAGE_QUESTIONS_REVIEWED, "application questions reviewed")
    else:
        entry["updated_at"] = _now()
    state["opportunities"][key] = entry
    save_workflow_state(state, root)
    return {"ok": True, "workflow_key": key, "workflow_state": entry["state"],
            "questions_reviewed": True,
            "resume_reviewed": bool(entry.get("resume", {}).get("reviewed")),
            "next_steps": [] if entry.get("resume", {}).get("reviewed")
            else ["review/approve the generated resume before submission review"]}


@_serialized_workflow_mutation
def confirm_legal_constraint(root=None, key=None, category="", approve=False, note="") -> dict:
    if not approve:
        return {"ok": False, "error": "explicit user confirmation required for legal/eligibility "
                                      "constraint"}
    category = str(category or "").strip()
    if not category:
        return {"ok": False, "error": "constraint category is required"}
    state = load_workflow_state(root)
    entry = state["opportunities"].get(key)
    if not entry:
        return {"ok": False, "error": f"unknown opportunity: {key}"}
    blocked = _protected_mutation_blocked(entry, key, "confirm a legal constraint")
    if blocked:
        return blocked
    entry.setdefault("legal_confirmations", {})[category] = {
        "confirmed": True, "at": _now(), "note": str(note or ""),
        "jd_fingerprint": _entry_jd_fingerprint(entry),
    }
    entry["updated_at"] = _now()
    state["opportunities"][key] = entry
    save_workflow_state(state, root)
    return {"ok": True, "workflow_key": key, "category": category,
            "confirmed": True, "state": entry["state"]}


def _session_blocker(root=None) -> str | None:
    """Migrated guard session/lock protection (Phase 2).

    When a checkpoint session state file exists for this profile, submission
    requires mode ``running`` and a held run lock. Standalone CLI/test use
    without a session state file is unaffected (no session exists to violate).
    """
    path = profile_paths.state_path(root)
    if not path.is_file():
        return None
    session_state = storage.read_json(path, default=None)
    if not isinstance(session_state, dict) or session_state.get("mode") != "running":
        return "session is not running; start a session before submitting"
    try:
        import checkpoint

        status = checkpoint.lock_status(profile_paths.lock_path(root))
        if not status.get("held"):
            return "run lock is not held; start a session before submitting"
    except Exception:
        return None
    return None


def _legal_blocker_pending(entry: dict, root=None):
    """Migrated guard legal-blocker protection: pending ``legal-blockers.json``
    entries (logged per AGENTS rule 4) matched by company + job ID/title."""
    path = profile_paths.legal_blockers(root)
    if not path.is_file():
        return None
    payload = storage.read_json(path, default=None)
    blockers = payload.get("blockers") if isinstance(payload, dict) else payload
    if not isinstance(blockers, list):
        return None

    def _norm(value) -> str:
        return re.sub(r"[^a-z0-9]", "", str(value or "").lower())

    job = entry.get("job") if isinstance(entry.get("job"), dict) else {}
    company = _norm(job.get("company"))
    if not company:
        return None
    job_id = job.get("job_id")
    title = job.get("title")
    for blocker in blockers:
        if not isinstance(blocker, dict):
            continue
        if _norm(blocker.get("company")) != company:
            continue
        blocker_id = blocker.get("job_id")
        blocker_title = blocker.get("job_title") or blocker.get("title")
        if job_id and blocker_id and _norm(blocker_id) != _norm(job_id):
            continue
        if not job_id and title and blocker_title and _norm(blocker_title) != _norm(title):
            continue
        return blocker
    return None


def _submission_blockers(entry: dict, root=None) -> list[str]:
    blockers = []
    match = entry.get("match") or {}
    if match.get("analysis_completeness") == "missing":
        blockers.append("full job description unavailable; analysis incomplete")
    elif match.get("tier") is None:
        blockers.append("job match analysis is incomplete; finish profile/JD evaluation")
        if match.get("hard_constraint"):
            blockers.append("hard constraint or explicit exclusion applies")
    if match.get("hard_constraint"):
        if "hard constraint or explicit exclusion applies" not in blockers:
            blockers.append("hard constraint or explicit exclusion applies")
    resume = entry.get("resume") or {}
    if not resume.get("prepared"):
        blockers.append("resume has not been prepared")
    elif not resume.get("reviewed"):
        blockers.append("resume has not been reviewed and explicitly approved by the user")
    if not entry.get("questions_reviewed"):
        blockers.append("application questions have not been marked reviewed")
    for record in entry.get("questions", []):
        if question_record_unresolved(entry, record):
            blockers.append(f"question requires explicit confirmation: {record.get('question')}")
    confirmed = entry.get("legal_confirmations") or {}
    for item in match.get("constraint_evaluations", []):
        if item.get("status") == "needs_confirmation":
            existing = confirmed.get(item.get("category")) if isinstance(confirmed, dict) else None
            if not _legal_confirmation_valid(entry, existing):
                blockers.append("legal/eligibility confirmation required: " +
                                str(item.get("requirement", item.get("category"))))
    if match.get("items_requiring_confirmation"):
        # Non-legal items requiring confirmation must be acknowledged through explicit legal/
        # question confirmation or resolved before submission; list them clearly.
        for item in match.get("items_requiring_confirmation", []):
            if item not in blockers and not any(
                    record.get("question") == item and record.get("requires_user_confirmation")
                    for record in entry.get("questions", [])):
                # Only block on explicit legal constraints above; other items are advisory in
                # the summary unless they are legal constraints.
                pass
    session_blocker = _session_blocker(root)
    if session_blocker:
        blockers.append(session_blocker)
    # Migrated guard manager-title protection: target-title matches keep the
    # discovery-policy override; manager/director titles are otherwise blocked.
    try:
        from fresh_scan import classify_title

        _job = entry.get("job") if isinstance(entry.get("job"), dict) else {}
        _targets = [
            str(item).strip()
            for item in (preferences_service.load_preferences(root).get("target_titles") or [])
            if str(item).strip()
        ]
        _title_info = classify_title(str(_job.get("title") or ""), target_titles=_targets)
        if _title_info.get("reason") == "manager":
            blockers.append(
                f"manager/director title is excluded: {_job.get('title')}")
    except Exception:
        pass
    pending_legal = _legal_blocker_pending(entry, root)
    if pending_legal:
        question = str(pending_legal.get("question_text") or "").strip()
        blockers.append("legal/eligibility blocker pending: "
                        + (question[:160] or "see legal-blockers.json"))
    # Migrated guard folder protection, narrowed to prepared applications with
    # a stored folder pointer (standalone entries without folders unaffected).
    if resume.get("prepared") and str(entry.get("folder") or ""):
        try:
            resolved_folder = _resolve_folder(entry, root)
        except Exception:
            resolved_folder = None
        if resolved_folder is not None and not resolved_folder.is_dir():
            blockers.append("job folder is missing; prepared documents cannot be verified")
    try:
        duplicate = _duplicate_info(entry.get("job", {}), root,
                                    ignore_folder=entry.get("folder"))
        if duplicate.get("duplicate"):
            blockers.append(f"already recorded as applied ({duplicate.get('source')})")
    except Exception:
        pass
    return blockers


def _mandatory_checks(entry: dict, root=None) -> dict:
    """The two mandatory pre-submission checks, derived from submission blockers.

    Check 1 (completeness): JD/match analysis present, resume prepared and
    reviewed, questions marked reviewed. Check 2 (accuracy): every question
    answer is content-bound approved for this job/JD, legal confirmations are
    fingerprint-valid, no hard constraint, and the job is not already applied.
    Both must pass before any Submit click (enforced again at form level by
    ``browser_application_service``).
    """
    blockers = _submission_blockers(entry, root)
    completeness: list[str] = []
    accuracy: list[str] = []
    for blocker in blockers:
        if (blocker.startswith("question requires")
                or blocker.startswith("legal/eligibility")
                or blocker.startswith("manager/director")
                or "hard constraint" in blocker
                or blocker.startswith("already recorded")):
            accuracy.append(blocker)
        else:
            completeness.append(blocker)
    return {
        "check1_completeness": {"pass": not completeness, "failures": completeness},
        "check2_accuracy": {"pass": not accuracy, "failures": accuracy},
        "pass": not completeness and not accuracy,
    }


@_serialized_workflow_mutation
def submission_review(root=None, key=None) -> dict:
    state = load_workflow_state(root)
    entry = state["opportunities"].get(key)
    if not entry:
        return {"ok": False, "error": f"unknown opportunity: {key}"}
    blockers = _submission_blockers(entry, root)
    mandatory_checks = _mandatory_checks(entry, root)
    ready = not blockers and mandatory_checks["pass"]
    if ready and not is_submission_protected(entry):
        if entry.get("state") != STAGE_READY_SUBMISSION:
            _transition(entry, STAGE_READY_SUBMISSION, "submission review passed")
            state["opportunities"][key] = entry
            save_workflow_state(state, root)
    submission = entry.get("submission", {})
    return {
        "ok": True,
        "workflow_key": key,
        "workflow_state": entry.get("state"),
        "ready_for_submission": ready,
        "blockers": blockers,
        "mandatory_checks": mandatory_checks,
        "requires_human_approval": True,
        "human_approved": bool(submission.get("approved")),
        "approved_at": submission.get("approved_at", ""),
        "automatic_submission": False,
        "submit_allowed": bool(ready and submission.get("approved")),
        "job": copy.deepcopy(entry.get("job", {})),
        "folder": entry.get("folder", ""),
        "resume": copy.deepcopy(entry.get("resume", {})),
        "questions": copy.deepcopy(entry.get("questions", [])),
        "legal_confirmations": copy.deepcopy(entry.get("legal_confirmations", {})),
        "submission": copy.deepcopy(submission),
        "summary": {
            "title": entry.get("job", {}).get("title", ""),
            "company": entry.get("job", {}).get("company", ""),
            "location": entry.get("job", {}).get("location", ""),
            "url": entry.get("job", {}).get("url", ""),
            "tier": entry.get("match", {}).get("tier"),
            "score": entry.get("match", {}).get("match_score"),
            "generated_files": list(entry.get("resume", {}).get("generated_files", [])),
        },
        "next_steps": (["show this summary to the user and obtain explicit approval with "
                        "approve-submission --approve"] if ready and not submission.get("approved")
                       else ["resolve blockers before requesting approval"] if not ready
                       else ["submit only after both mandatory checks pass in the visible "
                             "browser, then record-submission --confirm"]),
    }


@_serialized_workflow_mutation
def approve_submission(root=None, key=None, approve=False, note="") -> dict:
    if not approve:
        return {"ok": False, "error": "explicit human approval required before submission"}
    state = load_workflow_state(root)
    entry = state["opportunities"].get(key)
    if not entry:
        return {"ok": False, "error": f"unknown opportunity: {key}"}
    blocked = _protected_mutation_blocked(entry, key, "approve submission")
    if blocked:
        return blocked
    review = submission_review(root, key)
    if not review.get("ok"):
        return review
    if not review.get("ready_for_submission"):
        return {"ok": False, "error": "submission is not ready; resolve blockers first",
                "workflow_key": key, "blockers": review.get("blockers", []),
                "requires_human_approval": True}
    state = load_workflow_state(root)
    entry = state["opportunities"].get(key)
    submission = entry.setdefault("submission", {})
    submission.update({
        "approved": True,
        "approved_at": _now(),
        "approval_note": str(note or ""),
    })
    entry["updated_at"] = _now()
    state["opportunities"][key] = entry
    save_workflow_state(state, root)
    return {
        "ok": True,
        "workflow_key": key,
        "workflow_state": entry.get("state"),
        "human_approved": True,
        "approved_at": submission["approved_at"],
        "automatic_submission": False,
        "next_steps": ["submit in the visible browser only after both mandatory checks "
                       "pass; then record-submission --confirm"],
    }


def _sync_tracker_for_submission(entry: dict, root=None, note="") -> dict:
    submission = entry.setdefault("submission", {})
    if submission.get("tracker_recorded"):
        return {"ok": True, "status": "already_recorded", "tracker_recorded": True}
    job = entry.get("job", {})
    try:
        existing = tracker_service.has_applied(
            job.get("company", ""), job_id=job.get("job_id"), url=job.get("url"),
            title=job.get("title"), root=root,
        )
        if existing.get("applied"):
            submission["tracker_recorded"] = True
            submission["tracker_error"] = ""
            return privacy.redact_sensitive(
                {"ok": True, "status": "duplicate", "applied": True,
                 "duplicate": True, "existing": existing},
                root=root,
            )
        if existing.get("tracker_missing"):
            error = "tracker workbook is missing; workflow state preserved"
            submission["tracker_error"] = error
            return {"ok": False, "status": "Missing", "error": error}
        added = tracker_service.add_application(
            job.get("company", ""), job.get("title", ""), root=root,
            job_id=job.get("job_id") or None, url=job.get("url") or None,
            location=job.get("location") or None,
            posted=job.get("posted") or None, status="Applied",
            match=entry.get("match", {}).get("match_score"),
            notes=str(note or "") or None,
        )
        if added.get("ok"):
            submission["tracker_recorded"] = True
            submission["tracker_error"] = ""
            return privacy.redact_sensitive(added, root=root)
        safe_added = privacy.redact_sensitive(added, root=root)
        submission["tracker_error"] = privacy.redact_text(
            str(added.get("error", "tracker update failed")), root=root
        )
        return safe_added
    except Exception as error:
        safe_error = privacy.redact_text(str(error), root=root)
        submission["tracker_error"] = safe_error
        return {"ok": False, "status": "error", "error": safe_error}


@_serialized_workflow_mutation
def record_submission(root=None, key=None, confirm=False, confirmation_file=None,
                      note="") -> dict:
    if not confirm:
        return {"ok": False, "error": "explicit confirmation required to record submission"}
    state = load_workflow_state(root)
    entry = state["opportunities"].get(key)
    if not entry:
        return {"ok": False, "error": f"unknown opportunity: {key}"}
    submission = entry.setdefault("submission", {})
    if not submission.get("approved"):
        # Standing authorization (explicitly enabled by the user in
        # preferences) substitutes for per-application human approval; when
        # it is inactive the manual-approval gate is unchanged.
        try:
            from . import preferences_service as _prefs
            _standing = _prefs.standing_authorization(root)
        except Exception:
            _standing = {"enabled": False}
        if _standing.get("enabled") is True:
            submission.update({
                "approved": True,
                "approved_at": _now(),
                "approval_note": "standing submission authorization",
                "standing_authorization_used": True,
            })
        else:
            return {"ok": False,
                    "error": "human approval is required before submission can be recorded",
                    "requires_human_approval": True, "workflow_state": entry.get("state")}
    if is_submission_protected(entry):
        tracker_result = _sync_tracker_for_submission(entry, root, note)
        tracker_warning = privacy.redact_text(
            str(submission.get("tracker_error") or ""), root=root
        )
        submission["tracker_error"] = tracker_warning
        state["opportunities"][key] = entry
        save_workflow_state(state, root)
        return privacy.redact_sensitive(
            {"ok": True, "workflow_key": key, "workflow_state": entry.get("state"),
             "already_recorded": True, "tracker": tracker_result,
             "tracker_recorded": bool(submission.get("tracker_recorded")),
             "tracker_warning": tracker_warning,
             "message": "submission was already recorded; no duplicate tracker entry created"},
            root=root,
        )
    if confirmation_file is not None:
        path = Path(confirmation_file)
        if not path.is_file():
            return {"ok": False, "error": privacy.redact_text(
                        f"confirmation file not found: {confirmation_file}", root=root),
                    "workflow_state": entry.get("state")}
        submission["confirmation_file"] = privacy.redact_text(str(path), root=root)
    tracker_result = _sync_tracker_for_submission(entry, root, note)
    submission.update({
        "submitted": True,
        "submitted_at": _now(),
        "note": str(note or ""),
    })
    tracker_warning = privacy.redact_text(
        str(submission.get("tracker_error") or ""), root=root
    )
    submission["tracker_error"] = tracker_warning
    _transition(entry, STAGE_SUBMITTED, "user recorded submission")
    state["opportunities"][key] = entry
    save_workflow_state(state, root)
    return privacy.redact_sensitive(
        {"ok": True, "workflow_key": key, "workflow_state": entry["state"],
         "submitted_by_user": True, "tracker": tracker_result,
         "tracker_recorded": bool(submission.get("tracker_recorded")),
         "tracker_warning": tracker_warning,
         "recovery": ("Start the tracker with onboarding tracker-init or tracker.py init, then "
                      "record-submission again to sync; workflow state is preserved."
                      if not submission.get("tracker_recorded") else "")},
        root=root,
    )


@_serialized_workflow_mutation
def follow_up(root=None, key=None, note="") -> dict:
    state = load_workflow_state(root)
    entry = state["opportunities"].get(key)
    if not entry:
        return {"ok": False, "error": f"unknown opportunity: {key}"}
    entry["follow_up_note"] = str(note or "")
    _transition(entry, STAGE_FOLLOW_UP, "follow-up/completed")
    entry["updated_at"] = _now()
    state["opportunities"][key] = entry
    save_workflow_state(state, root)
    return {"ok": True, "workflow_key": key, "workflow_state": entry["state"],
            "note": str(note or "")}


def _migrate_legacy_job_folders(root=None) -> dict:
    """Move legacy history/current+archive folders into job_search roots (idempotent).

    Each folder is moved only when its destination does not exist; conflicts
    are reported and left intact. Workflow folder pointers are rewritten for
    moved folders and saved only after the move is verified. Source folders
    are never deleted except by the verified move itself.
    """
    _ensure_job_search_roots(root)
    state = load_workflow_state(root)
    moved = []
    conflicts = []
    pointers_updated = 0
    pairs = [
        (profile_paths.current_dir(root), profile_paths.job_search_current_dir(root)),
        (profile_paths.archive_dir(root), profile_paths.job_search_archive_dir(root)),
    ]
    for source_root, dest_root in pairs:
        if not source_root.is_dir():
            continue
        for folder in sorted(source_root.iterdir()):
            if not folder.is_dir():
                continue
            destination = dest_root / folder.name
            if destination.exists():
                conflicts.append({"name": folder.name, "source": str(folder),
                                  "destination": str(destination),
                                  "reason": "destination_exists"})
                continue
            shutil.move(str(folder), str(destination))
            if not destination.is_dir() or folder.exists():
                conflicts.append({"name": folder.name, "source": str(folder),
                                  "destination": str(destination),
                                  "reason": "move_unverified"})
                continue
            moved.append({"name": folder.name, "from": str(folder), "to": str(destination)})
            for entry in state.get("opportunities", {}).values():
                stored = str(entry.get("folder") or "")
                if stored == str(folder) or (stored and Path(stored).name == folder.name):
                    entry["folder"] = str(destination)
                    pointers_updated += 1
    if pointers_updated:
        save_workflow_state(state, root)
    return {"ok": True, "moved": moved, "conflicts": conflicts,
            "pointers_updated": pointers_updated}


@_serialized_workflow_mutation
def migrate_legacy_job_folders(root=None) -> dict:
    """Public migration entry point (see `_migrate_legacy_job_folders`)."""
    return _migrate_legacy_job_folders(root)


@_serialized_workflow_mutation
def approved_batch_from_folders(root=None) -> dict:
    """Rescan job_search/current from disk and return the approved batch input.

    This is the human-review checkpoint: only folders still present in
    current/ at scan time can be valid. Identity comes from centralized
    workflow state (minimal folders carry no manifest), matched by stored
    folder pointer or deterministic folder name; legacy ``job.json``
    manifests, when present, are reconciled by opportunity_key as a
    read-only compatibility path. Unknown/malformed/incomplete items are
    reported in needs_review (never guessed, never processed from memory).
    Stale-but-unambiguous folder pointers are repaired in place.
    """
    _migrate_legacy_job_folders(root)
    _ensure_job_search_roots(root)
    state = load_workflow_state(root)
    current = profile_paths.job_search_current_dir(root)
    folders = [p for p in sorted(current.iterdir()) if p.is_dir()] if current.is_dir() else []

    manifests: dict[Path, dict | None] = {}
    load_errors: dict[Path, str] = {}
    by_key: dict[str, list[Path]] = {}
    for folder in folders:
        manifest_path = folder / "job.json"
        if not manifest_path.is_file():
            continue  # minimal folder: identity resolves from workflow state below
        manifest = storage.read_json(manifest_path, default=None)
        if not isinstance(manifest, dict):
            load_errors[folder] = "malformed_manifest"
            continue
        manifests[folder] = manifest
        key = str(manifest.get("opportunity_key") or "").strip()
        if key:
            by_key.setdefault(key, []).append(folder)

    by_name: dict[str, list[tuple[str, dict]]] = {}
    for entry_key, entry in (state.get("opportunities") or {}).items():
        if not isinstance(entry, dict):
            continue
        names = set()
        stored = str(entry.get("folder") or "")
        if stored:
            names.add(Path(stored).name)
        entry_job = entry.get("job") if isinstance(entry.get("job"), dict) else {}
        try:
            names.add(_folder_name(entry_job, date.today(), root=root))
        except Exception:
            pass
        for name in names:
            if name:
                by_name.setdefault(name, []).append((str(entry_key), entry))

    valid: list[dict] = []
    needs_review: list[dict] = []
    repaired = 0
    duplicate_keys = {k for k, v in by_key.items() if len(v) > 1}
    for folder in folders:
        if folder in load_errors:
            needs_review.append({"folder": str(folder), "key": None,
                                 "reason": load_errors[folder]})
            continue
        manifest = manifests.get(folder) or {}
        key = str(manifest.get("opportunity_key") or "").strip() or None
        if key and key in duplicate_keys:
            needs_review.append({"folder": str(folder), "key": key,
                                 "reason": "duplicate_identity"})
            continue
        entry = state.get("opportunities", {}).get(key) if key else None
        if entry is None and key:
            needs_review.append({"folder": str(folder), "key": key,
                                 "reason": "unknown_folder"})
            continue
        if entry is None:
            candidates = by_name.get(folder.name, [])
            # Dedupe by key (stored-pointer name and derived name can coincide).
            seen_keys: dict[str, dict] = {}
            for cand_key, cand_entry in candidates:
                seen_keys[cand_key] = cand_entry
            if not seen_keys:
                needs_review.append({"folder": str(folder), "key": None,
                                     "reason": "unknown_folder"})
                continue
            if len(seen_keys) > 1:
                needs_review.append({"folder": str(folder),
                                     "key": next(iter(seen_keys)),
                                     "reason": "duplicate_identity"})
                continue
            key, entry = next(iter(seen_keys.items()))
        job = entry.get("job") if isinstance(entry.get("job"), dict) else {}
        identity_mismatch = False
        man_id = job_normalization.normalized_job_id(manifest.get("job_id") or "")
        job_id = job_normalization.normalized_job_id(job.get("job_id") or "")
        if man_id and job_id and man_id != job_id:
            identity_mismatch = True
        man_url = job_normalization.canonical_url(manifest.get("posting_url") or "")
        job_url = job_normalization.canonical_url(job.get("url") or "")
        if man_url and job_url and man_url != job_url:
            identity_mismatch = True
        if identity_mismatch:
            needs_review.append({"folder": str(folder), "key": key,
                                 "reason": "identity_mismatch"})
            continue
        submission = entry.get("submission") or {}
        if submission.get("submitted") or entry.get("state") in (
                STAGE_SUBMITTED, STAGE_FOLLOW_UP):
            needs_review.append({"folder": str(folder), "key": key,
                                 "reason": "already_submitted"})
            continue
        jd_text = str(entry.get("jd_text") or "")
        completeness = (entry.get("match") or {}).get("analysis_completeness")
        if not jd_text.strip() or completeness != "complete":
            needs_review.append({"folder": str(folder), "key": key,
                                 "reason": "incomplete_jd",
                                 "detail": f"completeness={completeness or 'missing'}"})
            continue
        posting_url = str(job.get("url") or "").strip()
        try:
            from urllib.parse import urlsplit

            parsed = urlsplit(posting_url)
            url_ok = parsed.scheme in ("http", "https") and bool(parsed.netloc)
        except Exception:
            url_ok = False
        if not url_ok:
            needs_review.append({"folder": str(folder), "key": key,
                                 "reason": "missing_url"})
            continue
        stored = str(entry.get("folder") or "")
        if stored and stored != str(folder) and Path(stored).exists():
            needs_review.append({"folder": str(folder), "key": key,
                                 "reason": "stale_pointer",
                                 "detail": f"pointer={stored}"})
            continue
        if stored != str(folder):
            entry["folder"] = str(folder)
            repaired += 1
        match = entry.get("match") or {}
        valid.append({
            "key": key,
            "folder": str(folder),
            "job_id": manifest.get("job_id") or job.get("job_id"),
            "company": manifest.get("company") or job.get("company"),
            "title": manifest.get("title") or job.get("title"),
            "location": manifest.get("location") or job.get("location"),
            "posted": manifest.get("posted") or job.get("posted"),
            "posting_url": posting_url,
            "application_url": manifest.get("application_url") or _application_url_for(job),
            "tier": match.get("tier_label") or match.get("tier"),
            "match_score": match.get("match_score"),
            "possible_repost": bool(manifest.get("possible_repost")),
        })
    if repaired:
        save_workflow_state(state, root)
    return {
        "ok": True,
        "valid": valid,
        "needs_review": needs_review,
        "counts": {"folders": len(folders), "valid": len(valid),
                   "needs_review": len(needs_review)},
        "repaired_pointers": repaired,
        "current_dir": str(current),
    }


def _archive_entry_locked(state: dict, entry: dict, root=None) -> dict:
    """Archive one entry's folder after genuine Applied evidence; core (locked) form."""
    job = entry.get("job") if isinstance(entry.get("job"), dict) else {}
    evidence = bool((entry.get("submission") or {}).get("submitted"))
    if not evidence:
        try:
            existing = tracker_service.has_applied(
                job.get("company", ""), job_id=job.get("job_id"), url=job.get("url"),
                title=job.get("title"), root=root)
            evidence = bool(existing.get("applied"))
        except Exception:
            evidence = False
    if not evidence:
        return {"ok": False, "status": "not_applied",
                "error": "no genuine Applied evidence; refusing to archive"}
    folder = _resolve_folder(entry, root)
    if not folder.is_dir():
        return {"ok": False, "status": "folder_not_found", "folder": str(folder),
                "error": "job folder not found at resolved location"}
    archive_root = profile_paths.job_search_archive_dir(root)
    try:
        already = folder.resolve().parent == archive_root.resolve()
    except OSError:
        already = folder.parent == archive_root
    if already:
        entry["folder"] = str(folder)
        return {"ok": True, "status": "already_archived", "folder": str(folder)}
    _ensure_job_search_roots(root)
    destination = archive_root / folder.name
    if destination.exists():
        return {"ok": False, "status": "conflict", "folder": str(folder),
                "destination": str(destination), "error": "destination already exists"}
    shutil.move(str(folder), str(destination))
    if not destination.is_dir() or folder.exists():
        return {"ok": False, "status": "move_unverified", "folder": str(folder),
                "destination": str(destination), "error": "move could not be verified"}
    entry["folder"] = str(destination)
    return {"ok": True, "status": "moved", "folder": str(folder),
            "destination": str(destination)}


@_serialized_workflow_mutation
def archive_opportunity(root=None, key=None) -> dict:
    """Explicitly archive one Applied job's folder and update its workflow pointer."""
    state = load_workflow_state(root)
    entry = state.get("opportunities", {}).get(key)
    if entry is None:
        return {"ok": False, "error": f"unknown opportunity: {key}"}
    result = _archive_entry_locked(state, entry, root)
    result["workflow_key"] = key
    if result.get("status") in ("moved", "already_archived"):
        save_workflow_state(state, root)
    return result


@_serialized_workflow_mutation
def archive_applied_opportunities(root=None) -> dict:
    """Archive every genuinely-Applied job folder (explicit operation, no heuristic)."""
    _migrate_legacy_job_folders(root)
    state = load_workflow_state(root)
    moved: list[dict] = []
    conflicts: list[dict] = []
    already: list[dict] = []
    changed = False
    for key, entry in list(state.get("opportunities", {}).items()):
        job = entry.get("job") if isinstance(entry.get("job"), dict) else {}
        folder = _resolve_folder(entry, root)
        if not folder.is_dir():
            continue
        result = _archive_entry_locked(state, entry, root)
        record = {"key": key, "name": folder.name, **result}
        if result.get("status") == "moved":
            moved.append(record)
            changed = True
        elif result.get("status") == "already_archived":
            already.append(record)
        elif result.get("status") in ("conflict", "move_unverified"):
            conflicts.append(record)
    if changed:
        save_workflow_state(state, root)
    current = profile_paths.job_search_current_dir(root)
    left = sorted(p.name for p in current.iterdir() if p.is_dir()) if current.is_dir() else []
    return {"ok": True, "moved": moved, "conflicts": conflicts,
            "already_archived": already, "left": left}


def _fetch_jd_text(job: dict):
    """Best-effort JD retrieval for Lever/Greenhouse postings; None when unavailable."""
    import html as _html
    import urllib.request
    from urllib.parse import parse_qs, urlsplit

    url = str(job.get("url") or "").strip()
    if not url:
        return None

    def _strip(raw) -> str:
        text = re.sub(r"<br\s*/?>", "\n", raw or "")
        text = re.sub(r"</(p|li|h[1-6]|div|ul|ol)>", "\n", text)
        text = re.sub(r"<li>", "- ", text)
        text = re.sub(r"<[^>]+>", "", text)
        text = _html.unescape(text)
        text = re.sub(r"[ \t]+\n", "\n", text)
        return re.sub(r"\n{3,}", "\n\n", text).strip()

    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
        segments = [s for s in parts.path.split("/") if s]
        if host == "jobs.lever.co" and len(segments) >= 2:
            api = f"https://api.lever.co/v0/postings/{segments[0]}/{segments[1]}"
            data = json.loads(urllib.request.urlopen(api, timeout=30).read().decode("utf-8-sig"))
            pieces = [_strip(data.get("description", ""))]
            for section in data.get("lists") or []:
                pieces.append(str(section.get("text") or ""))
                pieces.append(_strip(section.get("content", "")))
            body = "\n\n".join(p.strip() for p in pieces if p and p.strip())
            return body or None
        if "greenhouse" in host:
            token = segments[0] if segments else ""
            job_id = ""
            if "jobs" in segments:
                idx = segments.index("jobs")
                job_id = segments[idx + 1] if idx + 1 < len(segments) else ""
            if not job_id:
                job_id = (parse_qs(parts.query).get("gh_jid") or [""])[0]
            if token and job_id:
                api = f"https://boards-api.greenhouse.io/v1/boards/{token}/jobs/{job_id}"
                data = json.loads(urllib.request.urlopen(api, timeout=30).read().decode("utf-8-sig"))
                return _strip(data.get("content", "")) or None
    except Exception:
        return None
    return None


def _batch_portal_label(job: dict):
    url = str(job.get("url") or "").lower()
    if "lever.co" in url:
        return "Lever"
    if "greenhouse" in url:
        return "Greenhouse"
    if "workday" in url:
        return "Workday"
    source = str(job.get("source") or "")
    return source.split(":")[-1] or None


def _batch_tracker_upsert(root, entry: dict, status: str, note: str) -> dict:
    job = entry.get("job") or {}
    score = (entry.get("match") or {}).get("match_score")
    return tracker_service.add_application(
        job.get("company", ""), job.get("title", ""), root=root,
        job_id=job.get("job_id") or None, url=job.get("url") or None,
        location=job.get("location") or None, posted=job.get("posted") or None,
        fit=str(score) if score is not None else None,
        portal=_batch_portal_label(job), status=status, notes=note,
        match=score)


def _batch_persist_outcome(root, key, outcome: dict) -> None:
    state = load_workflow_state(root)
    entry = state.get("opportunities", {}).get(key)
    if entry is None:
        return
    entry["batch_outcome"] = outcome
    save_workflow_state(state, root)


def _batch_identity_answers(profile: dict) -> dict:
    identity = profile.get("identity") if isinstance(profile.get("identity"), dict) else {}
    linkedin = str(identity.get("linkedin") or "").strip()
    if linkedin and not linkedin.lower().startswith(("http://", "https://")):
        linkedin = "https://" + linkedin
    employer = ""
    experience = profile.get("experience") if isinstance(profile.get("experience"), list) else []
    if experience:
        first = experience[0] if isinstance(experience[0], dict) else {}
        employer = str(first.get("employer") or "")
    return {
        "Full name": str(identity.get("legal_name") or ""),
        "Email": str(identity.get("email") or ""),
        "Phone": str(identity.get("phone") or ""),
        "Current location": str(identity.get("location") or ""),
        "Current company": employer,
        "LinkedIn URL": linkedin,
    }


@_serialized_workflow_mutation
def process_approved_batch(root=None, *, page=None, page_factory=None, builder=None,
                           jd_fetcher=None, progress=None) -> dict:
    """Process the approved current/ batch sequentially, one job at a time.

    Per job: JD validate/attach -> tailored documents -> question resolution
    (identity fields pre-confirmed from profile; sensitive/unapproved answers
    are never fabricated and block that job only) -> fill+verify via
    run_application with Submit permanently off. CAPTCHA and other blockers
    are classified to tracker statuses, persisted as per-job batch_outcomes,
    and processing continues with the next job. Already-completed jobs
    (Ready-for-Manual or CAPTCHA-classified in a prior run) are skipped on
    rerun; prepared documents/questions are reused from checkpoint.
    """
    def _progress(message: str) -> None:
        if callable(progress):
            try:
                progress(message)
            except Exception:
                pass

    fetch_jd = jd_fetcher or _fetch_jd_text
    try:
        scan = approved_batch_from_folders(root)
    except Exception as error:  # system-level failure before any job runs
        return {"ok": False, "error": f"approved-batch scan failed: {error}",
                "processed": [], "counts": {}}
    valid = list(scan.get("valid") or [])
    needs_before = list(scan.get("needs_review") or [])
    _progress(f"Approved batch: {len(valid)} valid, {len(needs_before)} need review")

    # Recover incomplete-JD items via ATS retrieval, then rescan from disk.
    recovered: list[str] = []
    for item in needs_before:
        if item.get("reason") != "incomplete_jd" or not item.get("key"):
            continue
        try:
            state0 = load_workflow_state(root)
            entry0 = state0.get("opportunities", {}).get(item["key"]) or {}
            text = fetch_jd(entry0.get("job") or {})
            if text:
                attached = attach_job_description(root, item["key"], jd_text=text)
                if attached.get("ok"):
                    recovered.append(item["key"])
        except Exception:
            continue
    if recovered:
        scan = approved_batch_from_folders(root)
        valid = list(scan.get("valid") or [])
        needs_before = list(scan.get("needs_review") or [])
        _progress(f"Recovered {len(recovered)} job(s) via JD retrieval")

    state0 = load_workflow_state(root)
    scan_keys = {v.get("key") for v in valid} | {n.get("key") for n in needs_before if n.get("key")}
    prior_outcome_keys = {k for k, e in state0.get("opportunities", {}).items()
                           if isinstance(e, dict) and e.get("batch_outcome")}
    moved_out = len(prior_outcome_keys - scan_keys)

    counts = {
        "documents_prepared": 0, "documents_reused": 0, "forms_verified": 0,
        "ready_manual": 0, "captcha_blocked": 0, "needs_review": 0,
        "skipped_blocked": 0, "failed": 0, "already_completed": 0,
        "skipped_needs_review_before": 0,
    }
    processed: list[dict] = []

    def _finish(outcome: dict) -> dict:
        status = outcome.get("status")
        if status in counts:
            counts[status] += 1
        processed.append(outcome)
        _progress(f"  -> {outcome.get('tracker_status') or outcome.get('status')}: "
                  f"{outcome.get('reason') or ''}")
        return outcome

    # Pre-processing needs-review items: already-submitted counts as completed;
    # items with workflow entries get a Needs Review tracker record; unknown
    # folders are only reported (nothing safe to record against).
    for item in needs_before:
        if item.get("reason") == "already_submitted":
            counts["already_completed"] += 1
            continue
        key = item.get("key")
        entry = state0.get("opportunities", {}).get(key) if key else None
        if not key or entry is None:
            counts["skipped_needs_review_before"] += 1
            continue
        reason = f"pre-batch review: {item.get('reason')}" \
            + (f" ({item.get('detail')})" if item.get("detail") else "")
        outcome = {"key": key, "company": (entry.get("job") or {}).get("company"),
                   "title": (entry.get("job") or {}).get("title"),
                   "status": "needs_review", "tracker_status": "Needs Review",
                   "reason": reason, "stage": "scan"}
        _batch_tracker_upsert(root, entry, "Needs Review",
                              f"Batch skipped before processing: {reason}.")
        _batch_persist_outcome(root, key, outcome)
        _finish(outcome)

    profile_read = profile_service.read_profile(root)
    profile = profile_read.get("profile") if profile_read.get("valid") else {}
    identity_answers = _batch_identity_answers(profile if isinstance(profile, dict) else {})

    for index, item in enumerate(valid, start=1):
        key = item.get("key")
        company = item.get("company") or ""
        title = item.get("title") or ""
        _progress(f"[{index}/{len(valid)}] {company} — {title}")
        try:
            outcome = _process_one_approved_job(
                root, item, identity_answers=identity_answers, page=page,
                page_factory=page_factory, builder=builder, fetch_jd=fetch_jd)
        except Exception as error:  # per-job isolation: never abort the batch
            outcome = {"key": key, "company": company, "title": title,
                       "status": "failed", "tracker_status": "Failed",
                       "reason": f"unexpected error: {type(error).__name__}: {error}",
                       "stage": "batch"}
        if outcome.get("status") == "already_completed":
            counts["already_completed"] += 1
            processed.append(outcome)
            _progress("  -> already completed in a previous run; skipped")
            continue
        _batch_persist_outcome(root, key, {
            "status": outcome.get("status"), "reason": outcome.get("reason"),
            "tracker_status": outcome.get("tracker_status"),
            "stage": outcome.get("stage"), "at": date.today().isoformat(),
        })
        try:
            fresh = load_workflow_state(root).get("opportunities", {}).get(key) or {}
            _batch_tracker_upsert(root, fresh, outcome.get("tracker_status") or "Needs Review",
                                  outcome.get("note") or outcome.get("reason") or "")
        except Exception as error:
            outcome["tracker_error"] = f"{type(error).__name__}: {error}"
        if outcome.get("documents_prepared"):
            counts["documents_prepared"] += 1
        if outcome.get("documents_reused"):
            counts["documents_reused"] += 1
        if outcome.get("status") == "ready_manual":
            counts["forms_verified"] += 1
        _finish(outcome)

    report = {
        "ok": True,
        "total_folders": (scan.get("counts") or {}).get("folders", 0),
        "valid_approved": len(valid),
        "needs_review_before": len(needs_before),
        "recovered_jd": recovered,
        "moved_out_of_current": moved_out,
        "counts": counts,
        "processed": processed,
        "needs_review_before_list": needs_before,
    }
    _progress(
        "Batch complete: "
        f"ready={counts['ready_manual']} captcha={counts['captcha_blocked']} "
        f"needs_review={counts['needs_review']} skipped_blocked={counts['skipped_blocked']} "
        f"failed={counts['failed']} already_completed={counts['already_completed']}")
    return report


def _process_one_approved_job(root, item: dict, *, identity_answers: dict, page=None,
                              page_factory=None, builder=None, fetch_jd=None) -> dict:
    """One job through JD -> documents -> questions -> fill+verify (never submits)."""
    from . import browser_application_service as _browser  # lazy: avoids import cycle

    key = item.get("key")
    base = {"key": key, "company": item.get("company"), "title": item.get("title")}

    def _outcome(status, tracker_status, reason, stage, **extra):
        outcome = {**base, "status": status, "tracker_status": tracker_status,
                   "reason": reason, "stage": stage}
        outcome.update(extra)
        return outcome

    state = load_workflow_state(root)
    entry = state.get("opportunities", {}).get(key)
    if entry is None:
        return _outcome("needs_review", "Needs Review", "workflow entry missing", "scan")
    prior = entry.get("batch_outcome") or {}
    if prior.get("status") in ("ready_manual", "captcha_blocked"):
        return {**base, "status": "already_completed",
                "tracker_status": prior.get("tracker_status"),
                "reason": f"completed in previous batch run ({prior.get('status')})",
                "stage": "checkpoint"}

    # A. JD validate / retrieve+attach
    match = entry.get("match") or {}
    if not str(entry.get("jd_text") or "").strip() \
            or match.get("analysis_completeness") == "missing":
        text = None
        try:
            text = (fetch_jd or _fetch_jd_text)(entry.get("job") or {})
        except Exception:
            text = None
        if text:
            attach_job_description(root, key, jd_text=text)
            state = load_workflow_state(root)
            entry = state.get("opportunities", {}).get(key) or entry
            match = entry.get("match") or {}
        if not str(entry.get("jd_text") or "").strip() \
                or match.get("analysis_completeness") == "missing":
            return _outcome("needs_review", "Needs Review",
                            "incomplete JD; retrieval unavailable or failed", "jd")

    # B. Documents (reuse checkpoint when already prepared+reviewed with files)
    folder = _resolve_folder(entry, root)
    resume_info = entry.get("resume") or {}
    def _folder_doc(exact_name: str, *patterns: str):
        if not folder.is_dir():
            return None
        exact = folder / exact_name
        if exact.is_file():
            return exact
        for pattern in patterns:
            found = next(iter(sorted(folder.glob(pattern))), None)
            if found is not None:
                return found
        return None

    resume_pdf = next((Path(p) for p in (resume_info.get("generated_files") or [])
                       if (str(p).endswith("_Resume.pdf") or Path(str(p)).name == "resume.pdf")
                       and Path(p).is_file()), None)
    if resume_pdf is None:
        resume_pdf = _folder_doc("resume.pdf", "*_Resume.pdf")
    cover_pdf = next((Path(p) for p in (resume_info.get("generated_files") or [])
                      if (str(p).endswith("_CoverLetter.pdf")
                          or str(p).endswith("_Cover_Letter.pdf")
                          or Path(str(p)).name == "cover_letter.pdf")
                      and Path(p).is_file()), None)
    if cover_pdf is None:
        cover_pdf = _folder_doc("cover_letter.pdf", "*_Cover_Letter.pdf", "*_CoverLetter.pdf")
    documents_reused = bool(resume_info.get("prepared") and resume_info.get("reviewed")
                            and resume_pdf is not None)
    documents_prepared = False
    if not documents_reused:
        prepared = prepare_resume(root, key, builder=builder)
        if not prepared.get("ok"):
            status = "failed" if prepared.get("status") == "Resume generation failed" \
                else "needs_review"
            tracker_status = "Failed" if status == "failed" else "Needs Review"
            return _outcome(status, tracker_status,
                            f"document preparation failed: {prepared.get('error') or prepared.get('status')}",
                            "documents")
        documents_prepared = True
        # The explicit process-approved invocation is the user's approval to
        # prepare and use these generated documents for this batch run.
        approve_resume(root, key, approve=True,
                       note="Approved via explicit process-approved batch invocation.")
        state = load_workflow_state(root)
        entry = state.get("opportunities", {}).get(key) or entry
        folder = _resolve_folder(entry, root)
        resume_pdf = _folder_doc("resume.pdf", "*_Resume.pdf")
        cover_pdf = _folder_doc("cover_letter.pdf", "*_Cover_Letter.pdf", "*_CoverLetter.pdf")
        if resume_pdf is None:
            return _outcome("failed", "Failed",
                            "document preparation reported success but no resume PDF found",
                            "documents", documents_prepared=True)
    else:
        _batch_tracker_upsert(root, entry, "Application In Progress",
                              "Batch resumed from checkpoint; prepared documents reused.")

    # C. Questions: pre-confirm deterministic identity fields only; anything
    # sensitive/unapproved stays unresolved and blocks only this job.
    if not entry.get("questions_reviewed"):
        for label, value in (identity_answers or {}).items():
            if not str(value or "").strip():
                continue
            try:
                save_question_answer(root, key, label, value)
                confirm_question_for_job(root, key, label, approve=True)
            except Exception:
                continue
        # Records invalidated by a JD attach (or otherwise unresolved) may be
        # resolved only when review finds a genuinely auto-reusable approved
        # answer; anything else stays unresolved -> Needs Review below.
        state = load_workflow_state(root)
        entry = state.get("opportunities", {}).get(key) or entry
        for record in list(entry.get("questions") or []):
            if not question_record_unresolved(entry, record):
                continue
            question_text = str(record.get("question") or "")
            if not question_text:
                continue
            try:
                reviewed = review_question(root, key, question_text)
                if reviewed.get("auto_reusable") and reviewed.get("proposed_answer"):
                    confirm_question_for_job(
                        root, key, question_text, approve=True,
                        answer=reviewed.get("proposed_answer"))
            except Exception:
                continue
        marked = mark_questions_reviewed(root, key, confirm=True)
        if not marked.get("ok"):
            blockers = "; ".join(str(b)[:80] for b in (marked.get("blockers") or []))
            return _outcome("needs_review", "Needs Review",
                            f"unresolved questions: {blockers or marked.get('error')}",
                            "questions", documents_prepared=documents_prepared,
                            documents_reused=documents_reused)
        state = load_workflow_state(root)
        entry = state.get("opportunities", {}).get(key) or entry
        folder = _resolve_folder(entry, root)

    # D. Fill + verify (Submit is never clicked in this phase)
    application_url = item.get("application_url") or _application_url_for(entry.get("job") or {}) \
        or (entry.get("job") or {}).get("url") or ""
    page_obj = page_factory(item) if callable(page_factory) else page
    result = _browser.run_application(
        application_url, {}, key=key, root=root, submit=False, page=page_obj,
        resume_path=str(resume_pdf) if resume_pdf else None,
        cover_path=str(cover_pdf) if cover_pdf else None)
    verification = result.get("verification") or {}
    uploads = verification.get("uploads") or []
    upload_ok = sum(1 for u in uploads if u.get("ok"))
    verified_fields = verification.get("successful_assignments")
    attempted = verification.get("attempted_assignments", len(result.get("filled") or []))
    doc_refs = (f"Resume: {resume_pdf.name if resume_pdf else 'none'}; "
                f"Cover: {cover_pdf.name if cover_pdf else 'none (no cover field used)'}; "
                f"Application URL: {application_url}; "
                f"Verified fields: {verified_fields}/{attempted}; "
                f"Uploads verified: {upload_ok}/{len(uploads)}.")
    status = result.get("status")
    reasons = list(result.get("reasons") or [])
    if status == "filled_verified":
        return _outcome(
            "ready_manual", "Ready for Manual Submission",
            "form filled and verified; ready for manual submission by user",
            "fill", documents_prepared=documents_prepared,
            documents_reused=documents_reused,
            note=f"Fill verified ({verified_fields}/{attempted} fields, uploads {upload_ok}/{len(uploads)}). {doc_refs} "
                 "Next action: user reviews the filled form and submits manually. Not submitted by agent.")
    if status == "paused" and "captcha" in reasons:
        return _outcome(
            "captcha_blocked", "Manual Submission Required — CAPTCHA",
            "CAPTCHA detected on application form; agent cannot solve or bypass it",
            "fill", documents_prepared=documents_prepared,
            documents_reused=documents_reused,
            note=f"CAPTCHA blocker. {doc_refs} Next action: user opens the application URL in their own browser, "
                 "attaches the resume, completes CAPTCHA, and submits manually.")
    if status == "paused" and "mfa_or_verification_code" in reasons:
        return _outcome(
            "needs_review", "Needs Review",
            "MFA/OTP verification required; no code was retrieved or stored (OTP entry is manual)",
            "fill", documents_prepared=documents_prepared,
            documents_reused=documents_reused,
            note=f"MFA verification blocker. {doc_refs} Next action: user completes verification manually.")
    if status == "paused" and any(str(r).startswith("legal_declaration") for r in reasons):
        return _outcome(
            "needs_review", "Needs Review",
            f"legal declaration requires explicit user confirmation: {reasons}",
            "fill", documents_prepared=documents_prepared,
            documents_reused=documents_reused,
            note=f"Legal declaration blocker. {doc_refs} Next action: user reviews/confirms manually.")
    if status == "paused" and ("login_password_field" in reasons or "payment_or_fee" in reasons):
        return _outcome(
            "skipped_blocked", "Skipped — Blocked",
            f"manual-action blocker: {', '.join(reasons)}",
            "fill", documents_prepared=documents_prepared,
            documents_reused=documents_reused,
            note=f"Blocked ({', '.join(reasons)}). {doc_refs} Next action: user action required before this can proceed.")
    if status == "blocked_no_application_form":
        return _outcome(
            "skipped_blocked", "Skipped — Blocked",
            "application form not found at destination",
            "fill", documents_prepared=documents_prepared,
            documents_reused=documents_reused,
            note=f"Application form not found. {doc_refs} Next action: verify the posting/application URL manually.")
    if status == "blocked_mismatch":
        return _outcome(
            "needs_review", "Needs Review",
            f"fill verification failed: {', '.join(reasons) or 'mismatch'}",
            "fill", documents_prepared=documents_prepared,
            documents_reused=documents_reused,
            note=f"Verification failed ({', '.join(reasons)}). {doc_refs} Next action: review form/documents and retry.")
    if status == "paused":
        return _outcome(
            "needs_review", "Needs Review",
            f"unresolved: {', '.join(reasons) or result.get('unresolved')}",
            "fill", documents_prepared=documents_prepared,
            documents_reused=documents_reused,
            note=f"{doc_refs} Next action: resolve the listed items, then rerun the batch.")
    if status == "blocked_workflow":
        return _outcome(
            "needs_review", "Needs Review",
            f"workflow blockers: {', '.join(reasons)}",
            "fill", documents_prepared=documents_prepared,
            documents_reused=documents_reused,
            note=f"{doc_refs} Next action: resolve workflow blockers, then rerun.")
    return _outcome(
        "failed", "Failed",
        f"application fill failed: {status} {', '.join(reasons)}".strip(),
        "fill", documents_prepared=documents_prepared,
        documents_reused=documents_reused,
        note=f"{doc_refs} Next action: investigate failure reason, then rerun.")


# ------------------------------------------------- Gmail evidence reconciliation

_GMAIL_EVIDENCE_SCHEMA_VERSION = 1
_GMAIL_EVIDENCE_MAX_BYTES = 1_000_000
_GMAIL_EVIDENCE_MAX_RECORDS = 500
_GMAIL_ELIGIBLE_STATUSES = {
    "Ready for Manual Submission",
    "Manual Submission Required — CAPTCHA",
    "Manual Application Submission Needed",  # legacy spelling
    "Application In Progress",
}
_GMAIL_APPLIED_STATUSES = {"Applied", "Interview", "Offer", "Rejected"}
_GMAIL_ATS_DOMAINS = {
    "lever.co", "hire.lever.co", "greenhouse.io", "myworkday.com", "workday.com",
    "ashbyhq.com", "smartrecruiters.com", "icims.com", "taleo.net",
    "jobs.lever.co", "boards.greenhouse.io", "job-boards.greenhouse.io",
}
_GMAIL_DISQUALIFIER_RE = re.compile(
    r"interview|schedule a call|job alert|jobs matching|new jobs matching|"
    r"account created|verify your account|complete your application|"
    r"incomplete application|unfinished application|newsletter|webinar", re.I)
_GMAIL_CONFIRM_SIGNAL_RE = re.compile(
    r"application (was |has been )?(submitted|received)|thank you for applying|"
    r"thanks for applying|thank you for your application|successfully applied|"
    r"we received your application|application confirmation|"
    r"your application is (complete|submitted)", re.I)


def _gmail_message_parts(record: dict) -> tuple[str, str, str, str]:
    """(mailbox, uid_validity, uid, message_id) from an evidence record.

    Accepts both the evidence schema's ``mailbox``/``uid``/``message_id`` keys
    and the Gmail MCP summary field names (``sourceMailbox``/``uidValidity``).
    """
    mailbox = str(record.get("mailbox") or record.get("sourceMailbox")
                  or record.get("source_mailbox") or "").strip()
    uid_validity = str(record.get("uidValidity") or record.get("uid_validity") or "").strip()
    uid = str(record.get("uid") or "").strip()
    message_id = str(record.get("message_id") or record.get("messageId") or "").strip()
    if message_id.startswith("<") and message_id.endswith(">"):
        message_id = message_id[1:-1].strip()
    return mailbox, uid_validity, uid, message_id


def _gmail_stable_message_id(record: dict) -> str:
    """Preferred stable identity: mailbox:uidValidity:uid, else mailbox:uid,
    else mid:<Message-ID>. The mailbox:uid legacy form is preserved when
    UIDVALIDITY is unavailable so pre-existing sidecars remain comparable."""
    mailbox, uid_validity, uid, message_id = _gmail_message_parts(record)
    if mailbox and uid_validity and uid:
        return f"{mailbox}:{uid_validity}:{uid}"
    if mailbox and uid:
        return f"{mailbox}:{uid}"
    if message_id:
        return f"mid:{message_id}"
    return ""


def _gmail_stable_id_variants(record: dict) -> set[str]:
    """All comparable identity forms of a message (for duplicate detection
    across formats/mailboxes, e.g. INBOX copy vs Sent Mail copy by Message-ID)."""
    mailbox, uid_validity, uid, message_id = _gmail_message_parts(record)
    variants: set[str] = set()
    if mailbox and uid_validity and uid:
        variants.add(f"{mailbox}:{uid_validity}:{uid}")
    if mailbox and uid:
        variants.add(f"{mailbox}:{uid}")
    if message_id:
        variants.add(f"mid:{message_id}")
    return variants


def _gmail_parse_date(value):
    """Parse an evidence/entry timestamp to a UTC ISO date, or None.

    Timezone-aware values are converted to UTC first, so a message sent just
    after midnight in a positive-offset zone correctly dates to the prior
    UTC day when compared against discovery timestamps.
    """
    text = str(value or "").strip()
    if not text:
        return None
    parsed = None
    try:
        from datetime import datetime

        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except Exception:
        try:
            from email.utils import parsedate_to_datetime

            parsed = parsedate_to_datetime(text)
        except Exception:
            return None
    if parsed is None:
        return None
    try:
        if parsed.tzinfo is not None:
            from datetime import timezone

            parsed = parsed.astimezone(timezone.utc)
        return parsed.date().isoformat()
    except Exception:
        return None


def _gmail_reference_date(entry: dict, row: dict):
    """Earliest reliable job timestamp (discovery/posted/tracker date), or None."""
    job = entry.get("job") or {}
    candidates = []
    for raw in (entry.get("created_at"), job.get("posted"), row.get("date")):
        parsed = _gmail_parse_date(raw)
        if parsed:
            candidates.append(parsed)
    return min(candidates) if candidates else None


def _gmail_date_check(conf_date: str, entry: dict, row: dict) -> tuple[bool, str]:
    """Freshness gate: evidence must not materially predate the job or be future-dated.

    A 2-day tolerance absorbs timezone/date-line and processing-delay effects.
    Without any reliable reference timestamp the evidence is ambiguous rather
    than assumed fresh.
    """
    from datetime import date as _date
    from datetime import timedelta

    reference = _gmail_reference_date(entry, row)
    if reference is None:
        return False, "missing_reference_timestamp"
    try:
        evidence_d = _date.fromisoformat(conf_date)
        reference_d = _date.fromisoformat(reference)
    except Exception:
        return False, "missing_reference_timestamp"
    if evidence_d < reference_d - timedelta(days=2):
        return False, "stale_evidence_predates_job"
    if evidence_d > _date.today() + timedelta(days=2):
        return False, "future_dated_evidence"
    return True, ""


def _gmail_sender_matches(sender: str, employer: str, company: str, posting_url: str) -> bool:
    domain = str(sender or "").rsplit("@", 1)[-1].strip().strip(">").lower()
    if not domain:
        return False
    if domain in _GMAIL_ATS_DOMAINS:
        return True
    try:
        from urllib.parse import urlsplit

        host = (urlsplit(str(posting_url or "")).hostname or "").lower()
    except Exception:
        host = ""
    if host and (domain == host or host.endswith("." + domain) or domain.endswith("." + host)):
        return True
    compact_domain = re.sub(r"[^a-z0-9]", "", domain)
    for source in (employer, company):
        for token in re.findall(r"[a-z0-9]{4,}", str(source or "").lower()):
            if token in compact_domain:
                return True
    return False


def _gmail_policy_verdict(record: dict, entry: dict) -> tuple[str, str]:
    """Conservative confirmation policy beyond the evidence verdict itself.

    Returns ("ok", "") or ("ambiguous", reason). A `confirmed` verdict alone
    is never sufficient: sender must plausibly match the employer/ATS, the
    message must carry a genuine submission signal, and no disqualifying
    category (interview/alert/account/incomplete reminder) may be present.
    """
    job = entry.get("job") or {}
    subject = str(record.get("subject") or "")
    excerpt = str(record.get("excerpt") or "")
    blob = f"{subject}\n{excerpt}"
    if _GMAIL_DISQUALIFIER_RE.search(blob):
        return "ambiguous", "disqualifying message category (interview/alert/account/incomplete)"
    if not _GMAIL_CONFIRM_SIGNAL_RE.search(blob):
        return "ambiguous", "no application-submission signal in subject/excerpt"
    # Identity-in-message: an ATS sender domain is only supporting evidence.
    # The message itself must identify this employer, role, or requisition.
    blob_norm = re.sub(r"[^a-z0-9]", "", blob.lower())
    job_id_norm = re.sub(r"[^a-z0-9]", "", str(job.get("job_id") or "").lower())
    company_tokens = re.findall(r"[a-z0-9]{4,}", str(job.get("company") or "").lower())
    title_tokens = re.findall(r"[a-z0-9]{4,}", str(job.get("title") or "").lower())
    mentioned = bool(
        (job_id_norm and job_id_norm in blob_norm)
        or any(t in blob_norm for t in company_tokens)
        or any(t in blob_norm for t in title_tokens))
    if not mentioned:
        return "ambiguous", "message does not identify the employer, role, or requisition"
    req_tokens = {re.sub(r"[^a-z0-9]", "", t.lower())
                  for t in re.findall(r"\b[a-z]{2,}[-_]?\d{3,}\b", blob.lower())}
    other_reqs = {t for t in req_tokens if job_id_norm and t != job_id_norm}
    if other_reqs and job_id_norm not in req_tokens:
        return "ambiguous", "message references a different requisition"
    if not str(record.get("rationale") or "").strip():
        return "ambiguous", "missing classification rationale"
    if not _gmail_sender_matches(str(record.get("sender") or ""),
                                  str(record.get("employer") or ""),
                                  str(job.get("company") or ""),
                                  str(job.get("url") or "")):
        return "ambiguous", "sender domain does not match employer/ATS/posting host"
    return "ok", ""


@_serialized_workflow_mutation
def reconcile_gmail_evidence(root=None, evidence_path=None) -> dict:
    """Apply operator-supplied Gmail confirmation evidence to tracker/workflow.

    Evidence files are untrusted input: schema/size/date/identity validation
    and a conservative sender+signal policy gate every update. Only strong
    confirmations for eligible tracker rows transition to Applied; ambiguous
    or conflicting records are reported without changes. Idempotent by
    stable message identity recorded in each job folder's gmail-evidence.json
    sidecar. No mailbox is accessed by this function.
    """
    report: dict = {"ok": True, "confirmed": [], "ambiguous": [], "rejected": [],
                    "duplicate": [], "unmatched": []}
    path = Path(evidence_path or "")
    try:
        size = path.stat().st_size
    except OSError:
        report.update(ok=False, error="evidence file not found")
        return report
    if size > _GMAIL_EVIDENCE_MAX_BYTES:
        report.update(ok=False, error="evidence file exceeds size limit")
        return report
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:
        report.update(ok=False, error="evidence file is not valid JSON")
        return report
    if not isinstance(payload, dict) or payload.get("schema_version") != _GMAIL_EVIDENCE_SCHEMA_VERSION:
        report.update(ok=False, error="unsupported evidence schema version")
        return report
    records = payload.get("records")
    if not isinstance(records, list) or len(records) > _GMAIL_EVIDENCE_MAX_RECORDS:
        report.update(ok=False, error="evidence records must be a list (max 500)")
        return report

    caps = {"sender": 320, "subject": 300, "excerpt": 500, "rationale": 500,
            "employer": 200, "job_title": 200, "message_id": 500, "mailbox": 100}
    capped: dict[str, list] = {k: [] for k in report if k != "ok"}
    seen_in_file: set[str] = set()

    def _bucket(name: str, record: dict, reason: str, key=None) -> None:
        capped[name].append({
            "key": key, "job_id": record.get("job_id"),
            "message_id": _gmail_stable_message_id(record) or record.get("message_id"),
            "reason": reason,
        })

    state = load_workflow_state(root)
    opportunities = state.get("opportunities", {})

    for record in records:
        if not isinstance(record, dict):
            capped["rejected"].append({"key": None, "job_id": None,
                                        "message_id": None, "reason": "malformed_record"})
            continue
        # --- validation (untrusted input) ---
        sizes_ok = all(
            len(str(record.get(field) or "")) <= cap for field, cap in caps.items())
        verdict = str(record.get("verdict") or "").strip().lower()
        conf_date = _gmail_parse_date(record.get("date"))
        opp_key = str(record.get("opportunity_key") or "").strip()
        job_id = str(record.get("job_id") or "").strip()
        stable_id = _gmail_stable_message_id(record)
        if not sizes_ok:
            _bucket("rejected", record, "oversized_field", opp_key or None)
            continue
        if verdict not in ("confirmed", "ambiguous", "rejected"):
            _bucket("rejected", record, "invalid_verdict", opp_key or None)
            continue
        if conf_date is None:
            _bucket("rejected", record, "malformed_date", opp_key or None)
            continue
        if not str(record.get("sender") or "").strip() \
                or not str(record.get("subject") or "").strip():
            _bucket("rejected", record, "missing_sender_or_subject", opp_key or None)
            continue
        if not opp_key and not job_id:
            _bucket("rejected", record, "missing_identity", None)
            continue
        if stable_id and stable_id in seen_in_file:
            _bucket("duplicate", record, "duplicate_in_file", opp_key or None)
            continue
        if stable_id:
            seen_in_file.add(stable_id)

        # --- identity matching ---
        entry = None
        entry_key = None
        if opp_key:
            entry = opportunities.get(opp_key)
            entry_key = opp_key if entry is not None else None
            job = (entry or {}).get("job") or {}
            entry_job_id = job_normalization.normalized_job_id(job.get("job_id") or "")
            if entry is not None and job_id and entry_job_id \
                    and job_normalization.normalized_job_id(job_id) != entry_job_id:
                _bucket("rejected", record, "conflicting_job_ids", opp_key)
                continue
        else:
            want_id = job_normalization.normalized_job_id(job_id)
            candidates = [
                (k, e) for k, e in opportunities.items()
                if job_normalization.normalized_job_id((e.get("job") or {}).get("job_id") or "") == want_id
            ]
            employer = str(record.get("employer") or "").strip()
            if employer:
                narrowed = [
                    (k, e) for k, e in candidates
                    if job_normalization.clean_text(employer).casefold()
                    in job_normalization.clean_text((e.get("job") or {}).get("company") or "").casefold()
                    or job_normalization.clean_text((e.get("job") or {}).get("company") or "").casefold()
                    in job_normalization.clean_text(employer).casefold()
                ]
                if candidates and not narrowed:
                    _bucket("rejected", record, "wrong_employer", None)
                    continue
                candidates = narrowed
            if not candidates:
                _bucket("unmatched", record, "no_matching_job", None)
                continue
            if len(candidates) > 1:
                _bucket("rejected", record, "ambiguous_match", None)
                continue
            entry_key, entry = candidates[0]
        if entry is None:
            _bucket("unmatched", record, "unknown_opportunity_key", opp_key or None)
            continue
        job = entry.get("job") or {}
        # Cross-checks against the matched entry when evidence provides them.
        employer = str(record.get("employer") or "").strip()
        if employer and job_normalization.clean_text(employer).casefold() \
                not in job_normalization.clean_text(job.get("company") or "").casefold() \
                and job_normalization.clean_text(job.get("company") or "").casefold() \
                not in job_normalization.clean_text(employer).casefold():
            _bucket("rejected", record, "wrong_employer", entry_key)
            continue
        ev_title = job_normalization.normalized_title(record.get("job_title") or "")
        job_title = job_normalization.normalized_title(job.get("title") or "")
        if ev_title and job_title and ev_title != job_title \
                and ev_title not in job_title and job_title not in ev_title:
            _bucket("rejected", record, "wrong_job", entry_key)
            continue

        # --- verdict + conservative policy ---
        if verdict == "rejected":
            _bucket("rejected", record, "verdict_rejected", entry_key)
            continue
        if verdict == "ambiguous":
            _bucket("ambiguous", record, "verdict_ambiguous", entry_key)
            continue
        policy, policy_reason = _gmail_policy_verdict(record, entry)
        if policy != "ok":
            _bucket("ambiguous", record, policy_reason, entry_key)
            continue

        # --- tracker row, date freshness, eligibility, then ordered persistence ---
        # Order matters: tracker update first (authoritative), sidecar second
        # (atomic write via storage.write_json temp+replace). If the process
        # dies between them, a retry backfills the sidecar from the
        # already-Applied tracker row instead of duplicating anything.
        folder = _resolve_folder(entry, root)
        sidecar_path = folder / "gmail-evidence.json"
        prior = storage.read_json(sidecar_path, default=[]) if sidecar_path.is_file() else []
        if not isinstance(prior, list):
            prior = []
        prior_ids: set[str] = set()
        for p in prior:
            if not isinstance(p, dict):
                continue
            if p.get("stable_message_id"):
                prior_ids.add(str(p["stable_message_id"]))
            prior_ids |= _gmail_stable_id_variants(p)
        stable_variants = _gmail_stable_id_variants(record)
        already_recorded = bool(stable_variants & prior_ids)
        mailbox_val, uid_validity_val, uid_val, _mid_val = _gmail_message_parts(record)

        def _sidecar_record(tracker_row_value):
            return {
                "stable_message_id": stable_id,
                "message_id": record.get("message_id") or record.get("messageId"),
                "mailbox": mailbox_val or record.get("mailbox"),
                "uid_validity": uid_validity_val or None,
                "uid": uid_val or record.get("uid"),
                "sender": record.get("sender"),
                "subject": record.get("subject"),
                "date": conf_date,
                "verdict": verdict,
                "rationale": record.get("rationale"),
                "excerpt": str(record.get("excerpt") or "")[:300],
                "applied_at": date.today().isoformat(),
                "tracker_row": tracker_row_value,
            }

        def _append_sidecar(tracker_row_value) -> bool:
            if not folder.is_dir() or already_recorded:
                return already_recorded or not folder.is_dir()
            prior.append(_sidecar_record(tracker_row_value))
            storage.write_json(sidecar_path, prior)  # atomic temp+replace
            return True

        row = tracker_service.has_applied(
            job.get("company", ""), job_id=job.get("job_id"), url=job.get("url"),
            title=job.get("title"), root=root)
        if not row.get("recorded"):
            _bucket("unmatched", record, "no_tracker_row", entry_key)
            continue
        date_ok, date_reason = _gmail_date_check(conf_date, entry, row)
        if not date_ok:
            _bucket("ambiguous", record, date_reason, entry_key)
            continue
        if row.get("applied"):
            # Already Applied (possibly by an earlier partially-failed run):
            # backfill a missing sidecar, then report as duplicate.
            backfilled = False
            if stable_variants and not already_recorded and folder.is_dir():
                try:
                    backfilled = _append_sidecar(row.get("row"))
                except Exception:
                    backfilled = False
            capped["duplicate"].append({
                "key": entry_key, "job_id": job.get("job_id"),
                "message_id": stable_id or record.get("message_id"),
                "reason": "already_applied", "sidecar_backfilled": backfilled,
            })
            continue
        current_status = str(row.get("status") or "").strip()
        canonical = current_status
        if canonical == "Manual Application Submission Needed":
            canonical = "Manual Submission Required — CAPTCHA"
        if canonical not in _GMAIL_ELIGIBLE_STATUSES:
            _bucket("rejected", record, f"not_eligible_status:{current_status}", entry_key)
            continue
        if already_recorded:
            _bucket("duplicate", record, "already_recorded", entry_key)
            continue

        note = (
            f"Confirmed via Gmail evidence {conf_date}: "
            f"from {record.get('sender')} subject \"{record.get('subject')}\" "
            f"msg {stable_id or 'n/a'}. {str(record.get('rationale') or '').strip()}"
        )
        updated = tracker_service.update_application(
            job.get("company", ""), job_id=job.get("job_id"), url=job.get("url"),
            title=job.get("title"), status="Applied", note=note, root=root)
        if not updated.get("ok"):
            # No sidecar is written: tracker remains authoritative, and a
            # retry can safely re-apply the same evidence.
            _bucket("rejected", record, f"tracker_update_failed:{updated.get('error')}", entry_key)
            continue
        sidecar_error = None
        sidecar_ok = True
        try:
            sidecar_ok = _append_sidecar(updated.get("row"))
        except Exception as error:
            sidecar_ok = False
            sidecar_error = f"{type(error).__name__}: {error}"
        capped["confirmed"].append({
            "key": entry_key, "job_id": job.get("job_id"),
            "message_id": stable_id or record.get("message_id"),
            "reason": "applied_with_gmail_evidence",
            "confirmation_date": conf_date, "tracker_row": updated.get("row"),
            **({"sidecar_error": sidecar_error} if sidecar_error else {}),
            **({} if sidecar_ok else {"sidecar_missing": True}),
        })

    report.update(capped)
    report["counts"] = {name: len(capped[name]) for name in capped}
    return report


def workflow_status(root=None) -> dict:
    state = load_workflow_state(root)
    items = []
    for key in state["order"]:
        entry = state["opportunities"].get(key)
        if not isinstance(entry, dict):
            continue
        job = entry.get("job") if isinstance(entry.get("job"), dict) else {}
        match = entry.get("match") if isinstance(entry.get("match"), dict) else {}
        resume = entry.get("resume") if isinstance(entry.get("resume"), dict) else {}
        submission = entry.get("submission") if isinstance(entry.get("submission"), dict) else {}
        items.append({
            "workflow_key": key,
            "title": job.get("title", ""),
            "company": job.get("company", ""),
            "url": job.get("url", ""),
            "tier": match.get("tier"),
            "state": entry.get("state"),
            "selected": bool(entry.get("selected")),
            "resume_prepared": bool(resume.get("prepared")),
            "resume_reviewed": bool(resume.get("reviewed")),
            "questions_reviewed": bool(entry.get("questions_reviewed")),
            "human_approved": bool(submission.get("approved")),
            "submitted": bool(submission.get("submitted")),
        })
    return {"ok": True, "profile_root": str(profile_paths.profile_root(root)),
            "active_job": state.get("active_job"), "opportunities": items}
