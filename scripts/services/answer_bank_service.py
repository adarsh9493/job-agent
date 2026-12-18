"""Answer Bank backend service with backward-compatible approval metadata.

Existing files keep the schema ``{"version": 1, "updated_at": ..., "answers": {q: a}}``.
New metadata is stored in an optional top-level ``metadata`` mapping keyed by question:

    {"status": "approved" | "needs_review" | "restricted",
     "created_at": "YYYY-MM-DD", "updated_at": "YYYY-MM-DD", "approved_at": "..."}

Optional Phase 1 metadata fields (all backward-compatible, never inferred):
``question_id``, ``original_question``, ``category``, ``answer_type``, ``sensitivity``,
``reuse_policy``, ``source`` (onboarding/application/manual), ``scope`` (global/application),
``catalog_version``, ``confirmed_at``, ``reviewed_at``, ``structured_value``, and
``explicit_confirmation_required``.

Answers without metadata (legacy files) are never assumed approved: they are reported as
``needs_review``, or ``restricted`` when the question is legal/immigration/sensitive.
Application-specific answers use ``scope="application"`` in the data model but are deliberately
rejected by the global bank writer; they must stay in opportunity/workflow state until an explicit
save-for-future action.
"""
from __future__ import annotations

import copy
import re
import sys
from pathlib import Path

_RUNTIME = Path(__file__).resolve().parents[1] / "runtime"
if str(_RUNTIME) not in sys.path:
    sys.path.insert(0, str(_RUNTIME))

import profile_paths  # noqa: E402
from . import privacy, question_catalog_service, storage  # noqa: E402

VERSION = 1
STATUS_APPROVED = "approved"
STATUS_NEEDS_REVIEW = "needs_review"
STATUS_RESTRICTED = "restricted"
VALID_STATUSES = (STATUS_APPROVED, STATUS_NEEDS_REVIEW, STATUS_RESTRICTED)

SOURCE_ONBOARDING = "onboarding"
SOURCE_APPLICATION = "application"
SOURCE_MANUAL = "manual"
VALID_SOURCES = question_catalog_service.VALID_ANSWER_SOURCES
SCOPE_GLOBAL = "global"
SCOPE_APPLICATION = "application"
VALID_SCOPES = question_catalog_service.VALID_ANSWER_SCOPES
_REUSABLE = question_catalog_service.REUSE_REUSABLE_AFTER_APPROVAL
_PER_APPLICATION = question_catalog_service.REUSE_PER_APPLICATION_CONFIRMATION
_RESERVED_METADATA_KEYS = {
    "status", "approved", "approved_at", "created_at", "updated_at", "reason",
    "needs_confirmation", "restricted",
}

STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "do", "does", "for", "from", "have", "how",
    "i", "if", "in", "is", "it", "of", "on", "or", "please", "the", "this", "to", "was", "we",
    "what", "when", "where", "which", "who", "why", "will", "with", "you", "your",
}


def _resolve_path(path=None, root=None) -> Path:
    return Path(path) if path is not None else profile_paths.answers_path(root)


def empty_bank() -> dict:
    return {"version": VERSION, "updated_at": storage.today(), "answers": {}}


def norm(text) -> str:
    return re.sub(r"[^a-z0-9]", "", str(text or "").lower())


def words(text) -> list[str]:
    return [
        word for word in re.findall(r"[a-z0-9+#]+", str(text or "").lower())
        if word not in STOPWORDS
    ]


def score(question: str, candidate: str) -> float:
    """Exact-match, normalized-containment, and token-overlap scoring (unchanged)."""
    asked = words(question)
    if not asked or not candidate:
        return 0.0
    known = set(words(candidate))
    overlap = len(set(asked) & known) / len(set(asked))
    if norm(question) == norm(candidate):
        return 1.0
    if norm(question) and norm(question) in norm(candidate):
        return max(overlap, 0.95)
    return overlap


def setup_guidance(path=None, root=None) -> str:
    resolved = _resolve_path(path, root)
    return (
        f"answers bank not found at {resolved}; run onboarding to create it, or "
        "run 'python scripts/runtime/answers.py init' / add one with "
        "'python scripts/runtime/answers.py add \"<question>\" \"<answer>\"'"
    )


