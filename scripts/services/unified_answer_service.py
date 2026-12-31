"""Unified logical Answer Bank facade.

The facade presents one logical, approval-aware view over the existing storage:
- global Answer Bank entries in ``career/answers/answers-bank.json``,
- profile/preference-backed facts read from authoritative profile storage,
- application-scoped answers stored in workflow opportunity records.

It does not migrate or merge storage. Every returned candidate exposes source identity,
scope, approval state, approval fingerprint/version and whether automatic reuse is authorized.
"""
from __future__ import annotations

import copy
from datetime import datetime, timezone
import sys
from pathlib import Path

_RUNTIME = Path(__file__).resolve().parents[1] / "runtime"
if str(_RUNTIME) not in sys.path:
    sys.path.insert(0, str(_RUNTIME))

import profile_paths  # noqa: E402
from . import answer_approval_service as approval  # noqa: E402
from . import answer_bank_service as banks  # noqa: E402
from . import answer_match_service  # noqa: E402
from . import question_catalog_service as catalog_service  # noqa: E402
from . import storage  # noqa: E402

PROFILE_APPROVALS_SCHEMA_VERSION = 1

SOURCE_GLOBAL = "global_answer_bank"
SOURCE_PROFILE = "profile_backed"
SOURCE_APPLICATION = "application_answer"

AUTO_RELEVANCE_THRESHOLD = 0.75


def _now_pair() -> tuple[str, str]:
    now = datetime.now(timezone.utc)
    return storage.today(), now.isoformat(timespec="seconds")


def _empty_profile_approvals() -> dict:
    return {
        "schema_version": PROFILE_APPROVALS_SCHEMA_VERSION,
        "updated_at": "",
        "approvals": {},
    }


def _read_profile_approvals(root=None) -> tuple[dict | None, str | None]:
    path = profile_paths.profile_fact_approvals_path(root)
    if not path.is_file():
        return _empty_profile_approvals(), None
    data = storage.read_json(path, default=None)
    if (
        not isinstance(data, dict)
        or data.get("schema_version", PROFILE_APPROVALS_SCHEMA_VERSION) != PROFILE_APPROVALS_SCHEMA_VERSION
        or not isinstance(data.get("approvals"), dict)
    ):
        return None, "profile fact approvals file is unreadable; left untouched"
    return {
        "schema_version": PROFILE_APPROVALS_SCHEMA_VERSION,
        "updated_at": str(data.get("updated_at") or ""),
        "approvals": copy.deepcopy(data["approvals"]),
    }, None


def _write_profile_approvals(path: Path, payload: dict) -> None:
    storage.write_json(
        path,
        {
            "schema_version": PROFILE_APPROVALS_SCHEMA_VERSION,
            "updated_at": storage.today(),
            "approvals": payload.get("approvals") if isinstance(payload.get("approvals"), dict) else {},
        },
    )


def _profile_dependency(catalog_question: dict, root=None, catalog=None):
    if not catalog_question.get("conditional_on"):
        return None
    from . import questionnaire_service
    try:
        return questionnaire_service.approval_condition_dependency(
            catalog_question["id"], root=root, catalog=catalog
        )
    except Exception:
        return None


def _profile_meta(catalog_question: dict, state: dict, catalog_version: str,
                  dependency: dict | None) -> dict:
    origin = state.get("origin") or ""
    if not origin:
        profile_source = str(catalog_question.get("profile_source") or "")
        origin = "preferences" if profile_source.startswith("preferences.") else "profile"
    meta = {
        "question_id": catalog_question["id"],
        "original_question": catalog_question["question"],
        "category": catalog_question["category_id"],
        "answer_type": catalog_question["answer_type"],
        "sensitivity": catalog_question["sensitivity"],
        "reuse_policy": catalog_question["reuse_policy"],
        "explicit_confirmation_required": catalog_question["explicit_confirmation_required"],
        "source": origin,
        "scope": banks.SCOPE_GLOBAL,
        "catalog_version": catalog_version,
    }
    if isinstance(dependency, dict):
        meta["approval_dependency"] = copy.deepcopy(dependency)
    return meta


def _profile_bind_kwargs(catalog_question: dict, state: dict, root=None, *,
                         catalog=None, catalog_version=None,
                         dependency="__compute__") -> dict:
    if catalog is None:
        catalog = catalog_service.load_catalog()
    if catalog_version is None:
        catalog_version = str(catalog.get("catalog_version") or "")
    if dependency == "__compute__":
        dependency = _profile_dependency(catalog_question, root=root, catalog=catalog)
    meta = _profile_meta(catalog_question, state, catalog_version, dependency)
    profile_source = str(catalog_question.get("profile_source") or "")
    origin = meta["source"]
    source_identity = {
        "source_type": SOURCE_PROFILE,
        "source_id": profile_source,
        "source_origin": origin,
        "question_id": catalog_question["id"],
    }
    display = state.get("display_value")
    if display is None:
        display = state.get("answer")
    kwargs = {
        "answer": str(display if display is not None else ""),
        "answer_type": str(catalog_question.get("answer_type") or ""),
        "question_text": catalog_question["question"],
        "metadata": meta,
        "catalog_question": catalog_service.get_question(catalog_question["id"], catalog),
        "catalog_version": catalog_version,
        "conditional_dependency": dependency,
        "source_identity": source_identity,
        "scope": banks.SCOPE_GLOBAL,
        "application_key": None,
        "policy_restriction_reason": banks._authoritative_restriction_reason(
            catalog_question["question"], meta
        ),
    }
    if "structured_value" in state:
        kwargs["structured_value"] = copy.deepcopy(state.get("structured_value"))
    elif "value" in state:
        kwargs["structured_value"] = copy.deepcopy(state.get("value"))
    return kwargs


