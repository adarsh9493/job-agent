"""Deterministic, content-bound approval records and validation.

SECURITY MODEL: the deterministic SHA-256 fingerprints in this module provide content-integrity
checking against accidental edits, stale metadata, and mismatched bindings. They are NOT proof
of user authorization or protection against an attacker who can modify both stored answers/facts
and the stored approval/fingerprint records: there is no secret key, HMAC, or signature.
Approval validity is always re-evaluated against current data at the read/use point.

This module is pure: it performs no file I/O and has no persistence side effects. It is shared
by the global Answer Bank, profile-backed fact approvals, and the unified Answer Bank facade so
all approval paths use the same fingerprint and validity rules.
"""
from __future__ import annotations

import copy
import hashlib
import json

APPROVAL_VERSION = 1
APPROVAL_SOURCE_EXPLICIT = "explicit_user_action"
_MISSING = object()

_REQUIRED_FIELDS = (
    "approval_version",
    "approval_fingerprint",
    "answer_fingerprint",
    "question_fingerprint",
    "policy_fingerprint",
    "source_fingerprint",
    "scope_fingerprint",
    "approved_at",
    "approval_source",
)


def canonical_json(value) -> str:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=str,
    )


def sha256_value(value) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def answer_fingerprint(answer, *, structured_value=_MISSING, answer_type="") -> str:
    """Fingerprint the exact stored answer/value and its canonical representation."""
    structured = None if structured_value is _MISSING else structured_value
    return sha256_value({
        "kind": "answer",
        "answer": str(answer if answer is not None else ""),
        "structured_value": structured,
        "answer_type": str(answer_type or ""),
    })


def question_fingerprint(question_text, metadata=None, *, catalog_question=None,
                         catalog_version="", conditional_dependency=None) -> str:
    """Fingerprint question identity, meaning, catalog policy, and conditions."""
    metadata = metadata if isinstance(metadata, dict) else {}
    catalog = catalog_question if isinstance(catalog_question, dict) else {}
    return sha256_value({
        "kind": "question",
        "stored_question": str(question_text or ""),
        "original_question": str(
            metadata.get("original_question") or metadata.get("question") or question_text or ""
        ),
        "metadata_question_id": str(metadata.get("question_id") or ""),
        "catalog_question_id": str(catalog.get("id") or ""),
        "catalog_question": str(catalog.get("question") or ""),
        "category": str(catalog.get("category_id") or metadata.get("category") or ""),
        "answer_type": str(catalog.get("answer_type") or metadata.get("answer_type") or ""),
        "sensitivity": str(catalog.get("sensitivity") or metadata.get("sensitivity") or ""),
        "reuse_policy": str(catalog.get("reuse_policy") or metadata.get("reuse_policy") or ""),
        "explicit_confirmation_required": bool(
            catalog.get("explicit_confirmation_required")
            if catalog else metadata.get("explicit_confirmation_required") is True
        ),
        "catalog_version": str(catalog_version or metadata.get("catalog_version") or ""),
        "catalog_matched": bool(catalog),
        "conditional_dependency": (
            copy.deepcopy(conditional_dependency)
            if isinstance(conditional_dependency, dict) else None
        ),
    })


def policy_fingerprint(metadata=None, *, catalog_question=None, restriction_reason="") -> str:
    metadata = metadata if isinstance(metadata, dict) else {}
    catalog = catalog_question if isinstance(catalog_question, dict) else {}
    return sha256_value({
        "kind": "policy",
        "sensitivity": str(catalog.get("sensitivity") or metadata.get("sensitivity") or ""),
        "reuse_policy": str(
            catalog.get("reuse_policy") or metadata.get("reuse_policy") or ""
        ),
        "explicit_confirmation_required": bool(
            catalog.get("explicit_confirmation_required")
            if catalog else metadata.get("explicit_confirmation_required") is True
        ),
        "restriction_reason": str(restriction_reason or ""),
    })


def source_fingerprint(source_identity) -> str:
    return sha256_value({
        "kind": "source",
        "identity": copy.deepcopy(source_identity) if source_identity is not None else None,
    })


def scope_fingerprint(scope: str, application_key=None) -> str:
    return sha256_value({
        "kind": "scope",
        "scope": str(scope or ""),
        "application_key": str(application_key or ""),
    })


def _binding_fingerprint(components: dict) -> str:
    return sha256_value({
        "kind": "approval_binding",
        "approval_version": APPROVAL_VERSION,
        "answer_fingerprint": components["answer_fingerprint"],
        "question_fingerprint": components["question_fingerprint"],
        "policy_fingerprint": components["policy_fingerprint"],
        "source_fingerprint": components["source_fingerprint"],
        "scope_fingerprint": components["scope_fingerprint"],
    })