def _read_raw(path: Path):
    """Return (raw, error). Missing file -> empty bank; malformed file -> error, never rewritten."""
    if not path.is_file():
        return empty_bank(), None
    raw = storage.read_json(path, default=None)
    if not isinstance(raw, dict) or not isinstance(raw.get("answers"), dict):
        return None, f"answers bank at {path} is unreadable; left untouched"
    normalized = dict(raw)
    normalized["version"] = raw.get("version", VERSION)
    normalized["updated_at"] = raw.get("updated_at", storage.today())
    normalized["answers"] = dict(raw["answers"])
    metadata = raw.get("metadata")
    normalized["metadata"] = dict(metadata) if isinstance(metadata, dict) else {}
    return normalized, None


def _effective_status(question: str, metadata_entry) -> str:
    if privacy.is_sensitive_question(question) or _metadata_requires_restriction(metadata_entry):
        return STATUS_RESTRICTED
    if isinstance(metadata_entry, dict):
        status = metadata_entry.get("status")
        if status in VALID_STATUSES:
            return status
    return STATUS_NEEDS_REVIEW


def _metadata_requires_restriction(metadata_entry) -> bool:
    """True when optional catalog/metadata policy requires restricted per-use handling."""
    if not isinstance(metadata_entry, dict):
        return False
    if metadata_entry.get("sensitivity") in question_catalog_service.SENSITIVE_SENSITIVITIES:
        return True
    if metadata_entry.get("reuse_policy") == _PER_APPLICATION:
        return True
    return metadata_entry.get("explicit_confirmation_required") is True


def _restricted_reason(question: str, metadata_entry) -> str:
    reason = privacy.sensitive_reason(question)
    if reason:
        return reason
    if isinstance(metadata_entry, dict):
        sensitivity = metadata_entry.get("sensitivity")
        if sensitivity:
            return f"restricted: sensitivity classification '{sensitivity}'"
        if metadata_entry.get("reuse_policy") == _PER_APPLICATION:
            return "restricted: requires explicit confirmation per application"
        if metadata_entry.get("explicit_confirmation_required") is True:
            return "restricted: explicit confirmation required"
    return "sensitive question"