def _profile_record_from_merged(merged: dict, root=None, catalog=None,
                                approvals: dict | None = None,
                                approvals_error: str | None = None) -> dict:
    """Build one unified record from a merged catalog-question state."""
    catalog = catalog_service.load_catalog() if catalog is None else catalog
    catalog_version = str(catalog.get("catalog_version") or "")
    catalog_question = catalog_service.get_question(merged["id"], catalog)
    if catalog_question is None:
        catalog_question = copy.deepcopy(merged)
    present = bool(
        merged.get("from_source_of_truth")
        and merged.get("answered")
        and merged.get("source_mapping_supported", True)
        and catalog_question.get("profile_source")
    )
    mapping_supported = merged.get("source_mapping_supported", True) is not False
    mapping_error = str(
        merged.get("source_mapping_error")
        or (merged.get("reason") if not mapping_supported else "")
        or ""
    )
    dependency = _profile_dependency(catalog_question, root=root, catalog=catalog)
    available = merged.get("available", True) is not False
    qid = catalog_question["id"]
    raw_record = None
    if isinstance(approvals, dict):
        raw_record = approvals.get(qid)
    if approvals_error:
        approval_valid = False
        approval_status = "invalidated" if raw_record else "not_approved"
        approval_code = "approval_store_unreadable"
        approval_reason = str(approvals_error)
        validation = {"approval_fingerprint": "", "approval_version": None, "approval_id": ""}
    elif not present:
        approval_valid = False
        approval_status = "invalidated" if raw_record else "not_approved"
        approval_code = "source_not_present"
        approval_reason = mapping_error or "no value present in profile source"
        validation = {"approval_fingerprint": "", "approval_version": None, "approval_id": ""}
    elif not mapping_supported:
        approval_valid = False
        approval_status = "invalidated" if raw_record else "not_approved"
        approval_code = "source_mapping_unsupported"
        approval_reason = mapping_error or "profile source cannot populate this question without inference"
        validation = {"approval_fingerprint": "", "approval_version": None, "approval_id": ""}
    else:
        kwargs = _profile_bind_kwargs(
            catalog_question, merged, root=root, catalog=catalog,
            catalog_version=catalog_version, dependency=dependency,
        )
        if isinstance(raw_record, dict):
            validation = approval.validate_approval(raw_record, **kwargs)
        else:
            validation = {
                "valid": False,
                "code": "not_approved",
                "reason": "explicit user approval required for profile-backed fact",
                "approval_fingerprint": "",
                "approval_version": None,
                "approval_id": "",
            }
        if not available:
            approval_valid = False
            approval_status = "invalidated" if raw_record else "not_approved"
            approval_code = "conditional_unavailable"
            approval_reason = "conditional prerequisite is not currently satisfied"
        elif validation.get("valid") is True:
            approval_valid = True
            approval_status = "approved"
            approval_code = "approved"
            approval_reason = ""
        else:
            approval_valid = False
            approval_status = "invalidated" if isinstance(raw_record, dict) else "not_approved"
            approval_code = str(validation.get("code") or "approval_invalid")
            approval_reason = str(validation.get("reason") or "explicit user approval required")

    restricted_policy = bool(
        catalog_service.question_requires_restriction(catalog_question)
        or banks._authoritative_restriction_reason(catalog_question["question"], {})
    )
    if approval_valid:
        status = banks.STATUS_APPROVED
    elif present:
        status = banks.STATUS_RESTRICTED if restricted_policy else banks.STATUS_NEEDS_REVIEW
    else:
        status = "unanswered"
    display = merged.get("display_value")
    if display is None:
        display = merged.get("answer") if present else ""
    value = merged.get("value")
    structured_value = merged.get("structured_value")
    if not present:
        value = None
        structured_value = None
    source_origin = merged.get("origin") or (
        "preferences" if str(catalog_question.get("profile_source") or "").startswith("preferences.")
        else "profile"
    )
    profile_source = str(catalog_question.get("profile_source") or "")
    return {
        "answer_id": f"profile:{qid}",
        "identity": f"profile:{qid}",
        "source_type": SOURCE_PROFILE,
        "source": source_origin,
        "source_origin": source_origin,
        "source_id": profile_source,
        "source_provenance": {
            "storage": "profile.json" if source_origin == "profile" else "profile.json#preferences",
            "profile_source": profile_source,
            "origin": source_origin,
        },
        "scope": banks.SCOPE_GLOBAL,
        "scope_id": "global",
        "application_key": "",
        "question": catalog_question["question"],
        "question_id": qid,
        "answer": str(display or ""),
        "value": copy.deepcopy(value),
        "structured_value": copy.deepcopy(structured_value),
        "display_value": str(display or ""),
        "answer_type": catalog_question["answer_type"],
        "category": catalog_question["category_id"],
        "sensitivity": catalog_question["sensitivity"],
        "reuse_policy": catalog_question["reuse_policy"],
        "explicit_confirmation_required": catalog_question["explicit_confirmation_required"],
        "status": status,
        "approval_status": approval_status,
        "approval_valid": approval_valid,
        "approval_code": approval_code,
        "approval_invalid_reason": approval_reason,
        "approved": approval_valid,
        "reusable": approval_valid,
        "reuse_authorized": approval_valid,
        "auto_reusable": approval_valid,
        "reuse_denied_reason": "" if approval_valid else approval_reason,
        "approval_fingerprint": (
            str(validation.get("approval_fingerprint") or "") if approval_valid else ""
        ),
        "approval_version": (
            validation.get("approval_version") if approval_valid
            else (raw_record.get("approval_version") if isinstance(raw_record, dict) else None)
        ),
        "approval_id": str(validation.get("approval_id") or "") if approval_valid else "",
        "approval": copy.deepcopy(raw_record) if isinstance(raw_record, dict) else None,
        "present": present,
        "answered": present,
        "profile_backed": True,
        "legacy": False,
        "legacy_unlinked": False,
        "catalog_linked": True,
        "reason": approval_reason if approval_reason else (
            "explicit user approval required" if not approval_valid else ""
        ),
    }


def list_profile_facts(root=None, *, include_missing: bool = False) -> dict:
    """List profile/preference-backed facts with explicit approval state."""
    catalog = catalog_service.load_catalog()
    approvals_payload, approvals_error = _read_profile_approvals(root)
    approvals = approvals_payload.get("approvals") if isinstance(approvals_payload, dict) else {}
    from . import questionnaire_service
    grouped = questionnaire_service.grouped_questions(
        root=root, onboarding_only=False, apply_conditions=False,
        include_empty=True, catalog=catalog,
    )
    entries = []
    for category in grouped:
        for question in category.get("questions", []):
            if not question.get("profile_source"):
                continue
            record = _profile_record_from_merged(
                question, root=root, catalog=catalog, approvals=approvals,
                approvals_error=approvals_error,
            )
            if not include_missing and not record["present"]:
                continue
            entries.append(record)
    entries.sort(key=lambda item: (item.get("question_id", ""), item.get("question", "")))
    return {
        "ok": approvals_error is None,
        "answers": entries,
        "count": len(entries),
        "warnings": [approvals_error] if approvals_error else [],
    }


