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
        if "include_adjacent" in filters and not isinstance(filters.get("include_adjacent"), bool):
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
    ignore_path = None
    if ignore_folder:
        try:
            ignore_path = Path(ignore_folder).resolve()
        except OSError:
            ignore_path = Path(ignore_folder)
    for directory in (profile_paths.current_dir(root), profile_paths.archive_dir(root)):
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
                    "url": meta.get("url") or meta.get("job_url") or "",
                    "location": meta.get("location", ""),
                    "posted": meta.get("posted", ""),
                }
                if job_normalization.jobs_identity_match(job, meta_job):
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


def _title_filter(title: str, include_adjacent: bool):
    from fresh_scan import classify_title
    info = classify_title(title)
    if info["scope"] == "excluded":
        return f"title excluded ({info['reason']})"
    if info["scope"] == "adjacent" and not include_adjacent:
        return "adjacent-title (enable --include-adjacent for full-JD review)"
    return None


def _approval_matches(job: dict, approved_companies: list[str]) -> bool:
    if not approved_companies:
        return False
    wanted = _company_key(job.get("company", ""))
    if not wanted:
        return False
    return any(_company_key(name) == wanted or wanted in _company_key(name) or
               _company_key(name) in wanted for name in approved_companies)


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
    source = incoming.get("source") or meta.get("source") or ("scanner" if text else "none")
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
def discover_jobs(root=None, postings=None, *, include_adjacent=False, max_days=7,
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
    if isinstance(scan_report, dict):
        scan_report = privacy.redact_sensitive(scan_report, root=root)
    read = profile_service.read_profile(root)
    if profile is None:
        profile = read["profile"] if read["valid"] else None
    profile_valid = bool(profile)
    if preferences is None:
        preferences = preferences_service.load_preferences(root) if profile_valid else {}
    preferences = preferences if isinstance(preferences, dict) else {}
    approved = list(companies) if companies is not None else \
        preferences_service.approved_companies(root)
    if candidate_evidence is None:
        candidate_evidence = evidence_service.load_candidate_evidence(root)
    warnings = []
    if not profile_valid:
        warnings.append("profile.json is missing or invalid; complete onboarding before relying "
                        "on match results")
    if not approved:
        warnings.append("no approved companies configured; all postings are filtered out")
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
        job["source"] = job.get("source") or "scanner"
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

        if not _approval_matches(job, approved):
            filtered.append({"job": job, "reason": "company not in approved list"})
            continue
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
        title_reason = _title_filter(title, include_adjacent)
        if title_reason:
            filtered.append({"job": job, "reason": title_reason})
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
                jd_meta={"source": "scanner"} if jd_text and not reuse_existing_jd else None,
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
            jd_meta = {"source": "scanner"}
        entry = _upsert_entry(state, job, jd_text, match_result, root=root, today=today,
                              jd_meta=jd_meta)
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
        "filters": {"include_adjacent": include_adjacent, "max_days": max_days,
                    "require_fresh": require_fresh},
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
    today = today or date.today()
    existing = entry.get("folder")
    if existing:
        path = Path(existing)
        if path.is_absolute() or path.exists():
            return path
        return profile_paths.current_dir(root) / path
    job = entry.get("job") if isinstance(entry.get("job"), dict) else {}
    if job.get("folder"):
        path = Path(job["folder"])
        if path.is_absolute() or path.exists():
            return path
        return profile_paths.current_dir(root) / path
    return profile_paths.current_dir(root) / _folder_name(job, today, root=root)


def _write_job_artifacts(entry: dict, folder: Path, root=None) -> dict:
    folder.mkdir(parents=True, exist_ok=True)
    written = {}
    if entry.get("jd_text"):
        path = folder / "job-description.md"
        path.write_text(entry["jd_text"], encoding="utf-8", newline="\n")
        written["job_description"] = str(path)
    analysis_path = folder / "match-analysis.json"
    storage.write_json(analysis_path, entry.get("match", {}))
    written["match_analysis"] = str(analysis_path)
    return written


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
    return {
        "schema_version": 1,
        "workflow_key": entry.get("key"),
        "job": copy.deepcopy(entry.get("job", {})),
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
    versions_dir = folder / "versions"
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
    brief_path = folder / "tailoring-brief.json"
    storage.write_json(brief_path, _tailoring_brief(entry, evidence))
    artifacts["tailoring_brief"] = str(brief_path)
    entry["resume"]["brief"] = str(brief_path)
    config_path = folder / "tailoring.json"
    config = storage.read_json(config_path, default=None)
    if not isinstance(config, dict):
        state["opportunities"][key] = entry
        save_workflow_state(state, root)
        return {
            "ok": False,
            "status": "Needs tailoring config",
            "workflow_key": key,
            "workflow_state": entry.get("state"),
            "folder": str(folder),
            "artifacts": artifacts,
            "error": "no tailoring.json found in the job folder; create it from the verified "
                     "tailoring brief/master resume, then retry",
            "recovery": "Write tailoring.json from confirmed master-resume content only, then "
                        "rerun prepare-resume. No PDFs were generated and workflow state is kept.",
        }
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
    entry["resume"].update({
        "prepared": True,
        "reviewed": False,
        "generated_files": list(generated),
        "last_error": "",
        "prepared_at": _now(),
        "brief": str(brief_path),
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
    brief_path = folder / "tailoring-brief.json"
    storage.write_json(brief_path, brief)
    artifacts["tailoring_brief"] = str(brief_path)
    resume = entry.setdefault("resume", {})
    resume["brief"] = str(brief_path)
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
            "has_brief": bool((folder / "tailoring-brief.json").is_file()),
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
    confirming_for_job = update.get("confirmed_for_job") is True
    approved_reuse = (
        update.get("status") == "approved"
        and update.get("requires_user_confirmation") is False
        and update.get("auto_reusable") is True
        and update.get("sensitive") is not True
    )
    if not confirming_for_job and not approved_reuse:
        update["requires_user_confirmation"] = True
        update["auto_reusable"] = False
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
    entry["questions_reviewed"] = False
    return record


def _question_answer_text(record) -> str | None:
    """Return the first non-empty stored answer without rewriting legacy records."""
    if not isinstance(record, dict):
        return None
    for field in ("proposed_answer", "answer"):
        value = record.get(field)
        if isinstance(value, str) and value.strip():
            return value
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
        and candidate.get("exact_match") is True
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
    if sensitive:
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
        update = {
            "status": status,
            "proposed_answer": match.get("answer"),
            "source": _unified_candidate_source(match),
            "requires_user_confirmation": False,
            "auto_reusable": True,
            "sensitive": False,
            APPLICATION_ANSWER_MARKER: False,
            "reason": "exact matching explicitly approved answer",
        }
        message = "exact approved answer found; show this answer and source to the user"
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
            if candidate.get("exact_match") is not True:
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
    try:
        duplicate = _duplicate_info(entry.get("job", {}), root,
                                    ignore_folder=entry.get("folder"))
        if duplicate.get("duplicate"):
            blockers.append(f"already recorded as applied ({duplicate.get('source')})")
    except Exception:
        pass
    return blockers


@_serialized_workflow_mutation
def submission_review(root=None, key=None) -> dict:
    state = load_workflow_state(root)
    entry = state["opportunities"].get(key)
    if not entry:
        return {"ok": False, "error": f"unknown opportunity: {key}"}
    blockers = _submission_blockers(entry, root)
    ready = not blockers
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
        "requires_human_approval": True,
        "human_approved": bool(submission.get("approved")),
        "approved_at": submission.get("approved_at", ""),
        "automatic_submission": False,
        "presubmit_required": True,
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
                       else ["user submits in the visible browser only after existing presubmit "
                             "guards pass, then record-submission --confirm"]),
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
        "next_steps": ["user completes submission manually in the visible browser after "
                       "existing presubmit/guard checks pass; then record-submission --confirm"],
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