def validate_answer_metadata(metadata, *, question=None, catalog_entry=None) -> dict:
    """Validate optional Answer Bank metadata fields; never mutates or stores the input."""
    errors: list[str] = []
    if metadata is None:
        return {"valid": True, "errors": []}
    if not isinstance(metadata, dict):
        return {"valid": False, "errors": ["metadata must be an object"]}
    for field in ("question_id", "original_question", "category", "catalog_version"):
        if field in metadata and not (
                isinstance(metadata[field], str) and metadata[field].strip()):
            errors.append(f"metadata.{field} must be a non-empty string")
    if "answer_type" in metadata \
            and metadata.get("answer_type") not in question_catalog_service.SUPPORTED_ANSWER_TYPES:
        errors.append(
            f"metadata.answer_type must be one of: "
            f"{', '.join(question_catalog_service.SUPPORTED_ANSWER_TYPES)}"
        )
    if "sensitivity" in metadata \
            and metadata.get("sensitivity") not in question_catalog_service.SUPPORTED_SENSITIVITIES:
        errors.append(
            f"metadata.sensitivity must be one of: "
            f"{', '.join(question_catalog_service.SUPPORTED_SENSITIVITIES)}"
        )
    if "reuse_policy" in metadata \
            and metadata.get("reuse_policy") not in question_catalog_service.SUPPORTED_REUSE_POLICIES:
        errors.append(
            f"metadata.reuse_policy must be one of: "
            f"{', '.join(question_catalog_service.SUPPORTED_REUSE_POLICIES)}"
        )
    if "source" in metadata and metadata.get("source") not in VALID_SOURCES:
        errors.append(f"metadata.source must be one of: {', '.join(VALID_SOURCES)}")
    if "scope" in metadata and metadata.get("scope") not in VALID_SCOPES:
        errors.append(f"metadata.scope must be one of: {', '.join(VALID_SCOPES)}")
    if "explicit_confirmation_required" in metadata \
            and not isinstance(metadata.get("explicit_confirmation_required"), bool):
        errors.append("metadata.explicit_confirmation_required must be true or false")
    for field in ("confirmed_at", "reviewed_at", "created_at", "updated_at", "approved_at",
                  "reason"):
        if field in metadata and not isinstance(metadata[field], str):
            errors.append(f"metadata.{field} must be a string")
    if "status" in metadata and metadata.get("status") not in VALID_STATUSES:
        errors.append(f"metadata.status must be one of: {', '.join(VALID_STATUSES)}")
    sensitivity = metadata.get("sensitivity")
    reuse_policy = metadata.get("reuse_policy")
    explicit = metadata.get("explicit_confirmation_required")
    if sensitivity in question_catalog_service.SENSITIVE_SENSITIVITIES:
        if reuse_policy != _PER_APPLICATION:
            errors.append(
                f"metadata with sensitivity {sensitivity!r} must use "
                f"reuse_policy {_PER_APPLICATION!r}"
            )
        if explicit is not True:
            errors.append(
                f"metadata with sensitivity {sensitivity!r} must set "
                "explicit_confirmation_required=true"
            )
    if reuse_policy == _PER_APPLICATION and explicit is not True:
        errors.append(
            "metadata with reuse_policy per_application_confirmation must set "
            "explicit_confirmation_required=true"
        )
    if explicit is True and reuse_policy != _PER_APPLICATION:
        errors.append(
            "metadata with explicit_confirmation_required=true must use "
            f"reuse_policy {_PER_APPLICATION!r}"
        )
    if reuse_policy == _REUSABLE and explicit is True:
        errors.append(
            "metadata with reuse_policy reusable_after_approval must not set "
            "explicit_confirmation_required=true"
        )
    if isinstance(catalog_entry, dict):
        if "question_id" in metadata and catalog_entry.get("id") \
                and metadata["question_id"] != catalog_entry.get("id"):
            errors.append("metadata.question_id does not match catalog_entry.id")
        if "category" in metadata and catalog_entry.get("category_id") \
                and metadata["category"] != catalog_entry.get("category_id"):
            errors.append("metadata.category does not match catalog_entry.category_id")
    return {"valid": not errors, "errors": errors}


def _apply_new_metadata(question: str, existing_entry, new_metadata) -> dict:
    entry = copy.deepcopy(existing_entry) if isinstance(existing_entry, dict) else {}
    if isinstance(new_metadata, dict):
        for key, value in new_metadata.items():
            if key in _RESERVED_METADATA_KEYS:
                continue
            entry[key] = copy.deepcopy(value)
    entry.setdefault("original_question", question)
    entry.setdefault("source", SOURCE_MANUAL)
    entry.setdefault("scope", SCOPE_GLOBAL)
    return entry


def _entry(question: str, answer, raw: dict) -> dict:
    metadata = raw.get("metadata") or {}
    meta = metadata.get(question) if isinstance(metadata, dict) else {}
    meta = meta if isinstance(meta, dict) else {}
    status = _effective_status(question, meta)
    reuse_policy = meta.get("reuse_policy")
    if reuse_policy not in question_catalog_service.SUPPORTED_REUSE_POLICIES:
        reuse_policy = _PER_APPLICATION if status == STATUS_RESTRICTED else _REUSABLE
    entry = {
        "question": question,
        "answer": answer,
        "status": status,
        "approved": status == STATUS_APPROVED,
        "needs_confirmation": status != STATUS_APPROVED,
        "restricted": status == STATUS_RESTRICTED,
        "created_at": meta.get("created_at", ""),
        "updated_at": meta.get("updated_at", ""),
        "question_id": meta.get("question_id", ""),
        "original_question": meta.get("original_question", question),
        "category": meta.get("category", ""),
        "answer_type": meta.get("answer_type", ""),
        "sensitivity": meta.get("sensitivity", ""),
        "reuse_policy": reuse_policy,
        "source": meta.get("source", SOURCE_MANUAL),
        "scope": meta.get("scope", SCOPE_GLOBAL),
        "catalog_version": meta.get("catalog_version", ""),
        "confirmed_at": meta.get("confirmed_at", ""),
        "reviewed_at": meta.get("reviewed_at", ""),
        "explicit_confirmation_required": meta.get(
            "explicit_confirmation_required", status == STATUS_RESTRICTED
        ),
    }
    if "structured_value" in meta:
        entry["structured_value"] = copy.deepcopy(meta["structured_value"])
    if meta.get("approved_at"):
        entry["approved_at"] = meta["approved_at"]
    if status == STATUS_RESTRICTED:
        entry["reason"] = privacy.sensitive_reason(question) or meta.get("reason") \
            or _restricted_reason(question, meta)
    return entry