def profile_approval_state(catalog_question: dict, profile_state: dict, root=None,
                           catalog=None) -> dict:
    """Approval-aware record for one profile-backed fact state already computed by caller."""
    loaded = catalog_service.load_catalog() if catalog is None else catalog
    merged = copy.deepcopy(catalog_question)
    merged.update(copy.deepcopy(profile_state))
    approvals_payload, approvals_error = _read_profile_approvals(root)
    approvals = approvals_payload.get("approvals") if isinstance(approvals_payload, dict) else {}
    return _profile_record_from_merged(
        merged, root=root, catalog=loaded, approvals=approvals,
        approvals_error=approvals_error,
    )


def get_profile_fact(question_id: str, root=None) -> dict | None:
    from . import questionnaire_service
    catalog = catalog_service.load_catalog()
    question = questionnaire_service.get_question(question_id, root=root, catalog=catalog)
    if question is None or not question.get("profile_source"):
        return None
    approvals_payload, approvals_error = _read_profile_approvals(root)
    approvals = approvals_payload.get("approvals") if isinstance(approvals_payload, dict) else {}
    return _profile_record_from_merged(
        question, root=root, catalog=catalog, approvals=approvals,
        approvals_error=approvals_error,
    )


def _global_record(entry: dict) -> dict:
    catalog_service.load_catalog()
    question = entry.get("question", "")
    legacy_unlinked = not bool(catalog_service.match_question_references(question))
    approved = bool(entry.get("approved") and entry.get("approval_valid") is True)
    status = entry.get("status", banks.STATUS_NEEDS_REVIEW)
    reason = str(
        entry.get("reason")
        or entry.get("approval_invalid_reason")
        or ("explicit user approval required" if not approved else "")
    )
    if approved and not entry.get("reusable", True):
        approved = False
    structured = copy.deepcopy(entry.get("structured_value")) if "structured_value" in entry else None
    return {
        "answer_id": f"global:{question}",
        "identity": f"global:{question}",
        "source_type": SOURCE_GLOBAL,
        "source": entry.get("source", banks.SOURCE_MANUAL),
        "source_origin": entry.get("source", banks.SOURCE_MANUAL),
        "source_id": question,
        "source_provenance": {
            "storage": "secrets/answer_bank.txt",
            "question_key": question,
            "origin": entry.get("source", banks.SOURCE_MANUAL),
        },
        "scope": entry.get("scope", banks.SCOPE_GLOBAL),
        "scope_id": entry.get("scope", banks.SCOPE_GLOBAL),
        "application_key": "",
        "question": question,
        "question_id": entry.get("question_id", ""),
        "answer": entry.get("answer", ""),
        "value": structured,
        "structured_value": structured,
        "display_value": entry.get("answer", ""),
        "answer_type": entry.get("answer_type", ""),
        "category": entry.get("category", ""),
        "sensitivity": entry.get("sensitivity", ""),
        "reuse_policy": entry.get("reuse_policy", ""),
        "explicit_confirmation_required": bool(entry.get("explicit_confirmation_required")),
        "status": status,
        "approval_status": entry.get("approval_status", "not_approved"),
        "approval_valid": approved,
        "approval_code": entry.get("approval_code", ""),
        "approval_invalid_reason": entry.get("approval_invalid_reason", ""),
        "approved": approved,
        "reusable": bool(approved and entry.get("reusable", True)),
        "reuse_authorized": bool(approved and entry.get("reusable", True)),
        "auto_reusable": bool(approved and entry.get("reusable", True)),
        "reuse_denied_reason": "" if approved else reason,
        "approval_fingerprint": entry.get("approval_fingerprint", "") if approved else "",
        "approval_version": entry.get("approval_version"),
        "approval_id": entry.get("approval_id", "") if approved else "",
        "approval": copy.deepcopy(entry.get("approval")),
        "present": True,
        "answered": True,
        "profile_backed": False,
        "legacy": legacy_unlinked,
        "legacy_unlinked": legacy_unlinked,
        "catalog_linked": not legacy_unlinked,
        "reason": reason,
        "approved_at": entry.get("approved_at", ""),
        "created_at": entry.get("created_at", ""),
        "updated_at": entry.get("updated_at", ""),
    }


def list_global_answers(root=None, *, status: str | None = None) -> dict:
    entries = banks.list_answers(root=root, status=status, include_answers=True)
    records = [_global_record(entry) for entry in entries]
    records.sort(key=lambda item: item["question"].lower())
    return {"ok": True, "answers": records, "count": len(records), "warnings": []}


