"""Answer Bank backend service with backward-compatible approval metadata.

Existing files keep the schema ``{"version": 1, "updated_at": ..., "answers": {q: a}}``.
New metadata is stored in an optional top-level ``metadata`` mapping keyed by question:

    {"status": "approved" | "needs_review" | "restricted",
     "created_at": "YYYY-MM-DD", "updated_at": "YYYY-MM-DD", "approved_at": "..."}

Answers without metadata (legacy files) are never assumed approved: they are reported as
``needs_review``, or ``restricted`` when the question is legal/immigration/sensitive.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

_RUNTIME = Path(__file__).resolve().parents[1] / "runtime"
if str(_RUNTIME) not in sys.path:
    sys.path.insert(0, str(_RUNTIME))

import profile_paths  # noqa: E402
from . import privacy, storage  # noqa: E402

VERSION = 1
STATUS_APPROVED = "approved"
STATUS_NEEDS_REVIEW = "needs_review"
STATUS_RESTRICTED = "restricted"
VALID_STATUSES = (STATUS_APPROVED, STATUS_NEEDS_REVIEW, STATUS_RESTRICTED)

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
    if privacy.is_sensitive_question(question):
        return STATUS_RESTRICTED
    if isinstance(metadata_entry, dict):
        status = metadata_entry.get("status")
        if status in VALID_STATUSES:
            return status
    return STATUS_NEEDS_REVIEW


def _entry(question: str, answer, raw: dict) -> dict:
    metadata = raw.get("metadata") or {}
    meta = metadata.get(question) if isinstance(metadata, dict) else {}
    meta = meta if isinstance(meta, dict) else {}
    status = _effective_status(question, meta)
    entry = {
        "question": question,
        "answer": answer,
        "status": status,
        "approved": status == STATUS_APPROVED,
        "needs_confirmation": status != STATUS_APPROVED,
        "restricted": status == STATUS_RESTRICTED,
        "created_at": meta.get("created_at", ""),
        "updated_at": meta.get("updated_at", ""),
    }
    if meta.get("approved_at"):
        entry["approved_at"] = meta["approved_at"]
    if status == STATUS_RESTRICTED:
        entry["reason"] = privacy.sensitive_reason(question) or "sensitive question"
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


def add_question(question: str, answer: str, path=None, root=None) -> dict:
    """Add or replace a question/answer. New/edited answers always need explicit approval."""
    question = str(question or "").strip()
    answer = str(answer or "").strip()
    if not question or not answer:
        return {"ok": False, "error": "question and answer must not be empty"}
    resolved = _resolve_path(path, root)
    raw, error = _read_raw(resolved)
    if error:
        return {"ok": False, "error": error}
    existing = question in raw["answers"]
    metadata = raw.setdefault("metadata", {})
    previous = metadata.get(question) if isinstance(metadata.get(question), dict) else {}
    status = (STATUS_RESTRICTED if privacy.is_sensitive_question(question)
              else STATUS_NEEDS_REVIEW)
    entry = {
        "status": status,
        "created_at": previous.get("created_at") or storage.today(),
        "updated_at": storage.today(),
    }
    if status == STATUS_RESTRICTED:
        entry["reason"] = privacy.sensitive_reason(question) or "sensitive question"
    raw["answers"][question] = answer
    metadata[question] = entry
    _write_bank(resolved, raw)
    return {
        "ok": True,
        "question": question,
        "answer": answer,
        "status": status,
        "updated": existing,
        "answer_count": len(raw["answers"]),
    }


def update_answer(question: str, answer: str, path=None, root=None) -> dict:
    """Update an existing answer; it reverts to needs_review/restricted until re-approved."""
    question = str(question or "").strip()
    answer = str(answer or "").strip()
    if not question or not answer:
        return {"ok": False, "error": "question and answer must not be empty"}
    resolved = _resolve_path(path, root)
    raw, error = _read_raw(resolved)
    if error:
        return {"ok": False, "error": error}
    if question not in raw["answers"]:
        return {"ok": False, "error": "question not found"}
    metadata = raw.setdefault("metadata", {})
    previous = metadata.get(question) if isinstance(metadata.get(question), dict) else {}
    status = (STATUS_RESTRICTED if privacy.is_sensitive_question(question)
              else STATUS_NEEDS_REVIEW)
    entry = {
        "status": status,
        "created_at": previous.get("created_at") or storage.today(),
        "updated_at": storage.today(),
    }
    if status == STATUS_RESTRICTED:
        entry["reason"] = privacy.sensitive_reason(question) or "sensitive question"
    raw["answers"][question] = answer
    metadata[question] = entry
    _write_bank(resolved, raw)
    return {"ok": True, "question": question, "answer": answer, "status": status,
            "answer_count": len(raw["answers"])}


def delete_answer(question: str, path=None, root=None) -> dict:
    question = str(question or "").strip()
    resolved = _resolve_path(path, root)
    raw, error = _read_raw(resolved)
    if error:
        return {"ok": False, "error": error}
    if question not in raw["answers"]:
        return {"ok": False, "error": "question not found"}
    del raw["answers"][question]
    metadata = raw.get("metadata")
    if isinstance(metadata, dict):
        metadata.pop(question, None)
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
    if privacy.is_sensitive_question(question):
        return {
            "ok": False,
            "question": question,
            "status": STATUS_RESTRICTED,
            "error": "sensitive/legal questions require explicit user confirmation per use "
                     "and cannot be approved for automatic reuse",
        }
    metadata = raw.setdefault("metadata", {})
    previous = metadata.get(question) if isinstance(metadata.get(question), dict) else {}
    entry = {
        "status": STATUS_APPROVED,
        "created_at": previous.get("created_at") or storage.today(),
        "updated_at": storage.today(),
        "approved_at": storage.today(),
    }
    metadata[question] = entry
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
    status = (STATUS_RESTRICTED if privacy.is_sensitive_question(question)
              else STATUS_NEEDS_REVIEW)
    metadata = raw.setdefault("metadata", {})
    previous = metadata.get(question) if isinstance(metadata.get(question), dict) else {}
    entry = {
        "status": status,
        "created_at": previous.get("created_at") or storage.today(),
        "updated_at": storage.today(),
    }
    if status == STATUS_RESTRICTED:
        entry["reason"] = privacy.sensitive_reason(question) or "sensitive question"
    metadata[question] = entry
    _write_bank(resolved, raw)
    return {"ok": True, "question": question, "status": status}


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
                       path=None, root=None) -> dict:
    """Save a user-provided answer; approval requires an explicit approve=True action."""
    added = add_question(question, answer, path=path, root=root)
    if not added.get("ok"):
        return added
    if approve and not privacy.is_sensitive_question(question):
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