def _entries(raw: dict) -> dict[str, dict]:
    answers = raw.get("answers") or {}
    return {question: _entry(question, answer, raw) for question, answer in answers.items()}


def _write_bank(path: Path, raw: dict) -> None:
    payload = dict(raw)
    payload["version"] = VERSION
    payload["updated_at"] = storage.today()
    payload["answers"] = dict(raw.get("answers") or {})
    metadata = raw.get("metadata")
    if isinstance(metadata, dict) and metadata:
        payload["metadata"] = {k: v for k, v in metadata.items() if k in payload["answers"]}
    else:
        payload.pop("metadata", None)
    storage.write_json(path, payload)


def initialize(path=None, root=None) -> dict:
    """Create an empty Answer Bank only when none exists; never overwrite existing content."""
    resolved = _resolve_path(path, root)
    if resolved.exists():
        raw, error = _read_raw(resolved)
        if error:
            return {"ok": False, "created": False, "path": str(resolved), "error": error}
        return {
            "ok": True,
            "created": False,
            "valid": True,
            "path": str(resolved),
            "answer_count": len(raw["answers"]),
        }
    storage.write_json(resolved, empty_bank())
    return {"ok": True, "created": True, "valid": True, "path": str(resolved),
            "answer_count": 0}


def load_bank(path=None, root=None) -> dict:
    """Return a readable bank snapshot; a missing/corrupt bank reads as empty (never written)."""
    resolved = _resolve_path(path, root)
    raw, error = _read_raw(resolved)
    if error:
        raw = empty_bank()
    return {
        "version": raw.get("version", VERSION),
        "updated_at": raw.get("updated_at", storage.today()),
        "answers": dict(raw["answers"]),
        "metadata": dict(raw.get("metadata") or {}),
        "exists": resolved.is_file(),
    }


def count(path=None, root=None) -> int:
    resolved = _resolve_path(path, root)
    raw, error = _read_raw(resolved)
    return 0 if error else len(raw["answers"])


def add_question(question: str, answer: str, path=None, root=None,
                 *, metadata=None) -> dict:
    """Add or replace a question/answer. New/edited answers always need explicit approval."""
    question = str(question or "").strip()
    answer = str(answer or "").strip()
    if not question or not answer:
        return {"ok": False, "error": "question and answer must not be empty"}
    validation = validate_answer_metadata(metadata, question=question)
    if not validation["valid"]:
        return {"ok": False, "error": "invalid answer metadata: " + "; ".join(validation["errors"])}
    if isinstance(metadata, dict) and metadata.get("scope") == SCOPE_APPLICATION:
        return {"ok": False,
                "error": "application-specific answers must not be stored in the global "
                         "Answer Bank automatically"}
    resolved = _resolve_path(path, root)
    raw, error = _read_raw(resolved)
    if error:
        return {"ok": False, "error": error}
    existing = question in raw["answers"]
    metadata_map = raw.setdefault("metadata", {})
    previous = metadata_map.get(question) if isinstance(metadata_map.get(question), dict) else {}
    entry = _apply_new_metadata(question, previous, metadata)
    status = (STATUS_RESTRICTED if privacy.is_sensitive_question(question)
              or _metadata_requires_restriction(entry) else STATUS_NEEDS_REVIEW)
    entry["status"] = status
    entry["created_at"] = previous.get("created_at") or storage.today()
    entry["updated_at"] = storage.today()
    entry.pop("approved_at", None)
    if existing:
        # Replacing an existing answer invalidates any prior user confirmation/review date.
        entry.pop("confirmed_at", None)
        entry.pop("reviewed_at", None)
    if status == STATUS_RESTRICTED:
        entry["reason"] = _restricted_reason(question, entry)
    else:
        entry.pop("reason", None)
    raw["answers"][question] = answer
    metadata_map[question] = entry
    _write_bank(resolved, raw)
    return {
        "ok": True,
        "question": question,
        "answer": answer,
        "status": status,
        "updated": existing,
        "answer_count": len(raw["answers"]),
        "metadata": copy.deepcopy(entry),
    }