def _application_records(root=None) -> dict:
    from . import workflow_service
    try:
        state = workflow_service.load_workflow_state(root)
    except Exception as error:
        return {"ok": False, "answers": [], "count": 0,
                "warnings": [f"workflow state unavailable: {error}"]}
    findings = {
        "ok": True,
        "answers": [],
        "count": 0,
        "warnings": [],
    }
    order = list(state.get("order") or [])
    for key in order:
        entry = state.get("opportunities", {}).get(key)
        if not isinstance(entry, dict):
            continue
        job = entry.get("job") if isinstance(entry.get("job"), dict) else {}
        for record in entry.get("questions") or []:
            if not isinstance(record, dict):
                continue
            if not workflow_service._record_has_application_answer(record):
                continue
            answer = workflow_service._question_answer_text(record)
            if not answer:
                continue
            question = str(record.get("question") or "").strip()
            catalog = catalog_service.load_catalog()
            matched = catalog_service.match_question_reference(question, catalog)
            catalog_version = str(catalog.get("catalog_version") or "") if matched else ""
            source_type_value = (
                str((record.get("source") or {}).get("type") or "application")
                if isinstance(record.get("source"), dict) else "application"
            )
            meta = workflow_service._application_question_meta(
                question, matched, catalog_version, source_type_value
            )
            kwargs = workflow_service._application_approval_bind_kwargs(
                entry, key, question, answer, matched=matched, meta=meta,
                catalog_version=catalog_version,
            )
            raw_approval = record.get("approval")
            if isinstance(raw_approval, dict):
                validation = approval.validate_approval(raw_approval, **kwargs)
            else:
                validation = {
                    "valid": False,
                    "code": "legacy_approval_unbound",
                    "reason": "application answer lacks content-bound approval; explicit confirmation required",
                    "approval_fingerprint": "",
                    "approval_version": None,
                    "approval_id": "",
                }
            workflow_valid = workflow_service.question_confirmation_valid(entry, record)
            approval_valid = bool(validation.get("valid") is True and workflow_valid)
            if approval_valid:
                approval_status = "approved"
                approval_reason = ""
            elif isinstance(raw_approval, dict):
                approval_status = "invalidated"
                approval_reason = str(
                    validation.get("reason") or "approved application answer is stale or invalid"
                )
            else:
                approval_status = "not_approved"
                approval_reason = str(
                    validation.get("reason") or "explicit confirmation required for this application"
                )
            if not workflow_valid and not approval_reason:
                approval_reason = "application confirmation is not valid for the current job description"
            sensitive = bool((matched or {}).get("sensitivity") in catalog_service.SENSITIVE_SENSITIVITIES) \
                or record.get("sensitive") is True or banks.question_requires_restriction(question)
            status = (
                banks.STATUS_APPROVED if approval_valid
                else (banks.STATUS_RESTRICTED if sensitive else banks.STATUS_NEEDS_REVIEW)
            )
            findings["answers"].append({
                "answer_id": f"application:{key}:{question}",
                "identity": f"application:{key}:{question}",
                "source_type": SOURCE_APPLICATION,
                "source": str(meta["source"] or "application"),
                "source_origin": str(meta["source"] or "application"),
                "source_id": f"{key}:{question}",
                "source_provenance": {
                    "storage": "runtime/workflow.json",
                    "workflow_key": key,
                    "company": job.get("company", ""),
                    "job_title": job.get("title", ""),
                    "question": question,
                },
                "scope": banks.SCOPE_APPLICATION,
                "scope_id": key,
                "application_key": key,
                "employer": job.get("company", ""),
                "job_title": job.get("title", ""),
                "question": question,
                "question_id": meta["question_id"],
                "answer": str(answer),
                "value": str(answer),
                "structured_value": str(answer),
                "display_value": str(answer),
                "answer_type": meta["answer_type"],
                "category": meta["category"],
                "sensitivity": meta["sensitivity"] or ("legal" if sensitive else ""),
                "reuse_policy": meta["reuse_policy"] or "per_application_confirmation",
                "explicit_confirmation_required": bool(meta["explicit_confirmation_required"]),
                "status": status,
                "approval_status": approval_status,
                "approval_valid": approval_valid,
                "approval_code": (
                    "approved" if approval_valid else str(validation.get("code") or "")
                ),
                "approval_invalid_reason": approval_reason,
                "approved": approval_valid,
                "reusable": approval_valid,
                "reuse_authorized": False,
                "scope_reuse_authorized": approval_valid,
                "auto_reusable": False,
                "reuse_denied_reason": (
                    "application-scoped answers are not globally reusable without explicit global "
                    "addition and approval"
                ),
                "approval_fingerprint": (
                    str(validation.get("approval_fingerprint") or "") if approval_valid else ""
                ),
                "approval_version": (
                    validation.get("approval_version") if approval_valid
                    else (raw_approval.get("approval_version")
                          if isinstance(raw_approval, dict) else None)
                ),
                "approval_id": str(validation.get("approval_id") or "") if approval_valid else "",
                "approval": copy.deepcopy(raw_approval) if isinstance(raw_approval, dict) else None,
                "present": True,
                "answered": True,
                "profile_backed": False,
                "legacy": raw_approval is None,
                "legacy_unlinked": False,
                "catalog_linked": matched is not None,
                "reason": approval_reason,
                "confirmed_for_job": bool(record.get("confirmed_for_job")),
                "requires_user_confirmation": bool(record.get("requires_user_confirmation", True)),
            })
    findings["count"] = len(findings["answers"])
    return findings


def list_answers(root=None, *, include_global: bool = True, include_profile: bool = True,
                 include_application: bool = False, application_key: str | None = None,
                 include_missing_profile: bool = False, status: str | None = None,
                 include_answers: bool = True) -> dict:
    """Return the unified logical Answer Bank view with source/approval metadata."""
    records = []
    warnings = []
    if include_global:
        global_result = list_global_answers(root=root)
        records.extend(global_result["answers"])
        warnings.extend(global_result.get("warnings") or [])
    if include_profile:
        profile_result = list_profile_facts(root=root, include_missing=include_missing_profile)
        records.extend(profile_result["answers"])
        warnings.extend(profile_result.get("warnings") or [])
    if include_application:
        app_result = _application_records(root=root)
        records.extend(
            item for item in app_result.get("answers", [])
            if application_key is None or item.get("application_key") == application_key
        )
        warnings.extend(app_result.get("warnings") or [])
    if status is not None:
        records = [item for item in records if item.get("status") == status]
    records.sort(key=lambda item: (item.get("source_type", ""), item.get("question", "").lower()))
    if not include_answers:
        for item in records:
            item.pop("answer", None)
            item.pop("display_value", None)
    counts = {"approved": 0, "needs_review": 0, "restricted": 0, "unanswered": 0}
    for item in records:
        key = item.get("status", "needs_review")
        counts[key] = counts.get(key, 0) + 1
    summary = {
        "answer_count": len(records),
        "approved_count": counts.get("approved", 0),
        "needs_review_count": counts.get("needs_review", 0),
        "restricted_count": counts.get("restricted", 0),
        "unanswered_count": counts.get("unanswered", 0),
        "global_count": sum(1 for item in records if item.get("source_type") == SOURCE_GLOBAL),
        "profile_backed_count": sum(1 for item in records if item.get("source_type") == SOURCE_PROFILE),
        "application_count": sum(1 for item in records if item.get("source_type") == SOURCE_APPLICATION),
        "approved_reusable_count": sum(
            1 for item in records if item.get("reuse_authorized") is True
        ),
    }
    return {
        "ok": True,
        "answers": records,
        "groups": _review_groups(records),
        "count": len(records),
        "summary": summary,
        "warnings": list(dict.fromkeys(warnings)),
    }