def build_approval(*, answer, structured_value=_MISSING, answer_type="", question_text,
                   metadata=None, catalog_question=None, catalog_version="",
                   conditional_dependency=None, source_identity, scope="global",
                   application_key=None, policy_restriction_reason="", approved_at="",
                   approved_at_iso="", question_id="", sensitivity="", reuse_policy="") -> dict:
    """Create an explicit, content-bound approval record from current bindings."""
    answer_fp = answer_fingerprint(
        answer, structured_value=structured_value, answer_type=answer_type
    )
    question_fp = question_fingerprint(
        question_text, metadata, catalog_question=catalog_question,
        catalog_version=catalog_version, conditional_dependency=conditional_dependency,
    )
    policy_fp = policy_fingerprint(
        metadata, catalog_question=catalog_question, restriction_reason=policy_restriction_reason
    )
    source_fp = source_fingerprint(source_identity)
    scope_fp = scope_fingerprint(scope, application_key=application_key)
    components = {
        "answer_fingerprint": answer_fp,
        "question_fingerprint": question_fp,
        "policy_fingerprint": policy_fp,
        "source_fingerprint": source_fp,
        "scope_fingerprint": scope_fp,
    }
    fingerprint = _binding_fingerprint(components)
    approval_id = "apr-" + hashlib.sha256(
        (fingerprint + str(approved_at_iso or approved_at or "")).encode("utf-8")
    ).hexdigest()[:24]
    return {
        "approval_version": APPROVAL_VERSION,
        "approval_id": approval_id,
        "approval_fingerprint": fingerprint,
        "binding_fingerprint": fingerprint,
        **components,
        "approved_at": str(approved_at or ""),
        "approved_at_iso": str(approved_at_iso or approved_at or ""),
        "approval_source": APPROVAL_SOURCE_EXPLICIT,
        "question_id": str(question_id or ""),
        "answer_type": str(answer_type or ""),
        "sensitivity": str(sensitivity or ""),
        "reuse_policy": str(reuse_policy or ""),
        "scope": str(scope or "global"),
        "application_key": str(application_key or ""),
        "source_identity": copy.deepcopy(source_identity),
    }


def _invalid(code: str, reason: str, approval=None) -> dict:
    result = {
        "valid": False,
        "code": code,
        "reason": reason,
        "approval_fingerprint": "",
        "approval_version": None,
    }
    if isinstance(approval, dict):
        result["approval_id"] = str(approval.get("approval_id") or "")
        result["approval_version"] = approval.get("approval_version")
        result["stored_approval_fingerprint"] = str(approval.get("approval_fingerprint") or "")
    return result


def validate_approval(approval, *, answer, structured_value=_MISSING, answer_type="",
                      question_text, metadata=None, catalog_question=None,
                      catalog_version="", conditional_dependency=None,
                      source_identity, scope="global", application_key=None,
                      policy_restriction_reason="") -> dict:
    """Validate an approval record against current content and bindings. Fail closed."""
    if not isinstance(approval, dict):
        return _invalid("approval_missing", "explicit user approval required")
    missing = [field for field in _REQUIRED_FIELDS if field not in approval]
    if missing:
        return _invalid(
            "approval_invalid", "approval record is missing required binding fields", approval
        )
    if approval.get("approval_version") != APPROVAL_VERSION:
        return _invalid("approval_version_unsupported",
                        "approval record version is not supported", approval)
    if approval.get("revoked_at") or approval.get("invalidated_at"):
        return _invalid(
            "approval_revoked",
            str(approval.get("invalidation_reason") or "approval was revoked or invalidated"),
            approval,
        )
    try:
        stored_components = {
            field: str(approval.get(field) or "")
            for field in (
                "answer_fingerprint", "question_fingerprint", "policy_fingerprint",
                "source_fingerprint", "scope_fingerprint",
            )
        }
        expected_stored = _binding_fingerprint(stored_components)
    except Exception:
        return _invalid("approval_invalid", "approval record could not be validated", approval)
    if str(approval.get("approval_fingerprint") or "") != expected_stored:
        return _invalid("approval_integrity_failed",
                        "approval record fingerprint is inconsistent", approval)
    expected = build_approval(
        answer=answer,
        structured_value=structured_value,
        answer_type=answer_type,
        question_text=question_text,
        metadata=metadata,
        catalog_question=catalog_question,
        catalog_version=catalog_version,
        conditional_dependency=conditional_dependency,
        source_identity=source_identity,
        scope=scope,
        application_key=application_key,
        policy_restriction_reason=policy_restriction_reason,
        approved_at=approval.get("approved_at", ""),
        approved_at_iso=approval.get("approved_at_iso", ""),
        question_id=approval.get("question_id", ""),
        sensitivity=approval.get("sensitivity", ""),
        reuse_policy=approval.get("reuse_policy", ""),
    )
    if stored_components["answer_fingerprint"] != expected["answer_fingerprint"]:
        return _invalid("content_changed",
                        "answer content changed since explicit approval; re-approval required",
                        approval)
    if stored_components["source_fingerprint"] != expected["source_fingerprint"]:
        return _invalid("source_changed",
                        "answer source changed since explicit approval; re-approval required",
                        approval)
    if stored_components["scope_fingerprint"] != expected["scope_fingerprint"]:
        return _invalid("scope_changed",
                        "answer scope changed since explicit approval; re-approval required",
                        approval)
    if stored_components["question_fingerprint"] != expected["question_fingerprint"]:
        return _invalid("question_changed",
                        "question identity, meaning, or conditions changed since explicit "
                        "approval; re-approval required", approval)
    if stored_components["policy_fingerprint"] != expected["policy_fingerprint"]:
        return _invalid("policy_changed",
                        "approval policy or sensitivity changed since explicit approval; "
                        "re-approval required", approval)
    return {
        "valid": True,
        "code": "approved",
        "reason": "",
        "approval_id": str(approval.get("approval_id") or ""),
        "approval_fingerprint": expected["approval_fingerprint"],
        "approval_version": APPROVAL_VERSION,
    }