def update_answer(question: str, answer: str, path=None, root=None,
                  *, metadata=None) -> dict:
    """Update an existing answer; it reverts to needs_review/restricted until re-approved."""
    question = str(question or "").strip()
    answer = str(answer or "").strip()
    if not question or not answer:
        return {"ok": False, "error": "question and answer must not be empty"}
    validation = validate_answer_metadata(metadata, question=question)
    if not validation["valid"]:
        return {"ok": False, "error": "invalid answer metadata: " + "; ".join(validation["errors"])}
    resolved = _resolve_path(path, root)
    raw, error = _read_raw(resolved)
    if error:
        return {"ok": False, "error": error}
    if question not in raw["answers"]:
        return {"ok": False, "error": "question not found"}
    metadata_map = raw.setdefault("metadata", {})
    previous = metadata_map.get(question) if isinstance(metadata_map.get(question), dict) else {}
    if isinstance(metadata, dict) and metadata.get("scope") == SCOPE_APPLICATION:
        return {"ok": False,
                "error": "application-specific answers must not be stored in the global "
                         "Answer Bank automatically"}
    entry = _apply_new_metadata(question, previous, metadata)
    status = (STATUS_RESTRICTED if privacy.is_sensitive_question(question)
              or _metadata_requires_restriction(entry) else STATUS_NEEDS_REVIEW)
    entry["status"] = status
    entry["created_at"] = previous.get("created_at") or storage.today()
    entry["updated_at"] = storage.today()
    entry.pop("approved_at", None)
    entry.pop("confirmed_at", None)
    entry.pop("reviewed_at", None)
    if status == STATUS_RESTRICTED:
        entry["reason"] = _restricted_reason(question, entry)
    else:
        entry.pop("reason", None)
    raw["answers"][question] = answer
    metadata_map[question] = entry
    _write_bank(resolved, raw)
    return {"ok": True, "question": question, "answer": answer, "status": status,
            "answer_count": len(raw["answers"]), "metadata": copy.deepcopy(entry)}


def delete_answer(question: str, path=None, root=None) -> dict:
    question = str(question or "").strip()
    resolved = _resolve_path(path, root)
    raw, error = _read_raw(resolved)
    if error:
        return {"ok": False, "error": error}
    if question not in raw["answers"]:
        return {"ok": False, "error": "question not found"}
    del raw["answers"][question]
    metadata_map = raw.get("metadata")
    if isinstance(metadata_map, dict):
        metadata_map.pop(question, None)
    _write_bank(resolved, raw)
    return {"ok": True, "deleted": question, "answer_count": len(raw["answers"])}


def approve_answer(question: str, path=None, root=None) -> dict:
    """Explicitly approve one answer for reuse. Sensitive questions stay restricted."""
    question = str(question or "").strip()
    resolved = _resolve_path(path, root)
    raw, error = _read_raw(resolved)
    if error:
        return {"ok": False, "error": error}
    if question not in raw["answers"]:
        return {"ok": False, "error": "question not found"}
    metadata_map = raw.setdefault("metadata", {})
    previous = metadata_map.get(question) if isinstance(metadata_map.get(question), dict) else {}
    if privacy.is_sensitive_question(question) or _metadata_requires_restriction(previous):
        return {
            "ok": False,
            "question": question,
            "status": STATUS_RESTRICTED,
            "error": "sensitive/legal questions require explicit user confirmation per use "
                     "and cannot be approved for automatic reuse",
        }
    entry = copy.deepcopy(previous) if isinstance(previous, dict) else {}
    entry.setdefault("original_question", question)
    entry.setdefault("source", SOURCE_MANUAL)
    entry.setdefault("scope", SCOPE_GLOBAL)
    entry["status"] = STATUS_APPROVED
    entry["created_at"] = previous.get("created_at") or storage.today()
    entry["updated_at"] = storage.today()
    entry["approved_at"] = storage.today()
    entry["reviewed_at"] = storage.today()
    entry.pop("reason", None)
    metadata_map[question] = entry
    _write_bank(resolved, raw)
    return {"ok": True, "question": question, "status": STATUS_APPROVED,
            "approved_at": entry["approved_at"]}