_REVIEW_GROUP_ORDER = (
    "Personal & contact", "Work authorization & legal",
    "Compensation", "Preferences & availability",
    "Professional background", "Profile-backed facts",
    "Voluntary demographics", "Application-specific", "Other",
)


def _review_group_for(item: dict) -> str:
    if item.get("source_type") == SOURCE_APPLICATION:
        return "Application-specific"
    if item.get("source_type") == SOURCE_PROFILE:
        return "Profile-backed facts"
    sensitivity = str(item.get("sensitivity") or "")
    category = str(item.get("category") or "")
    question_id = str(item.get("question_id") or "")
    if sensitivity in ("work_authorization", "legal") or category in (
        "work_authorization", "legal",
    ) or question_id.startswith(("work_authorization.", "legal.")):
        return "Work authorization & legal"
    if sensitivity == "compensation" or "compensation" in category or "salary" in question_id:
        return "Compensation"
    if sensitivity == "voluntary_demographic":
        return "Voluntary demographics"
    if sensitivity == "preference" or category.startswith("preferences"):
        return "Preferences & availability"
    if sensitivity in ("personal_contact", "professional_background") or category.startswith(
        ("personal", "professional", "education", "experience", "certifications")
    ):
        return "Personal & contact" if sensitivity == "personal_contact" else "Professional background"
    return "Other"


def _review_groups(records: list) -> list:
    """Grouped review view: one-time global approval workspace by category."""
    grouped: dict[str, list] = {}
    for item in records:
        grouped.setdefault(_review_group_for(item), []).append(item)
    groups = []
    for name in _REVIEW_GROUP_ORDER:
        items = grouped.get(name) or []
        if not items:
            continue
        groups.append({
            "name": name,
            "count": len(items),
            "approved_count": sum(1 for i in items if i.get("status") == banks.STATUS_APPROVED),
            "needs_review_count": sum(1 for i in items if i.get("status") == banks.STATUS_NEEDS_REVIEW),
            "restricted_count": sum(1 for i in items if i.get("status") == banks.STATUS_RESTRICTED),
            "answers": items,
        })
    return groups


def list_unified_answers(root=None, **kwargs) -> dict:
    return list_answers(root=root, **kwargs)


def get_answer(answer_id: str, root=None, *, include_profile: bool = True,
               include_application: bool = False) -> dict | None:
    if not isinstance(answer_id, str) or not answer_id.strip():
        return None
    result = list_answers(
        root=root, include_profile=include_profile,
        include_application=include_application, include_missing_profile=True,
    )
    for item in result.get("answers", []):
        if item.get("answer_id") == answer_id or item.get("identity") == answer_id:
            return item
    return None


def approve_profile_fact(question_id: str, root=None) -> dict:
    """Explicitly approve one existing profile-backed fact for automatic reuse."""
    if not isinstance(question_id, str) or not question_id.strip():
        return {"ok": False, "code": "invalid_question_id", "error": "question_id is required"}
    question_id = question_id.strip()
    from . import questionnaire_service
    catalog = catalog_service.load_catalog()
    catalog_question = catalog_service.get_question(question_id, catalog)
    if catalog_question is None:
        return {"ok": False, "code": "unknown_question",
                "error": f"unknown question_id {question_id!r}"}
    if not catalog_question.get("profile_source"):
        return {"ok": False, "code": "not_profile_backed",
                "error": "question is not a profile-backed fact"}
    profile_path = profile_paths.profile_json(root)
    approvals_path = profile_paths.profile_fact_approvals_path(root)
    try:
        with storage.file_lock(profile_path), storage.file_lock(approvals_path):
            merged = questionnaire_service.get_question(
                question_id, root=root, catalog=catalog, include_state=True
            )
            if merged is None:
                return {"ok": False, "code": "unknown_question",
                        "error": f"unknown question_id {question_id!r}"}
            if not merged.get("answered") or not merged.get("from_source_of_truth"):
                return {"ok": False, "code": "profile_source_missing",
                        "status": "unanswered",
                        "error": "profile-backed fact has no current value in its source"}
            if merged.get("source_mapping_supported", True) is False:
                return {"ok": False, "code": "source_mapping_unsupported",
                        "status": "unanswered",
                        "error": str(merged.get("source_mapping_error")
                                     or "profile source cannot populate this question without inference")}
            if catalog_question.get("conditional_on") and merged.get("available") is False:
                return {"ok": False, "code": "conditional_not_satisfied",
                        "status": banks.STATUS_NEEDS_REVIEW,
                        "error": "conditional prerequisite is not currently satisfied"}
            payload, error = _read_profile_approvals(root)
            if error or payload is None:
                return {"ok": False, "code": "profile_approvals_invalid",
                        "error": error or "profile fact approvals file is unreadable"}
            dependency = _profile_dependency(catalog_question, root=root, catalog=catalog)
            kwargs = _profile_bind_kwargs(
                catalog_question, merged, root=root, catalog=catalog,
                catalog_version=str(catalog.get("catalog_version") or ""),
                dependency=dependency,
            )
            approved_at, approved_at_iso = _now_pair()
            record = approval.build_approval(
                **kwargs,
                approved_at=approved_at,
                approved_at_iso=approved_at_iso,
                question_id=question_id,
                sensitivity=catalog_question["sensitivity"],
                reuse_policy=catalog_question["reuse_policy"],
            )
            payload["approvals"][question_id] = record
            _write_profile_approvals(approvals_path, payload)
    except storage.LockTimeoutError as error:
        return {"ok": False, "code": "lock_timeout", "error": str(error)}
    entry = get_profile_fact(question_id, root=root)
    return {
        "ok": True,
        "question_id": question_id,
        "question": catalog_question["question"],
        "status": banks.STATUS_APPROVED,
        "approved_at": approved_at,
        "approval": copy.deepcopy(record),
        "approval_id": record["approval_id"],
        "approval_version": record["approval_version"],
        "approval_fingerprint": record["approval_fingerprint"],
        "answer_fingerprint": record["answer_fingerprint"],
        "question_fingerprint": record["question_fingerprint"],
        "source_fingerprint": record["source_fingerprint"],
        "scope_fingerprint": record["scope_fingerprint"],
        "policy_fingerprint": record["policy_fingerprint"],
        "entry": entry,
    }


