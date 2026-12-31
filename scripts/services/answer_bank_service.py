"""Answer Bank backend service with backward-compatible approval metadata.

The canonical Answer Bank is the user-edited text file
``my_profile/secrets/answer_bank.txt`` (ID/Q/A/Confirm entries; "Confirm each
application: no" means globally approved for reuse, "yes" means confirm per
application). Legacy JSON banks ``{"version": 1, "answers": {q: a}}`` remain
readable when addressed by an explicit ``.json`` path.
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
import json
from datetime import datetime, timezone
import re
import sys
from pathlib import Path

_RUNTIME = Path(__file__).resolve().parents[1] / "runtime"
if str(_RUNTIME) not in sys.path:
    sys.path.insert(0, str(_RUNTIME))

import profile_paths  # noqa: E402
from . import answer_approval_service as approval  # noqa: E402
from . import answer_match_service  # noqa: E402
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
    "needs_confirmation", "restricted", "approval_dependency", "approval",
    "approval_fingerprint", "approval_version", "binding_fingerprint",
    "answer_fingerprint", "question_fingerprint", "source_fingerprint",
    "scope_fingerprint", "policy_fingerprint", "approval_source",
}
_SENSITIVITY_RANK = {
    "none": 0,
    "personal_contact": 1,
    "preference": 1,
    "professional_background": 1,
    "compensation": 2,
    "work_authorization": 2,
    "legal": 2,
    "voluntary_demographic": 2,
}

STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "do", "does", "for", "from", "have", "how",
    "i", "if", "in", "is", "it", "of", "on", "or", "please", "the", "this", "to", "was", "we",
    "what", "when", "where", "which", "who", "why", "will", "with", "you", "your",
}


def _resolve_path(path=None, root=None) -> Path:
    return Path(path) if path is not None else profile_paths.answers_path(root)


def _effective_root(root, resolved: Path):
    """Use an explicit root, or infer the profile root from a standard bank path."""
    if root is not None:
        return root
    try:
        bank = Path(resolved)
        if (bank.name == "answers-bank.json"
                and bank.parent.name == "answers"
                and bank.parent.parent.name == "career"):
            return bank.parents[2]
        if bank.name == "answer_bank.txt" and bank.parent.name == "secrets":
            return bank.parents[1]
    except (OSError, ValueError, IndexError):
        pass
    return root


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


def _parse_answer_bank_txt(text: str):
    """Parse the user-edited Answer Bank text format.

    Returns (header_lines, sections, entries) where sections is a list of
    (title, [entry, ...]) and each entry is
    {"id", "question", "answer_raw", "confirm"}.
    """
    header_lines = []
    sections = []
    current = None
    entry = None

    def flush():
        nonlocal entry
        if entry is not None and current is not None:
            current[1].append(entry)
        entry = None

    for raw_line in str(text or "").splitlines():
        stripped = raw_line.strip()
        match = re.match(r"^==\s*(.*?)\s*==$", stripped)
        if match:
            flush()
            current = (match.group(1).strip(), [])
            sections.append(current)
            continue
        if current is None:
            header_lines.append(raw_line)
            continue
        if stripped.startswith("ID:"):
            flush()
            entry = {"id": stripped[3:].strip(), "question": "",
                     "answer_raw": "", "confirm": "yes"}
            continue
        if entry is None:
            continue
        if stripped.startswith("Q:"):
            entry["question"] = stripped[2:].strip()
        elif stripped.startswith("A:"):
            entry["answer_raw"] = stripped[2:].strip()
        elif stripped.lower().startswith("confirm each application:"):
            entry["confirm"] = stripped.split(":", 1)[1].strip().lower()
    flush()
    entries = [e for _t, items in sections for e in items if e.get("question")]
    return header_lines, sections, entries


def _txt_answer_value(raw_value: str):
    text = str(raw_value or "").strip()
    if not text:
        return ""
    try:
        return json.loads(text)
    except (ValueError, TypeError):
        return text


def _txt_confirm_no_meta(question: str, answer, base_meta: dict) -> dict:
    """Synthesize the same content-bound approval approve_answer() creates."""
    meta = dict(base_meta)
    try:
        policy = _resolve_policy(question, meta)
        matched = policy.get("catalog_question") if isinstance(
            policy.get("catalog_question"), dict) else None
        if isinstance(matched, dict) and matched.get("conditional_on"):
            return meta  # conditional answers are never synthesized approved
        if isinstance(matched, dict):
            meta["category"] = matched.get("category_id", meta.get("category", ""))
            meta["answer_type"] = matched.get("answer_type", meta.get("answer_type", ""))
            meta["sensitivity"] = matched.get("sensitivity", meta.get("sensitivity", ""))
            meta["reuse_policy"] = matched.get(
                "reuse_policy", meta.get("reuse_policy", _REUSABLE))
            meta["explicit_confirmation_required"] = bool(
                matched.get("explicit_confirmation_required"))
            meta["catalog_version"] = (
                policy.get("catalog_version") or meta.get("catalog_version", ""))
        elif _authoritative_restriction_reason(question, meta):
            # Mirror approve_answer: sensitive unlinked questions stay
            # per-application even when explicitly approved.
            if meta.get("reuse_policy") not in (
                    question_catalog_service.SUPPORTED_REUSE_POLICIES):
                meta["reuse_policy"] = _PER_APPLICATION
            if not isinstance(meta.get("explicit_confirmation_required"), bool):
                meta["explicit_confirmation_required"] = True
        context = _approval_context(question, answer, meta, policy=policy)
        # Deterministic synthesis: empty timestamps make approval_id a pure
        # function of the content fingerprint, stable across repeated loads
        # of the same txt file (the txt Confirm=no flag is the approval).
        record = approval.build_approval(
            **context["bind_kwargs"],
            question_id=context["question_id"],
            sensitivity=context["sensitivity"],
            reuse_policy=context["reuse_policy"],
            approved_at="",
            approved_at_iso="",
        )
        meta["status"] = STATUS_APPROVED
        meta["approval"] = record
        meta["approved_at"] = storage.today()
        meta["question_id"] = context["question_id"] or meta.get("question_id", "")
        meta["reuse_policy"] = context["reuse_policy"]
        meta["sensitivity"] = context["sensitivity"]
        return meta
    except Exception:
        return meta


def _raw_from_answer_bank_txt(text: str) -> dict:
    _header, sections, _entries = _parse_answer_bank_txt(text)
    raw = {"version": VERSION, "updated_at": storage.today(),
           "answers": {}, "metadata": {}}
    try:
        catalog_ids = {str(q.get("id") or "")
                       for q in question_catalog_service.list_questions()}
    except Exception:
        catalog_ids = None
    for title, items in sections:
        for e in items:
            question = e.get("question") or ""
            if not question:
                continue
            answer = _txt_answer_value(e.get("answer_raw", ""))
            raw["answers"][question] = answer
            # Only catalog-known IDs bind as question_id; invented/file-local
            # IDs stay serialization labels only (preserved by the writer's
            # order map) and must not masquerade as catalog identities.
            entry_id = e.get("id", "")
            if catalog_ids is not None and entry_id not in catalog_ids:
                entry_id = ""
            meta = {
                "question_id": entry_id,
                "category": title,
                "original_question": question,
                "source": SOURCE_MANUAL,
                "scope": SCOPE_GLOBAL,
            }
            if str(e.get("confirm", "yes")).strip().lower() == "no":
                meta = _txt_confirm_no_meta(question, answer, meta)
            raw["metadata"][question] = meta
    return raw


_DEFAULT_TXT_HEADER = """ANSWER BANK