def revoke_approval(question: str, path=None, root=None) -> dict:
    question = str(question or "").strip()
    resolved = _resolve_path(path, root)
    raw, error = _read_raw(resolved)
    if error:
        return {"ok": False, "error": error}
    if question not in raw["answers"]:
        return {"ok": False, "error": "question not found"}
    metadata_map = raw.setdefault("metadata", {})
    previous = metadata_map.get(question) if isinstance(metadata_map.get(question), dict) else {}
    entry = copy.deepcopy(previous) if isinstance(previous, dict) else {}
    entry.setdefault("original_question", question)
    entry.setdefault("source", SOURCE_MANUAL)
    entry.setdefault("scope", SCOPE_GLOBAL)
    status = (STATUS_RESTRICTED if privacy.is_sensitive_question(question)
              or _metadata_requires_restriction(entry) else STATUS_NEEDS_REVIEW)
    entry["status"] = status
    entry["created_at"] = previous.get("created_at") or storage.today()
    entry["updated_at"] = storage.today()
    entry["reviewed_at"] = storage.today()
    entry.pop("approved_at", None)
    if status == STATUS_RESTRICTED:
        entry["reason"] = _restricted_reason(question, entry)
    else:
        entry.pop("reason", None)
    metadata_map[question] = entry
    _write_bank(resolved, raw)
    return {"ok": True, "question": question, "status": status}


def attach_answer_metadata(question: str, metadata=None, path=None, root=None) -> dict:
    """Merge optional catalog/answer metadata into an existing answer without changing its value.

    Approval status is preserved when still valid; if the merged metadata requires restricted
    handling (sensitive classification/per-application policy), approval is revoked and status
    becomes ``restricted``. Editing the answer value itself must use ``update_answer``.
    """
    question = str(question or "").strip()
    validation = validate_answer_metadata(metadata, question=question)
    if not validation["valid"]:
        return {"ok": False, "error": "invalid answer metadata: " + "; ".join(validation["errors"])}
    if isinstance(metadata, dict) and metadata.get("scope") == SCOPE_APPLICATION:
        return {"ok": False,
                "error": "application-specific answers must not be stored in the global "
                         "Answer Bank automatically"}
    resolved = _resolve_path(path, root)
    raw, error = _read_raw(resolved)
    if error:
        return {"ok": False, "error": error}
    if question not in raw["answers"]:
        return {"ok": False, "error": "question not found"}
    metadata_map = raw.setdefault("metadata", {})
    previous = metadata_map.get(question) if isinstance(metadata_map.get(question), dict) else {}
    entry = _apply_new_metadata(question, previous, metadata)
    status = _effective_status(question, entry)
    if status not in VALID_STATUSES:
        status = STATUS_NEEDS_REVIEW
    entry["status"] = status
    entry["created_at"] = previous.get("created_at") or storage.today()
    entry["updated_at"] = storage.today()
    if status == STATUS_RESTRICTED:
        entry["reason"] = _restricted_reason(question, entry)
        entry.pop("approved_at", None)
    else:
        entry.pop("reason", None)
        if status != STATUS_APPROVED:
            entry.pop("approved_at", None)
    metadata_map[question] = entry
    _write_bank(resolved, raw)
    return {"ok": True, "question": question, "status": status,
            "metadata": copy.deepcopy(entry)}


def list_answers(path=None, root=None, status: str | None = None,
                 include_answers: bool = True) -> list[dict]:
    resolved = _resolve_path(path, root)
    raw, error = _read_raw(resolved)
    if error:
        return []
    entries = sorted(_entries(raw).values(), key=lambda item: item["question"].lower())
    if status:
        entries = [entry for entry in entries if entry["status"] == status]
    if not include_answers:
        for entry in entries:
            entry.pop("answer", None)
    return entries