def revoke_profile_fact(question_id: str, root=None) -> dict:
    """Explicitly revoke approval for one profile-backed fact."""
    if not isinstance(question_id, str) or not question_id.strip():
        return {"ok": False, "code": "invalid_question_id", "error": "question_id is required"}
    question_id = question_id.strip()
    catalog = catalog_service.load_catalog()
    catalog_question = catalog_service.get_question(question_id, catalog)
    if catalog_question is None:
        return {"ok": False, "code": "unknown_question",
                "error": f"unknown question_id {question_id!r}"}
    if not catalog_question.get("profile_source"):
        return {"ok": False, "code": "not_profile_backed",
                "error": "question is not a profile-backed fact"}
    approvals_path = profile_paths.profile_fact_approvals_path(root)
    try:
        with storage.file_lock(approvals_path):
            payload, error = _read_profile_approvals(root)
            if error or payload is None:
                return {"ok": False, "code": "profile_approvals_invalid",
                        "error": error or "profile fact approvals file is unreadable"}
            revoked = question_id in payload["approvals"]
            payload["approvals"].pop(question_id, None)
            if revoked:
                _write_profile_approvals(approvals_path, payload)
    except storage.LockTimeoutError as error:
        return {"ok": False, "code": "lock_timeout", "error": str(error)}
    restricted = bool(
        catalog_service.question_requires_restriction(catalog_question)
        or banks._authoritative_restriction_reason(catalog_question["question"], {})
    )
    status = banks.STATUS_RESTRICTED if restricted else banks.STATUS_NEEDS_REVIEW
    entry = get_profile_fact(question_id, root=root)
    return {
        "ok": True,
        "question_id": question_id,
        "question": catalog_question["question"],
        "status": status,
        "revoked": revoked,
        "entry": entry,
    }


def reconcile_profile_fact_approvals(root=None) -> dict:
    """Remove profile fact approvals whose value/source/question/policy no longer matches.

    Called after profile/preference mutations and safe to call when no approvals exist.
    """
    approvals_path = profile_paths.profile_fact_approvals_path(root)
    if not approvals_path.is_file():
        return {"ok": True, "removed": [], "count": 0}
    from . import questionnaire_service
    catalog = catalog_service.load_catalog()
    catalog_version = str(catalog.get("catalog_version") or "")
    try:
        with storage.file_lock(profile_paths.profile_json(root)), storage.file_lock(approvals_path):
            payload, error = _read_profile_approvals(root)
            if error or payload is None:
                return {"ok": False, "code": "profile_approvals_invalid",
                        "error": error or "profile fact approvals file is unreadable",
                        "removed": []}
            invalidated = []
            for question_id, record in list(payload["approvals"].items()):
                catalog_question = catalog_service.get_question(question_id, catalog)
                if not isinstance(record, dict) or record.get("revoked_at") \
                        or record.get("invalidated_at"):
                    continue
                invalid_code = ""
                invalid_reason = ""
                if catalog_question is None or not catalog_question.get("profile_source"):
                    invalid_code = "question_changed"
                    invalid_reason = "profile-backed question removed or changed source policy"
                else:
                    merged = questionnaire_service.get_question(
                        question_id, root=root, catalog=catalog, include_state=True
                    )
                    if not isinstance(merged, dict) or not merged.get("answered") \
                            or not merged.get("from_source_of_truth") \
                            or merged.get("source_mapping_supported", True) is False \
                            or merged.get("available", True) is False:
                        invalid_code = "source_or_value_changed"
                        invalid_reason = "profile-backed fact value or source changed; re-approval required"
                    else:
                        kwargs = _profile_bind_kwargs(
                            catalog_question, merged, root=root, catalog=catalog,
                            catalog_version=catalog_version,
                        )
                        result = approval.validate_approval(record, **kwargs)
                        if result.get("valid") is not True:
                            invalid_code = str(result.get("code") or "approval_invalid")
                            invalid_reason = str(
                                result.get("reason") or "approval no longer matches the fact"
                            )
                if invalid_code:
                    invalidated.append(question_id)
                    updated = copy.deepcopy(record)
                    updated["revoked_at"] = storage.today()
                    updated["invalidation_code"] = invalid_code
                    updated["invalidation_reason"] = invalid_reason
                    payload["approvals"][question_id] = updated
            if invalidated:
                _write_profile_approvals(approvals_path, payload)
            return {"ok": True, "removed": invalidated, "count": len(invalidated)}
    except storage.LockTimeoutError as error:
        return {"ok": False, "code": "lock_timeout", "error": str(error), "removed": []}


def invalidate_profile_fact_approvals(root=None) -> dict:
    return reconcile_profile_fact_approvals(root=root)


def _resolve_answer_target(target, source_type=None, question=None, question_id=None,
                           application_key=None):
    if isinstance(target, dict):
        source_type = target.get("source_type") or source_type or target.get("source")
        question = target.get("question") or question
        question_id = target.get("question_id") or question_id
        application_key = target.get("application_key") or application_key
        if not question and target.get("source_id") and source_type != SOURCE_PROFILE:
            question = target.get("source_id")
    elif isinstance(target, str):
        if source_type == SOURCE_PROFILE:
            question_id = question_id or target
        elif source_type == SOURCE_APPLICATION:
            question = question or target
        elif question is None and question_id is None:
            if target.startswith("profile:"):
                source_type = SOURCE_PROFILE
                question_id = target.split(":", 1)[1]
            elif target.startswith("global:"):
                source_type = SOURCE_GLOBAL
                question = target.split(":", 1)[1]
            else:
                question = target
    return source_type, question, question_id, application_key


def _route_claim_text(value):
    return value.strip() if isinstance(value, str) else value


def _clean_route_text(value) -> str:
    return value.strip() if isinstance(value, str) and value.strip() else ""