AGENT RULES
- Match on meaning, then check that the form's wording and options fit the stored answer exactly. Watch for negations, 'now' vs 'future', and country.
- Never guess or infer. If no entry or option fits, ask the user, then save the new answer.
- confirm_each_application=true: confirm with the user for this application before using.
- Use demographics only in the matching voluntary self-identification fields, never in resumes or cover letters."""


def _serialize_answer_bank_txt(raw: dict, existing_text: str = "") -> str:
    # Legacy JSON content at the txt path (compatibility bridge) carries no
    # txt header/order to preserve.
    if str(existing_text or "").lstrip("﻿ \t\r\n").startswith("{"):
        existing_text = ""
    header_lines, old_sections, _old = _parse_answer_bank_txt(existing_text)
    old_order = {}
    section_order = []
    for title, items in old_sections:
        if title not in section_order:
            section_order.append(title)
        for e in items:
            if e.get("question"):
                old_order[e["question"]] = (title, e.get("id", ""))
    answers = raw.get("answers") or {}
    metadata = raw.get("metadata") or {}

    def _meta(q):
        m = metadata.get(q)
        return m if isinstance(m, dict) else {}

    def _section_for(q):
        if q in old_order:
            return old_order[q][0]
        cat = str(_meta(q).get("category") or "").strip()
        if cat:
            return cat.upper()
        qid = str(_meta(q).get("question_id") or "")
        if "." in qid:
            return qid.split(".", 1)[0].replace("_", " ").upper()
        return "GENERAL"

    def _id_for(q):
        if q in old_order and old_order[q][1]:
            return old_order[q][1]
        qid = str(_meta(q).get("question_id") or "").strip()
        if qid:
            return qid
        try:
            policy = _resolve_policy(q, _meta(q))
            matched = policy.get("catalog_question")
            if isinstance(matched, dict) and matched.get("id"):
                return str(matched["id"])
        except Exception:
            pass
        slug = re.sub(r"[^a-z0-9]+", "_", q.lower()).strip("_")[:48].strip("_")
        return f"other.{slug or 'question'}"

    ordered = []
    seen = set()
    for _title, items in old_sections:
        for e in items:
            q = e.get("question")
            if q in answers and q not in seen:
                seen.add(q)
                ordered.append(q)
    for q in answers:
        if q not in seen:
            seen.add(q)
            ordered.append(q)
    groups = {}
    for q in ordered:
        if answers.get(q) is None:
            continue
        section = _section_for(q)
        if section not in section_order:
            section_order.append(section)
        groups.setdefault(section, []).append(q)

    header = "\n".join(header_lines).strip("\n")
    if not header.strip():
        header = _DEFAULT_TXT_HEADER
    lines = [header, ""]
    for title in section_order:
        questions = groups.get(title) or []
        if not questions:
            continue
        lines.append(f"== {title} ==")
        lines.append("")
        for q in questions:
            valid = _approval_state(q, answers[q], _meta(q)).get("valid") is True
            lines.append(f"ID: {_id_for(q)}")
            lines.append(f"Q: {q}")
            lines.append(f"A: {json.dumps(answers[q], ensure_ascii=False)}")
            lines.append(f"Confirm each application: {'no' if valid else 'yes'}")
            lines.append("")
    return "\n".join(lines)


def _read_raw(path: Path):
    """Return (raw, error). Missing file -> empty bank; malformed file -> error, never rewritten."""
    if not path.is_file():
        return empty_bank(), None
    if path.suffix.lower() == ".txt":
        try:
            text = path.read_text(encoding="utf-8-sig")
        except OSError:
            return None, f"answers bank at {path} is unreadable; left untouched"
        # Compatibility bridge: legacy JSON content stored at the txt path
        # still parses (next write converts it to the txt format).
        if text.lstrip("﻿ \t\r\n").startswith("{"):
            try:
                parsed = json.loads(text)
            except (ValueError, TypeError):
                parsed = None
            if isinstance(parsed, dict) and isinstance(parsed.get("answers"), dict):
                normalized = dict(parsed)
                normalized["version"] = parsed.get("version", VERSION)
                normalized["updated_at"] = parsed.get("updated_at", storage.today())
                normalized["answers"] = dict(parsed["answers"])
                metadata = parsed.get("metadata")
                normalized["metadata"] = dict(metadata) if isinstance(metadata, dict) else {}
                return normalized, None
        raw = _raw_from_answer_bank_txt(text)
        if not raw["answers"] and text.strip() and "ANSWER BANK" not in text.upper():
            return None, f"answers bank at {path} is unreadable; left untouched"
        return raw, None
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


def _resolve_policy(question: str, metadata_entry=None) -> dict:
    metadata_qid = metadata_entry.get("question_id") if isinstance(metadata_entry, dict) else None
    try:
        return question_catalog_service.resolve_answer_policy(
            question, metadata_question_id=metadata_qid
        )
    except Exception:
        return {
            "catalog_question": None,
            "question_id": "",
            "catalog_version": "",
            "requires_restriction": True,
            "reason": "catalog policy unavailable",
        }


def _metadata_requires_restriction(metadata_entry) -> bool:
    """True when optional catalog/metadata policy requires restricted per-use handling."""
    if not isinstance(metadata_entry, dict):
        return False
    if metadata_entry.get("sensitivity") in question_catalog_service.SENSITIVE_SENSITIVITIES:
        return True
    if metadata_entry.get("reuse_policy") == _PER_APPLICATION:
        return True
    return metadata_entry.get("explicit_confirmation_required") is True


def _authoritative_restriction_reason(question: str, metadata_entry=None) -> str:
    """Return restriction reason from privacy, authoritative catalog, or stored metadata."""
    reason = privacy.sensitive_reason(question)
    if reason:
        return reason
    if isinstance(metadata_entry, dict):
        sensitivity = metadata_entry.get("sensitivity")
        if sensitivity in question_catalog_service.SENSITIVE_SENSITIVITIES:
            return f"restricted: sensitivity classification '{sensitivity}'"
        if metadata_entry.get("reuse_policy") == _PER_APPLICATION:
            return "restricted: requires explicit confirmation per application"
        if metadata_entry.get("explicit_confirmation_required") is True:
            return "restricted: explicit confirmation required"
    policy = _resolve_policy(question, metadata_entry)
    if policy.get("requires_restriction"):
        return "restricted: catalog " + str(policy.get("reason") or "requires confirmation")
    return ""


def _effective_status(question: str, metadata_entry) -> str:
    if _authoritative_restriction_reason(question, metadata_entry):
        return STATUS_RESTRICTED
    if isinstance(metadata_entry, dict):
        status = metadata_entry.get("status")
        if status in VALID_STATUSES:
            return status
    return STATUS_NEEDS_REVIEW


def _restricted_reason(question: str, metadata_entry) -> str:
    reason = _authoritative_restriction_reason(question, metadata_entry)
    return reason or "sensitive question"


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


def _approved_timestamp() -> tuple[str, str]:
    now = datetime.now(timezone.utc)
    return storage.today(), now.isoformat(timespec="seconds")


def _approval_context(question: str, answer, metadata, *, policy=None) -> dict:
    """Build current binding inputs for approval creation and validation."""
    meta = metadata if isinstance(metadata, dict) else {}
    resolved = policy if isinstance(policy, dict) else _resolve_policy(question, meta)
    matched = resolved.get("catalog_question") if isinstance(
        resolved.get("catalog_question"), dict
    ) else None
    catalog_version = str(
        resolved.get("catalog_version") if matched else meta.get("catalog_version") or ""
    )
    raw_status = meta.get("status")
    effective_meta = copy.deepcopy(meta)
    effective_meta.setdefault("original_question", str(question or ""))
    effective_meta.setdefault("question_id", str((matched or {}).get("id") or ""))
    effective_meta.setdefault("category", str((matched or {}).get("category_id") or ""))
    effective_meta.setdefault("answer_type", str((matched or {}).get("answer_type") or ""))
    effective_meta.setdefault("sensitivity", str((matched or {}).get("sensitivity") or ""))
    effective_meta.setdefault(
        "reuse_policy",
        str((matched or {}).get("reuse_policy") or (
            _PER_APPLICATION if raw_status == STATUS_RESTRICTED else _REUSABLE
        )),
    )
    effective_meta.setdefault(
        "explicit_confirmation_required",
        bool((matched or {}).get("explicit_confirmation_required")
             if matched else raw_status == STATUS_RESTRICTED),
    )
    effective_meta.setdefault("source", SOURCE_MANUAL)
    effective_meta.setdefault("scope", SCOPE_GLOBAL)
    effective_meta.setdefault("catalog_version", catalog_version)
    source = str(effective_meta.get("source") or SOURCE_MANUAL)
    scope = str(effective_meta.get("scope") or SCOPE_GLOBAL)
    conditional_dependency = effective_meta.get("approval_dependency") if isinstance(
        effective_meta.get("approval_dependency"), dict
    ) else None
    source_identity = {
        "source_type": "global_answer_bank",
        "source_id": str(question or ""),
        "source": source,
        "question_id": str((matched or {}).get("id") or effective_meta.get("question_id") or ""),
    }
    kwargs = {
        "answer": answer,
        "answer_type": str((matched or {}).get("answer_type") or effective_meta.get("answer_type") or ""),
        "question_text": question,
        "metadata": effective_meta,
        "catalog_question": matched,
        "catalog_version": catalog_version,
        "conditional_dependency": conditional_dependency,
        "source_identity": source_identity,
        "scope": scope,
        "application_key": None,
        "policy_restriction_reason": _authoritative_restriction_reason(question, effective_meta),
    }
    if "structured_value" in meta:
        kwargs["structured_value"] = copy.deepcopy(meta["structured_value"])
    return {
        "bind_kwargs": kwargs,
        "policy": resolved,
        "catalog_question": matched,
        "question_id": source_identity["question_id"],
        "sensitivity": str(
            (matched or {}).get("sensitivity") or effective_meta.get("sensitivity") or ""
        ),
        "reuse_policy": str(
            (matched or {}).get("reuse_policy") or effective_meta.get("reuse_policy") or _REUSABLE
        ),
    }


def _approval_state(question: str, answer, meta: dict, *, policy=None) -> dict:
    context = _approval_context(question, answer, meta, policy=policy)
    raw_status = meta.get("status") if isinstance(meta, dict) else None
    record = meta.get("approval") if isinstance(meta, dict) else None
    if isinstance(record, dict):
        result = approval.validate_approval(record, **context["bind_kwargs"])
    else:
        result = {
            "valid": False,
            "code": ("legacy_approval_unbound" if raw_status == STATUS_APPROVED
                     else "not_approved"),
            "reason": (
                "legacy approval metadata lacks content-bound fingerprint binding; "
                "explicit approval required"
                if raw_status == STATUS_APPROVED else "explicit user approval required"
            ),
            "approval_fingerprint": "",
            "approval_version": None,
        }
    if raw_status != STATUS_APPROVED and result.get("valid"):
        result = {
            **result,
            "valid": False,
            "code": "not_approved",
            "reason": "approval status is not approved",
        }
    result["approval"] = copy.deepcopy(record) if isinstance(record, dict) else None
    result["context"] = context
    return result


def _apply_new_metadata(question: str, existing_entry, new_metadata) -> dict:
    entry = copy.deepcopy(existing_entry) if isinstance(existing_entry, dict) else {}
    existing_restricted = _metadata_requires_restriction(entry) or (
        isinstance(existing_entry, dict) and existing_entry.get("status") == STATUS_RESTRICTED
    )
    existing_sensitivity = existing_entry.get("sensitivity") if isinstance(
        existing_entry, dict
    ) else None
    existing_reuse_policy = existing_entry.get("reuse_policy") if isinstance(
        existing_entry, dict
    ) else None
    existing_explicit = existing_entry.get("explicit_confirmation_required") if isinstance(
        existing_entry, dict
    ) else None
    if isinstance(new_metadata, dict):
        for key, value in new_metadata.items():
            if key in _RESERVED_METADATA_KEYS:
                continue
            entry[key] = copy.deepcopy(value)
    # Metadata updates are monotonic: an existing sensitivity classification or restricted
    # policy cannot be weakened by caller-supplied metadata.
    if existing_sensitivity in _SENSITIVITY_RANK:
        if _SENSITIVITY_RANK.get(entry.get("sensitivity"), 0) < _SENSITIVITY_RANK[
                existing_sensitivity
        ]:
            entry["sensitivity"] = existing_sensitivity
    if existing_reuse_policy == _PER_APPLICATION \
            and entry.get("reuse_policy") != _PER_APPLICATION:
        entry["reuse_policy"] = _PER_APPLICATION
    if existing_explicit is True and entry.get("explicit_confirmation_required") is not True:
        entry["explicit_confirmation_required"] = True
    if existing_restricted and not _metadata_requires_restriction(entry):
        for field in ("sensitivity", "reuse_policy", "explicit_confirmation_required"):
            if field in existing_entry:
                entry[field] = copy.deepcopy(existing_entry[field])
        if not _metadata_requires_restriction(entry):
            entry["reuse_policy"] = _PER_APPLICATION
            entry["explicit_confirmation_required"] = True
    policy = _resolve_policy(question, entry)
    matched = policy.get("catalog_question")
    if policy.get("requires_restriction") and isinstance(matched, dict):
        entry["question_id"] = matched.get("id", entry.get("question_id", ""))
        entry["category"] = matched.get("category_id", entry.get("category", ""))
        entry["answer_type"] = matched.get("answer_type", entry.get("answer_type", ""))
        entry["sensitivity"] = matched.get("sensitivity", entry.get("sensitivity", ""))
        entry["reuse_policy"] = matched.get("reuse_policy", entry.get("reuse_policy", ""))
        entry["explicit_confirmation_required"] = bool(
            matched.get("explicit_confirmation_required")
        )
    entry.setdefault("original_question", question)
    entry.setdefault("source", SOURCE_MANUAL)
    entry.setdefault("scope", SCOPE_GLOBAL)
    return entry


def _entry(question: str, answer, raw: dict) -> dict:
    metadata = raw.get("metadata") or {}
    meta = metadata.get(question) if isinstance(metadata, dict) else {}
    meta = meta if isinstance(meta, dict) else {}
    policy = _resolve_policy(question, meta)
    matched = policy.get("catalog_question") if isinstance(
        policy.get("catalog_question"), dict
    ) else None
    raw_status = meta.get("status")
    restriction_reason = _authoritative_restriction_reason(question, meta)
    approval_state = _approval_state(question, answer, meta, policy=policy)
    approval_valid = bool(
        raw_status == STATUS_APPROVED and approval_state.get("valid") is True
    )
    if approval_valid:
        status = STATUS_APPROVED
    elif raw_status == STATUS_RESTRICTED or restriction_reason:
        status = STATUS_RESTRICTED
    else:
        status = STATUS_NEEDS_REVIEW
    reuse_policy = meta.get("reuse_policy")
    if reuse_policy not in question_catalog_service.SUPPORTED_REUSE_POLICIES:
        reuse_policy = _PER_APPLICATION if status == STATUS_RESTRICTED else _REUSABLE
    entry = {
        "question": question,
        "answer": answer,
        "status": status,
        "approved": approval_valid,
        "approval_valid": approval_valid,
        "approval_status": (
            "approved" if approval_valid
            else ("invalidated" if isinstance(meta.get("approval"), dict)
                  or raw_status == STATUS_APPROVED else "not_approved")
        ),
        "approval_code": (
            "approved" if approval_valid else str(approval_state.get("code") or "")
        ),
        "approval_invalid_reason": (
            "" if approval_valid else str(approval_state.get("reason") or "")
        ),
        "approval_fingerprint": (
            str(approval_state.get("approval_fingerprint") or "") if approval_valid else ""
        ),
        "approval_version": approval_state.get("approval_version"),
        "approval_id": (
            str(approval_state.get("approval_id") or "") if approval_valid else ""
        ),
        "approval": copy.deepcopy(approval_state.get("approval")),
        "reusable": approval_valid,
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
    if policy.get("requires_restriction") and isinstance(matched, dict):
        reuse_policy = matched.get("reuse_policy", _PER_APPLICATION)
        entry["sensitivity"] = matched.get("sensitivity", entry.get("sensitivity", ""))
        entry["reuse_policy"] = reuse_policy
        entry["explicit_confirmation_required"] = bool(
            matched.get("explicit_confirmation_required")
        )
        if not entry.get("question_id"):
            entry["question_id"] = matched.get("id", "")
    if "structured_value" in meta:
        entry["structured_value"] = copy.deepcopy(meta["structured_value"])
    if "approval_dependency" in meta:
        entry["approval_dependency"] = copy.deepcopy(meta["approval_dependency"])
    if meta.get("approved_at"):
        entry["approved_at"] = meta["approved_at"]
    if approval_valid:
        entry.pop("reason", None)
    elif raw_status == STATUS_APPROVED:
        entry["reason"] = str(
            approval_state.get("reason")
            or "explicit user approval required"
        )
    elif status == STATUS_RESTRICTED:
        entry["reason"] = privacy.sensitive_reason(question) or meta.get("reason") \
            or _restricted_reason(question, meta)
    return entry


def _entries(raw: dict) -> dict[str, dict]:
    answers = raw.get("answers") or {}
    return {question: _entry(question, answer, raw) for question, answer in answers.items()}


def _write_bank(path: Path, raw: dict) -> None:
    resolved = Path(path)
    if resolved.suffix.lower() == ".txt":
        import os
        import tempfile
        existing = ""
        try:
            existing = resolved.read_text(encoding="utf-8-sig") if resolved.is_file() else ""
        except Exception:
            existing = ""
        text = _serialize_answer_bank_txt(raw, existing)
        resolved.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=str(resolved.parent),
                                   prefix=f".{resolved.name}.", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(text)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, resolved)
        finally:
            try:
                os.unlink(tmp)
            except OSError:
                pass
        return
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


def _notify_questionnaire_conditions(root=None) -> dict:
    """Run conditional-approval invalidation without swallowing failures."""
    from . import questionnaire_service
    return questionnaire_service.invalidate_unavailable_conditional_answers(root=root)


def _reconcile_conditional_approvals_locked(root, resolved: Path, raw: dict,
                                            old_raw: dict):
    """Atomically revoke stale conditional approvals before releasing the bank lock."""
    metadata = raw.get("metadata") or {}
    if not any(
        isinstance(entry, dict) and entry.get("status") == STATUS_APPROVED
        for entry in metadata.values()
    ):
        return True, None
    effective_root = _effective_root(root, resolved)
    try:
        from . import questionnaire_service
        revocations = questionnaire_service.conditional_approval_revocations(
            root=effective_root
        )
    except Exception as error:
        if old_raw is not None:
            _write_bank(resolved, old_raw)
        return False, {"ok": False, "code": "conditional_invalidation_failed",
                       "error": str(error)}
    if not isinstance(revocations, dict) or revocations.get("ok") is False:
        if old_raw is not None:
            _write_bank(resolved, old_raw)
        return False, {
            "ok": False,
            "code": "conditional_invalidation_failed",
            "error": str((revocations or {}).get("error")
                         if isinstance(revocations, dict) else "invalid result"),
        }
    keys = revocations.get("keys") or []
    if not keys:
        return True, None
    reasons = revocations.get("reasons") or {}
    metadata_map = raw.setdefault("metadata", {})
    for key in keys:
        entry = metadata_map.get(key)
        if not isinstance(entry, dict):
            continue
        status = (STATUS_RESTRICTED if _authoritative_restriction_reason(key, entry)
                  else STATUS_NEEDS_REVIEW)
        entry["status"] = status
        entry["updated_at"] = storage.today()
        entry["reviewed_at"] = storage.today()
        entry.pop("approved_at", None)
        entry.pop("approval_dependency", None)
        if status == STATUS_RESTRICTED:
            entry["reason"] = _restricted_reason(key, entry)
        else:
            entry["reason"] = str(
                reasons.get(key)
                or "conditional prerequisite or approval dependency changed; "
                   "renewed approval required"
            )
    _write_bank(resolved, raw)
    return True, None


def initialize(path=None, root=None) -> dict:
    """Create an empty Answer Bank only when none exists; never overwrite existing content."""
    resolved = _resolve_path(path, root)
    try:
        with storage.file_lock(resolved):
            if resolved.exists():
                raw, error = _read_raw(resolved)
                if error:
                    return {"ok": False, "created": False, "path": str(resolved),
                            "error": error}
                return {
                    "ok": True,
                    "created": False,
                    "valid": True,
                    "path": str(resolved),
                    "answer_count": len(raw["answers"]),
                }
            _write_bank(resolved, empty_bank())
            return {"ok": True, "created": True, "valid": True, "path": str(resolved),
                    "answer_count": 0}
    except storage.LockTimeoutError as error:
        return {"ok": False, "created": False, "path": str(resolved),
                "code": "lock_timeout", "error": str(error)}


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


def has_approved_answers(path=None, root=None) -> bool:
    """Quick check whether the bank stores any approved entry (raw metadata status)."""
    resolved = _resolve_path(path, root)
    raw, error = _read_raw(resolved)
    if error:
        return False
    metadata = raw.get("metadata") or {}
    return any(
        isinstance(entry, dict) and entry.get("status") == STATUS_APPROVED
        for entry in metadata.values()
    )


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
    try:
        with storage.file_lock(resolved):
            raw, error = _read_raw(resolved)
            if error:
                return {"ok": False, "error": error}
            old_raw = copy.deepcopy(raw)
            existing = question in raw["answers"]
            metadata_map = raw.setdefault("metadata", {})
            previous = metadata_map.get(question) if isinstance(
                metadata_map.get(question), dict
            ) else {}
            entry = _apply_new_metadata(question, previous, metadata)
            status = (STATUS_RESTRICTED
                      if _authoritative_restriction_reason(question, entry)
                      else STATUS_NEEDS_REVIEW)
            entry["status"] = status
            entry["created_at"] = previous.get("created_at") or storage.today()
            entry["updated_at"] = storage.today()
            entry.pop("approved_at", None)
            entry.pop("approval_dependency", None)
            entry.pop("approval", None)
            if existing:
                # Replacing an existing answer invalidates any prior review/confirmation date
                # unless the new metadata supplies a fresh confirmation for this write.
                if not (isinstance(metadata, dict) and metadata.get("confirmed_at")):
                    entry.pop("confirmed_at", None)
                entry.pop("reviewed_at", None)
            if status == STATUS_RESTRICTED:
                entry["reason"] = _restricted_reason(question, entry)
            else:
                entry.pop("reason", None)
            raw["answers"][question] = answer
            metadata_map[question] = entry
            _write_bank(resolved, raw)
            reconciled, reconcile_error = _reconcile_conditional_approvals_locked(
                root, resolved, raw, old_raw
            )
            if not reconciled:
                return reconcile_error
            result = {
                "ok": True,
                "question": question,
                "answer": answer,
                "status": status,
                "updated": existing,
                "answer_count": len(raw["answers"]),
                "metadata": copy.deepcopy(entry),
            }
    except storage.LockTimeoutError as error:
        return {"ok": False, "code": "lock_timeout", "error": str(error)}
    return result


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
    try:
        with storage.file_lock(resolved):
            raw, error = _read_raw(resolved)
            if error:
                return {"ok": False, "error": error}
            if question not in raw["answers"]:
                return {"ok": False, "error": "question not found"}
            old_raw = copy.deepcopy(raw)
            metadata_map = raw.setdefault("metadata", {})
            previous = metadata_map.get(question) if isinstance(
                metadata_map.get(question), dict
            ) else {}
            if isinstance(metadata, dict) and metadata.get("scope") == SCOPE_APPLICATION:
                return {"ok": False,
                        "error": "application-specific answers must not be stored in the global "
                                 "Answer Bank automatically"}
            entry = _apply_new_metadata(question, previous, metadata)
            status = (STATUS_RESTRICTED
                      if _authoritative_restriction_reason(question, entry)
                      else STATUS_NEEDS_REVIEW)
            entry["status"] = status
            entry["created_at"] = previous.get("created_at") or storage.today()
            entry["updated_at"] = storage.today()
            entry.pop("approved_at", None)
            entry.pop("approval_dependency", None)
            entry.pop("approval", None)
            if not (isinstance(metadata, dict) and metadata.get("confirmed_at")):
                entry.pop("confirmed_at", None)
            entry.pop("reviewed_at", None)
            if status == STATUS_RESTRICTED:
                entry["reason"] = _restricted_reason(question, entry)
            else:
                entry.pop("reason", None)
            raw["answers"][question] = answer
            metadata_map[question] = entry
            _write_bank(resolved, raw)
            reconciled, reconcile_error = _reconcile_conditional_approvals_locked(
                root, resolved, raw, old_raw
            )
            if not reconciled:
                return reconcile_error
            result = {"ok": True, "question": question, "answer": answer, "status": status,
                      "answer_count": len(raw["answers"]), "metadata": copy.deepcopy(entry)}
    except storage.LockTimeoutError as error:
        return {"ok": False, "code": "lock_timeout", "error": str(error)}
    return result


def delete_answer(question: str, path=None, root=None) -> dict:
    question = str(question or "").strip()
    resolved = _resolve_path(path, root)
    try:
        with storage.file_lock(resolved):
            raw, error = _read_raw(resolved)
            if error:
                return {"ok": False, "error": error}
            if question not in raw["answers"]:
                return {"ok": False, "error": "question not found"}
            old_raw = copy.deepcopy(raw)
            del raw["answers"][question]
            metadata_map = raw.get("metadata")
            if isinstance(metadata_map, dict):
                metadata_map.pop(question, None)
            _write_bank(resolved, raw)
            reconciled, reconcile_error = _reconcile_conditional_approvals_locked(
                root, resolved, raw, old_raw
            )
            if not reconciled:
                return reconcile_error
            result = {"ok": True, "deleted": question, "answer_count": len(raw["answers"])}
    except storage.LockTimeoutError as error:
        return {"ok": False, "code": "lock_timeout", "error": str(error)}
    return result


def approve_answer(question: str, path=None, root=None) -> dict:
    """Explicitly approve one exact answer for reuse.

    Approval is content-bound and allowed for ordinary and sensitive answers alike. It is
    invalidated immediately by edits, source/scope/policy/question changes, or revocation.
    """
    question = str(question or "").strip()
    resolved = _resolve_path(path, root)
    effective_root = _effective_root(root, resolved)

    def approve_locked() -> dict:
        with storage.file_lock(resolved):
            raw, error = _read_raw(resolved)
            if error:
                return {"ok": False, "error": error}
            if question not in raw["answers"]:
                return {"ok": False, "error": "question not found"}
            metadata_map = raw.setdefault("metadata", {})
            previous = metadata_map.get(question) if isinstance(
                metadata_map.get(question), dict
            ) else {}
            policy = _resolve_policy(question, previous)
            matched = policy.get("catalog_question") if isinstance(
                policy.get("catalog_question"), dict
            ) else None
            dependency = None
            if isinstance(matched, dict) and matched.get("conditional_on"):
                try:
                    from . import questionnaire_service
                    dependency = questionnaire_service.approval_condition_dependency(
                        matched.get("id", ""), root=effective_root
                    )
                except Exception:
                    dependency = None
                if not isinstance(dependency, dict) or not dependency.get("condition_satisfied"):
                    return {
                        "ok": False,
                        "question": question,
                        "status": STATUS_NEEDS_REVIEW,
                        "code": "conditional_not_satisfied",
                        "error": "conditional question is not currently available for approval",
                    }
            entry = copy.deepcopy(previous) if isinstance(previous, dict) else {}
            entry["original_question"] = entry.get("original_question") or question
            entry["source"] = entry.get("source") or SOURCE_MANUAL
            entry["scope"] = entry.get("scope") or SCOPE_GLOBAL
            if isinstance(matched, dict):
                entry["question_id"] = matched.get("id", entry.get("question_id", ""))
                entry["category"] = matched.get("category_id", entry.get("category", ""))
                entry["answer_type"] = matched.get("answer_type", entry.get("answer_type", ""))
                entry["sensitivity"] = matched.get("sensitivity", entry.get("sensitivity", ""))
                entry["reuse_policy"] = matched.get("reuse_policy", entry.get("reuse_policy", _REUSABLE))
                entry["explicit_confirmation_required"] = bool(
                    matched.get("explicit_confirmation_required")
                )
                entry["catalog_version"] = (
                    policy.get("catalog_version") or entry.get("catalog_version", "")
                )
            elif _authoritative_restriction_reason(question, previous):
                # Preserve conservative restricted-policy metadata for manual/privacy-only
                # sensitive questions even after explicit approval.
                if entry.get("reuse_policy") not in question_catalog_service.SUPPORTED_REUSE_POLICIES:
                    entry["reuse_policy"] = _PER_APPLICATION
                if not isinstance(entry.get("explicit_confirmation_required"), bool):
                    entry["explicit_confirmation_required"] = True
            if dependency is not None:
                entry["approval_dependency"] = copy.deepcopy(dependency)
            else:
                entry.pop("approval_dependency", None)
            entry["status"] = STATUS_APPROVED
            approved_at, approved_at_iso = _approved_timestamp()
            context = _approval_context(question, raw["answers"][question], entry, policy=policy)
            # Txt banks persist only the Confirm flag; reload synthesizes the
            # approval deterministically (empty timestamps -> content-only
            # approval_id), so approvals granted on the txt path use the
            # same deterministic form and IDs survive reload unchanged.
            if resolved.suffix.lower() == ".txt":
                record_at, record_iso = "", ""
            else:
                record_at, record_iso = approved_at, approved_at_iso
            record = approval.build_approval(
                **context["bind_kwargs"],
                question_id=context["question_id"],
                sensitivity=context["sensitivity"],
                reuse_policy=context["reuse_policy"],
                approved_at=record_at,
                approved_at_iso=record_iso,
            )
            entry["created_at"] = previous.get("created_at") or storage.today()
            entry["updated_at"] = storage.today()
            entry["approved_at"] = approved_at
            entry["reviewed_at"] = storage.today()
            entry["approval"] = record
            entry["approval_dependency"] = (
                copy.deepcopy(dependency) if dependency is not None else None
            )
            if dependency is None:
                entry.pop("approval_dependency", None)
            entry.pop("reason", None)
            metadata_map[question] = entry
            _write_bank(resolved, raw)
            return {
                "ok": True,
                "question": question,
                "status": STATUS_APPROVED,
                "approved_at": entry["approved_at"],
                "approval": copy.deepcopy(record),
                "approval_id": record["approval_id"],
                "approval_version": record["approval_version"],
                "approval_fingerprint": record["approval_fingerprint"],
                "answer_fingerprint": record["answer_fingerprint"],
                "question_fingerprint": record["question_fingerprint"],
                "source_fingerprint": record["source_fingerprint"],
                "scope_fingerprint": record["scope_fingerprint"],
                "policy_fingerprint": record["policy_fingerprint"],
            }

    try:
        # Lock order: profile.json -> Answer Bank. This serializes conditional approval against
        # profile/preferences parent mutations, which hold profile.json -> bank during invalidation.
        with storage.file_lock(profile_paths.profile_json(effective_root)):
            return approve_locked()
    except storage.LockTimeoutError as error:
        return {"ok": False, "code": "lock_timeout", "error": str(error)}


def revoke_approval(question: str, path=None, root=None) -> dict:
    """Explicitly revoke approval. Future automatic reuse is immediately unavailable."""
    question = str(question or "").strip()
    resolved = _resolve_path(path, root)
    try:
        with storage.file_lock(resolved):
            raw, error = _read_raw(resolved)
            if error:
                return {"ok": False, "error": error}
            if question not in raw["answers"]:
                return {"ok": False, "error": "question not found"}
            metadata_map = raw.setdefault("metadata", {})
            previous = metadata_map.get(question) if isinstance(
                metadata_map.get(question), dict
            ) else {}
            entry = copy.deepcopy(previous) if isinstance(previous, dict) else {}
            entry.setdefault("original_question", question)
            entry.setdefault("source", SOURCE_MANUAL)
            entry.setdefault("scope", SCOPE_GLOBAL)
            status = (STATUS_RESTRICTED
                      if _authoritative_restriction_reason(question, entry)
                      else STATUS_NEEDS_REVIEW)
            entry["status"] = status
            entry["created_at"] = previous.get("created_at") or storage.today()
            entry["updated_at"] = storage.today()
            entry["reviewed_at"] = storage.today()
            entry.pop("approved_at", None)
            entry.pop("approval_dependency", None)
            entry.pop("approval", None)
            if status == STATUS_RESTRICTED:
                entry["reason"] = _restricted_reason(question, entry)
            else:
                entry.pop("reason", None)
            metadata_map[question] = entry
            _write_bank(resolved, raw)
            return {"ok": True, "question": question, "status": status}
    except storage.LockTimeoutError as error:
        return {"ok": False, "code": "lock_timeout", "error": str(error)}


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
    try:
        with storage.file_lock(resolved):
            raw, error = _read_raw(resolved)
            if error:
                return {"ok": False, "error": error}
            if question not in raw["answers"]:
                return {"ok": False, "error": "question not found"}
            metadata_map = raw.setdefault("metadata", {})
            previous = metadata_map.get(question) if isinstance(
                metadata_map.get(question), dict
            ) else {}
            entry = _apply_new_metadata(question, previous, metadata)
            restriction_reason = _authoritative_restriction_reason(question, entry)
            previous_was_approved = (
                isinstance(previous, dict) and previous.get("status") == STATUS_APPROVED
            )
            approval_state = _approval_state(question, raw["answers"][question], entry)
            keep_approved = bool(previous_was_approved and approval_state.get("valid"))
            status = (
                STATUS_APPROVED if keep_approved
                else (STATUS_RESTRICTED if restriction_reason else STATUS_NEEDS_REVIEW)
            )
            entry["status"] = status
            entry["created_at"] = previous.get("created_at") or storage.today()
            entry["updated_at"] = storage.today()
            if keep_approved:
                entry.pop("reason", None)
            else:
                entry.pop("approval", None)
                entry.pop("approved_at", None)
                entry.pop("approval_dependency", None)
                if status == STATUS_RESTRICTED:
                    entry["reason"] = _restricted_reason(question, entry)
                else:
                    entry.pop("reason", None)
            metadata_map[question] = entry
            _write_bank(resolved, raw)
            return {"ok": True, "question": question, "status": status,
                    "metadata": copy.deepcopy(entry)}
    except storage.LockTimeoutError as error:
        return {"ok": False, "code": "lock_timeout", "error": str(error)}


def question_requires_restriction(question: str, metadata=None) -> bool:
    """Public authoritative policy check shared by workflow/API consumers."""
    return bool(_authoritative_restriction_reason(str(question or ""), metadata))


def _apply_conditional_validity(entries: dict[str, dict], root=None) -> dict[str, dict]:
    for question, entry in entries.items():
        if entry.get("status") != STATUS_APPROVED:
            continue
        policy = _resolve_policy(question, entry)
        matched = policy.get("catalog_question")
        if not (isinstance(matched, dict) and matched.get("conditional_on")):
            continue
        try:
            from . import questionnaire_service
            status_info = questionnaire_service.conditional_approval_status(
                matched["id"], entry, root=root
            )
            valid = bool(status_info.get("valid"))
            invalid_reason = status_info.get("reason") or ""
        except Exception:
            valid = False
            invalid_reason = "conditional approval validation failed"
        if not valid:
            entry["status"] = STATUS_NEEDS_REVIEW
            entry["approved"] = False
            entry["approval_valid"] = False
            entry["approval_status"] = "invalidated"
            entry["approval_code"] = "conditional_invalid"
            entry["approval_invalid_reason"] = invalid_reason or "conditional prerequisite not satisfied"
            entry["approval_fingerprint"] = ""
            entry["needs_confirmation"] = True
            entry["reusable"] = False
            entry["conditional_invalid"] = True
            entry["approval_dependency_valid"] = False
            entry["reason"] = (
                f"{invalid_reason or 'conditional prerequisite not satisfied'}; stored answer "
                "requires renewed approval"
            )
            entry.pop("approved_at", None)
    return entries


def list_answers(path=None, root=None, status: str | None = None,
                 include_answers: bool = True, validate_conditions: bool = True) -> list[dict]:
    resolved = _resolve_path(path, root)
    raw, error = _read_raw(resolved)
    if error:
        return []
    entries_map = _entries(raw)
    if validate_conditions:
        _apply_conditional_validity(entries_map, root=root)
    entries = sorted(entries_map.values(), key=lambda item: item["question"].lower())
    if status:
        entries = [entry for entry in entries if entry["status"] == status]
    if not include_answers:
        for entry in entries:
            entry.pop("answer", None)
    return entries


def _metadata_from_entry(question: str, entry: dict) -> dict:
    meta = {}
    for field in (
        "question_id", "original_question", "category", "answer_type", "sensitivity",
        "reuse_policy", "source", "scope", "catalog_version", "explicit_confirmation_required",
        "structured_value", "approval_dependency", "approval", "approved_at", "status",
    ):
        if field in entry:
            meta[field] = copy.deepcopy(entry[field])
    meta.setdefault("source", SOURCE_MANUAL)
    meta.setdefault("scope", SCOPE_GLOBAL)
    meta.setdefault("original_question", question)
    return meta


def _entry_reusable(question: str, entry: dict, root=None) -> bool:
    """Independently verify reusable status from explicit content-bound approval and policy."""
    if not isinstance(entry, dict):
        return False
    if entry.get("status") != STATUS_APPROVED or not entry.get("approved"):
        return False
    if entry.get("approval_valid") is not True or entry.get("approval") is None:
        return False
    meta = _metadata_from_entry(question, entry)
    meta["status"] = STATUS_APPROVED
    approval_state = _approval_state(question, entry.get("answer"), meta)
    if approval_state.get("valid") is not True:
        return False
    policy = approval_state["context"]["policy"]
    matched = policy.get("catalog_question")
    if isinstance(matched, dict) and matched.get("conditional_on"):
        try:
            from . import questionnaire_service
            status_info = questionnaire_service.conditional_approval_status(
                matched.get("id", ""), meta, root=root
            )
            if not status_info.get("valid"):
                return False
        except Exception:
            return False
    return True


def find_similar(question: str, limit: int = 3, path=None, root=None,
                 approved_only: bool = False) -> list[dict]:
    """Top matching candidates with explicit exact-match/authorization metadata.

    Phase 1.2 retains lexical candidates for traversal/informational compatibility, but only
    exact trusted matches with valid content-bound approval are marked reuse-authorized.
    """
    resolved = _resolve_path(path, root)
    raw, error = _read_raw(resolved)
    if error:
        return []
    entries = _entries(raw)
    _apply_conditional_validity(entries, root=root)
    catalog = question_catalog_service.load_catalog()
    ranked = []
    for key, value in entries.items():
        match_info = answer_match_service.effective_match(
            question, key, candidate_question_id=value.get("question_id", ""),
            catalog=catalog,
        )
        match_score = round(score(question, key), 2)
        if match_score <= 0 and not (match_info.get("exact") or match_info.get("verified_semantic")):
            continue
        reusable = _entry_reusable(key, value, root=root)
        authorized = bool(
            (match_info.get("exact") is True or match_info.get("verified_semantic") is True)
            and reusable
        )
        if approved_only and not authorized:
            continue
        authorization_reason = ""
        if not authorized:
            authorization_reason = (
                str(match_info.get("reason") or "exact trusted question match required")
                if not (match_info.get("exact") is True
                        or match_info.get("verified_semantic") is True)
                else "valid content-bound approval is required"
            )
        ranked.append({
            "question": key,
            "answer": value["answer"],
            "score": match_score,
            **{k: v for k, v in value.items() if k not in ("question", "answer")},
            "match_classification": match_info.get("classification", "new_unmatched"),
            "match_type": match_info.get("match_type", "none"),
            "exact_match": bool(match_info.get("exact")),
            "verified_semantic": bool(match_info.get("verified_semantic")),
            "match_reason": str(match_info.get("reason") or ""),
            "reuse_authorized": authorized,
            "auto_reusable": authorized,
            "authorization_reason": authorization_reason,
            "reuse_denied_reason": authorization_reason,
        })
    ranked.sort(key=lambda item: (
        0 if item.get("reuse_authorized") else 1,
        -item["score"],
        item["question"],
    ))
    return ranked[:limit]


def retrieve_approved_answers(question: str, limit: int = 3, path=None, root=None) -> list[dict]:
    """Return only exact trusted answers with valid content-bound approval for reuse.

    Lexical score is informational and never authorizes reuse by itself. Phase 2 owns
    semantic equivalence and context guards.
    """
    resolved = _resolve_path(path, root)
    raw, error = _read_raw(resolved)
    if error:
        return []
    catalog = question_catalog_service.load_catalog()
    matches = []
    for key, entry in _entries(raw).items():
        if not _entry_reusable(key, entry, root=root):
            continue
        match_info = answer_match_service.effective_match(
            question, key, candidate_question_id=entry.get("question_id", ""),
            catalog=catalog,
        )
        if match_info.get("exact") is not True and match_info.get("verified_semantic") is not True:
            continue
        match_score = score(question, key)
        matches.append({
            "question": key,
            "answer": entry["answer"],
            "score": round(match_score, 2),
            "match_classification": match_info.get("classification", "exact"),
            "match_type": match_info.get("match_type", "exact_question_text"),
            "exact_match": bool(match_info.get("exact")),
            "verified_semantic": bool(match_info.get("verified_semantic")),
            "reuse_authorized": True,
            "auto_reusable": True,
            "reuse_denied_reason": "",
            **{k: v for k, v in entry.items() if k not in ("question", "answer")},
        })
    matches.sort(key=lambda item: (-item["score"], item["question"]))
    return matches[:limit]


def answer_for_application(question: str, limit: int = 3, path=None, root=None) -> dict:
    """Application-fill lookup: exact approved answer only; otherwise unresolved candidates."""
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
        "next_step": "ask the user for an explicit answer, save it with add_question and "
                     "approve the exact answer/content before automatic reuse; only exact "
                     "trusted matches with valid explicit approval are reusable automatically",
    }


def confirm_new_answer(question: str, answer: str, approve: bool = False,
                       path=None, root=None, *, metadata=None) -> dict:
    """Save a user-provided answer; approval requires explicit approve=True action."""
    added = add_question(question, answer, path=path, root=root, metadata=metadata)
    if not added.get("ok"):
        return added
    metadata_entry = metadata if isinstance(metadata, dict) else {}
    if approve:
        approval = approve_answer(question, path=path, root=root)
        if not approval.get("ok"):
            return {**added, "approved": False, "approval_error": approval.get("error")}
        return {**added, "status": STATUS_APPROVED, "approved": True,
                "approved_at": approval.get("approved_at"),
                "approval": approval.get("approval"),
                "approval_fingerprint": approval.get("approval_fingerprint")}
    return {**added, "approved": added.get("status") == STATUS_APPROVED}


def needs_review_questions(path=None, root=None) -> list[dict]:
    resolved = _resolve_path(path, root)
    raw, error = _read_raw(resolved)
    if error:
        return []
    out = []
    entries = _entries(raw)
    _apply_conditional_validity(entries, root=root)
    for entry in sorted(entries.values(), key=lambda item: item["question"].lower()):
        if entry["status"] != STATUS_APPROVED:
            out.append({
                "question": entry["question"],
                "status": entry["status"],
                "reason": entry.get("reason")
                or ("needs explicit review" if entry["status"] == STATUS_NEEDS_REVIEW
                    else "sensitive question"),
            })
    return out


def summary(path=None, root=None, validate_conditions: bool = True) -> dict:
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
    if validate_conditions:
        _apply_conditional_validity(entries, root=root)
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