def find_similar(question: str, limit: int = 3, path=None, root=None,
                 approved_only: bool = False) -> list[dict]:
    """Top matching answers with the existing scoring behavior plus approval metadata."""
    resolved = _resolve_path(path, root)
    raw, error = _read_raw(resolved)
    if error:
        return []
    entries = _entries(raw)
    ranked = sorted(
        (
            {"question": key, "answer": value["answer"], "score": round(score(question, key), 2),
             **{k: v for k, v in value.items() if k not in ("question", "answer")}}
            for key, value in entries.items()
            if not approved_only or value["status"] == STATUS_APPROVED
        ),
        key=lambda item: (-item["score"], item["question"]),
    )
    return [item for item in ranked[:limit] if item["score"] > 0]


def retrieve_approved_answers(question: str, limit: int = 3, path=None, root=None) -> list[dict]:
    """Answers explicitly approved for automatic reuse; never needs_review or restricted."""
    return find_similar(question, limit=limit, path=path, root=root, approved_only=True)


def answer_for_application(question: str, limit: int = 3, path=None, root=None) -> dict:
    """Application-fill lookup: return an approved answer or ask the user to confirm one."""
    approved = retrieve_approved_answers(question, limit=limit, path=path, root=root)
    if approved:
        return {
            "question": question,
            "approved": True,
            "requires_confirmation": False,
            "answer": approved[0]["answer"],
            "match": approved[0],
            "approved_matches": approved,
        }
    candidates = find_similar(question, limit=limit, path=path, root=root)
    return {
        "question": question,
        "approved": False,
        "requires_confirmation": True,
        "answer": None,
        "approved_matches": [],
        "pending_candidates": candidates,
        "next_step": "ask the user for an answer, save it with add_question, and approve it "
                     "with approve_answer before automatic reuse",
    }


def confirm_new_answer(question: str, answer: str, approve: bool = False,
                       path=None, root=None, *, metadata=None) -> dict:
    """Save a user-provided answer; approval requires explicit approve=True action."""
    added = add_question(question, answer, path=path, root=root, metadata=metadata)
    if not added.get("ok"):
        return added
    metadata_entry = metadata if isinstance(metadata, dict) else {}
    if approve and not privacy.is_sensitive_question(question) \
            and not _metadata_requires_restriction(metadata_entry):
        approval = approve_answer(question, path=path, root=root)
        if not approval.get("ok"):
            return {**added, "approved": False, "approval_error": approval.get("error")}
        return {**added, "status": STATUS_APPROVED, "approved": True,
                "approved_at": approval.get("approved_at")}
    return {**added, "approved": added.get("status") == STATUS_APPROVED}


def needs_review_questions(path=None, root=None) -> list[dict]:
    resolved = _resolve_path(path, root)
    raw, error = _read_raw(resolved)
    if error:
        return []
    out = []
    for entry in sorted(_entries(raw).values(), key=lambda item: item["question"].lower()):
        if entry["status"] != STATUS_APPROVED:
            out.append({
                "question": entry["question"],
                "status": entry["status"],
                "reason": entry.get("reason")
                or ("needs explicit review" if entry["status"] == STATUS_NEEDS_REVIEW
                    else "sensitive question"),
            })
    return out


def summary(path=None, root=None) -> dict:
    """Safe readiness summary: counts only, never question text or answer values."""
    resolved = _resolve_path(path, root)
    if not resolved.exists():
        return {"status": "Missing", "path": str(resolved), "exists": False, "valid": False,
                "answer_count": 0, "approved_count": 0, "needs_review_count": 0,
                "restricted_count": 0, "message": setup_guidance(resolved)}
    raw, error = _read_raw(resolved)
    if error:
        return {"status": "Invalid", "path": str(resolved), "exists": True, "valid": False,
                "answer_count": 0, "approved_count": 0, "needs_review_count": 0,
                "restricted_count": 0, "error": error}
    entries = _entries(raw)
    counts = {status: 0 for status in VALID_STATUSES}
    for entry in entries.values():
        counts[entry["status"]] += 1
    return {
        "status": "Ready",
        "path": str(resolved),
        "exists": True,
        "valid": True,
        "answer_count": len(entries),
        "approved_count": counts[STATUS_APPROVED],
        "needs_review_count": counts[STATUS_NEEDS_REVIEW],
        "restricted_count": counts[STATUS_RESTRICTED],
    }