def _approval_route(target=None, source_type=None, question=None, question_id=None,
                    application_key=None):
    """Resolve an approve/revoke target to exactly one storage scope, or fail closed.

    Explicit ``source_type`` claims (including dict-target and ``profile:``/``global:``
    string-prefix claims) always win over defaults and are never silently rerouted:
    application-scoped operations require a valid ``application_key`` and question text,
    profile-scoped operations require ``question_id`` and no ``application_key``, and
    global operations require question text and no ``application_key``. Conflicting or
    unknown source claims return ``invalid_target``.

    Backward-compatible defaults apply only when no explicit source is claimed: a bare
    ``question_id`` targets a profile fact, question text (including a plain string
    target) targets the global Answer Bank, and an ``application_key`` with question
    text targets that application. Returns ``(kind, question, question_id,
    application_key, error)`` where ``kind`` is a ``SOURCE_*`` constant or ``None``.
    """
    def invalid(error):
        return None, "", "", "", {"ok": False, "code": "invalid_target", "error": error}

    kw_source = _route_claim_text(source_type)
    dict_source = ""
    if isinstance(target, dict):
        raw_source = target.get("source_type") or target.get("source")
        dict_source = _route_claim_text(raw_source)
        for field, kw_value in (
            ("question", question), ("question_id", question_id),
            ("application_key", application_key),
        ):
            dict_value = _clean_route_text(target.get(field))
            kw_clean = _clean_route_text(kw_value)
            if dict_value and kw_clean and dict_value != kw_clean:
                return invalid(f"conflicting {field} arguments")
    claims = {claim for claim in (kw_source, dict_source) if claim}
    if len(claims) > 1:
        return invalid("conflicting source_type arguments")
    if isinstance(target, str):
        stripped_target = target.strip()
        prefix_claim = ""
        if stripped_target.startswith("profile:"):
            prefix_claim = SOURCE_PROFILE
        elif stripped_target.startswith("global:"):
            prefix_claim = SOURCE_GLOBAL
        if prefix_claim and claims and prefix_claim not in claims:
            return invalid("conflicting source_type arguments")

    resolved_source, resolved_question, resolved_qid, resolved_key = (
        _resolve_answer_target(
            target, source_type=source_type, question=question,
            question_id=question_id, application_key=application_key,
        )
    )
    source = _route_claim_text(resolved_source)
    clean_question = _clean_route_text(resolved_question)
    clean_qid = _clean_route_text(resolved_qid)
    clean_key = _clean_route_text(resolved_key)
    if source and source not in (SOURCE_GLOBAL, SOURCE_PROFILE, SOURCE_APPLICATION):
        return invalid("unknown source_type")
    key_claimed = bool(clean_key)
    key_valid = key_claimed and not any(ch.isspace() for ch in clean_key)

    if source == SOURCE_APPLICATION:
        if key_valid and clean_question:
            return SOURCE_APPLICATION, clean_question, clean_qid, clean_key, None
        return invalid(
            "application-scoped operations require a valid application_key and question"
        )
    if source == SOURCE_PROFILE:
        if key_claimed:
            return invalid("profile-scoped operations cannot specify application_key")
        if clean_qid:
            return SOURCE_PROFILE, clean_question, clean_qid, clean_key, None
        return invalid("profile-scoped operations require question_id")
    if source == SOURCE_GLOBAL:
        if key_claimed:
            return invalid("global operations cannot specify application_key")
        if clean_question:
            return SOURCE_GLOBAL, clean_question, clean_qid, clean_key, None
        return invalid("global operations require question")

    # No explicit source claim: documented backward-compatible defaults only.
    if key_claimed:
        if key_valid and clean_question:
            return SOURCE_APPLICATION, clean_question, clean_qid, clean_key, None
        return invalid(
            "application-scoped operations require a valid application_key and question"
        )
    if clean_qid and clean_question:
        return invalid(
            "ambiguous target: question_id and question require an explicit source_type"
        )
    if clean_qid:
        return SOURCE_PROFILE, clean_question, clean_qid, clean_key, None
    if clean_question:
        return SOURCE_GLOBAL, clean_question, clean_qid, clean_key, None
    return invalid("unable to identify answer source")


def approve_answer(target=None, root=None, *, source_type=None, question=None,
                   question_id=None, application_key=None) -> dict:
    """Unified explicit approval entry point for global, profile, or application answers.

    Routing is explicit-source-first and fail-closed (see ``_approval_route``); a plain
    question target with no source claim keeps the documented global default used by
    legacy adapters.
    """
    kind, clean_question, clean_qid, clean_key, error = _approval_route(
        target, source_type=source_type, question=question,
        question_id=question_id, application_key=application_key,
    )
    if error is not None:
        return error
    if kind == SOURCE_PROFILE:
        return approve_profile_fact(clean_qid, root=root)
    if kind == SOURCE_GLOBAL:
        return banks.approve_answer(clean_question, root=root)
    from . import workflow_service
    return workflow_service.approve_question_answer(
        root, clean_key, clean_question, approve=True
    )


def revoke_answer(target=None, root=None, *, source_type=None, question=None,
                  question_id=None, application_key=None) -> dict:
    """Unified explicit revocation entry point; routing matches :func:`approve_answer`."""
    kind, clean_question, clean_qid, clean_key, error = _approval_route(
        target, source_type=source_type, question=question,
        question_id=question_id, application_key=application_key,
    )
    if error is not None:
        return error
    if kind == SOURCE_PROFILE:
        return revoke_profile_fact(clean_qid, root=root)
    if kind == SOURCE_GLOBAL:
        return banks.revoke_approval(clean_question, root=root)
    from . import workflow_service
    return workflow_service.approve_question_answer(
        root, clean_key, clean_question, approve=False
    )


def _profile_match_score(question_text: str, record: dict, catalog: dict) -> float:
    catalog_question = catalog_service.get_question(record.get("question_id", ""), catalog)
    if catalog_question is None:
        return banks.score(question_text, record.get("question", ""))
    references = [catalog_question["question"], *(catalog_question.get("aliases") or [])]
    wanted = banks.norm(question_text)
    if wanted and wanted == banks.norm(catalog_question["id"]):
        return 1.0
    if wanted and any(wanted == banks.norm(ref) for ref in references if isinstance(ref, str)):
        return 1.0
    return max((banks.score(question_text, str(ref)) for ref in references), default=0.0)


def _candidate_authorized(item: dict, score: float, min_relevance: float,
                          match_info: dict | None = None) -> tuple[bool, str]:
    match_info = match_info if isinstance(match_info, dict) else {}
    if match_info.get("exact") is not True and match_info.get("verified_semantic") is not True:
        return False, str(
            match_info.get("reason")
            or "exact or verified semantic question match required"
        )
    if item.get("source_type") == SOURCE_APPLICATION:
        return False, str(
            item.get("reuse_denied_reason")
            or "application-scoped answers are not globally reusable without explicit approval"
        )
    if item.get("approval_valid") is not True or item.get("status") != banks.STATUS_APPROVED:
        return False, str(
            item.get("approval_invalid_reason")
            or item.get("reason")
            or "approval could not be verified"
        )
    if item.get("reuse_authorized") is not True:
        return False, str(item.get("reuse_denied_reason") or "reuse is not authorized")
    return True, ""


def retrieve_answers(question: str, root=None, *, limit: int = 5,
                     include_global: bool = True, include_profile: bool = True,
                     include_application: bool = False, application_key: str | None = None,
                     include_unapproved: bool = False,
                     min_relevance: float = AUTO_RELEVANCE_THRESHOLD) -> list[dict]:
    """Retrieval across unified Answer Bank sources.

    Only validly approved exact trusted matches or verified semantic
    equivalents (deterministic context gate) may be returned as authorized.
    Lexical score is informational only and never sufficient for authorization.
    Globally approved answers — including sensitive ones explicitly approved
    globally — reuse automatically for exact/verified-equivalent questions
    without per-application confirmation.
    """
    requested = str(question or "").strip()
    if not requested:
        return []
    catalog = catalog_service.load_catalog()
    candidates: list[dict] = []

    def build_candidate(item: dict, score_value: float, match_info: dict,
                        *, application: bool = False) -> dict:
        authorized, denied = _candidate_authorized(
            item, score_value, min_relevance, match_info
        )
        candidate = copy.deepcopy(item)
        candidate["score"] = round(score_value, 2)
        candidate["match_classification"] = match_info.get("classification", "new_unmatched")
        candidate["match_type"] = match_info.get("match_type", "none")
        candidate["exact_match"] = bool(match_info.get("exact"))
        candidate["verified_semantic"] = bool(match_info.get("verified_semantic"))
        candidate["match_reason"] = str(match_info.get("reason") or "")
        candidate["reuse_authorized"] = authorized
        candidate["auto_reusable"] = bool(authorized)
        candidate["reuse_denied_reason"] = denied
        if application:
            candidate["scope_reuse_authorized"] = bool(
                (match_info.get("exact") is True
                 or match_info.get("verified_semantic") is True)
                and item.get("scope_reuse_authorized") is True
            )
        return candidate

    if include_global:
        global_records = list_global_answers(root=root)["answers"]
        for item in global_records:
            match_info = answer_match_service.effective_match(
                requested, item.get("question", ""),
                candidate_question_id=item.get("question_id", ""), catalog=catalog,
            )
            score_value = banks.score(requested, item["question"])
            if score_value <= 0 and not (match_info.get("exact") or match_info.get("verified_semantic")):
                continue
            candidate = build_candidate(item, score_value, match_info)
            if candidate["reuse_authorized"] or include_unapproved:
                candidates.append(candidate)
    if include_profile:
        profile_records = list_profile_facts(root=root, include_missing=False)["answers"]
        for item in profile_records:
            match_info = answer_match_service.effective_match(
                requested, item.get("question", ""),
                candidate_question_id=item.get("question_id", ""), catalog=catalog,
            )
            score_value = _profile_match_score(requested, item, catalog)
            if score_value <= 0 and not (match_info.get("exact") or match_info.get("verified_semantic")):
                continue
            candidate = build_candidate(item, score_value, match_info)
            if candidate["reuse_authorized"] or include_unapproved:
                candidates.append(candidate)
    if include_application:
        app_records = _application_records(root=root).get("answers", [])
        for item in app_records:
            if application_key is not None and item.get("application_key") != application_key:
                continue
            match_info = answer_match_service.effective_match(
                requested, item.get("question", ""),
                candidate_question_id=item.get("question_id", ""), catalog=catalog,
            )
            score_value = banks.score(requested, item["question"])
            if score_value <= 0 and not (match_info.get("exact") or match_info.get("verified_semantic")):
                continue
            candidate = build_candidate(item, score_value, match_info, application=True)
            if candidate["reuse_authorized"] or include_unapproved:
                candidates.append(candidate)
    candidates.sort(
        key=lambda item: (
            0 if item.get("reuse_authorized") else 1,
            -float(item.get("score") or 0),
            item.get("source_type", ""),
            item.get("question", "").lower(),
        )
    )
    return candidates[:max(0, int(limit))]


def retrieve_authorized_answers(question: str, root=None, *, limit: int = 5,
                                include_global: bool = True, include_profile: bool = True,
                                include_application: bool = False,
                                application_key: str | None = None,
                                min_relevance: float = AUTO_RELEVANCE_THRESHOLD) -> list[dict]:
    return retrieve_answers(
        question, root=root, limit=limit, include_global=include_global,
        include_profile=include_profile, include_application=include_application,
        application_key=application_key, include_unapproved=False,
        min_relevance=min_relevance,
    )


def answer_for_application(question: str, root=None, *, limit: int = 3) -> dict:
    """Unified application lookup: exact/approved candidates only; ask when unavailable."""
    approved = retrieve_authorized_answers(question, root=root, limit=limit)
    if approved:
        return {
            "question": question,
            "approved": True,
            "requires_confirmation": False,
            "answer": approved[0]["answer"],
            "match": approved[0],
            "approved_matches": approved,
            "source_type": approved[0].get("source_type"),
            "approval_fingerprint": approved[0].get("approval_fingerprint"),
            "approval_version": approved[0].get("approval_version"),
        }
    pending = retrieve_answers(
        question, root=root, limit=limit, include_unapproved=True,
    )
    return {
        "question": question,
        "approved": False,
        "requires_confirmation": True,
        "answer": None,
        "approved_matches": [],
        "pending_candidates": pending,
        "next_step": "ask the user for an answer, save/approve the exact answer or profile fact "
                     "through the unified Answer Bank before automatic reuse",
    }
