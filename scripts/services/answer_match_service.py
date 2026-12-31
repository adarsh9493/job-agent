"""Deterministic question matching boundary for automatic answer reuse.

Exact matches authorize reuse:
- the same unambiguous catalog question identity, or
- identical normalized question text (case and whitespace only).

Verified semantic equivalents also authorize reuse (global-approval policy):
different wording whose deterministic question-context signatures are
identical *and* carry at least one discriminating known dimension
(intent, mobility, temporal scope, numeric thresholds, license type, etc.),
with no conflicting/mixed dimensions and no conflicting currency evidence.
Topic-less questions (e.g. email vs phone, whose contexts are all-unknown)
can never verify this way — they require exact/catalog identity.

Meaningful punctuation and symbols (for example ``+``, ``#``,``, ``%``)
are preserved in exact matching so qualifiers such as ``C++`` vs ``C`` or
``2+ years`` vs ``2 years`` cannot collapse. Lexical similarity scores,
token overlap, and substring matching alone are never treated as
authorization. Different catalog identities or different contexts remain
unresolved and must be asked about.
"""
from __future__ import annotations

import re

from . import question_catalog_service, question_semantics_service as _semantics


def normalize_exact_question_text(text) -> str:
    """Normalize only capitalization and whitespace; preserve all semantic symbols.

    Punctuation is not removed. If wording differs other than case or whitespace, exact
    equivalence cannot be established safely and the question remains unresolved.
    """
    return " ".join(str(text or "").casefold().split())


def _catalog_match_info(reference, catalog) -> tuple[str, str]:
    try:
        matches = question_catalog_service.match_question_references(
            str(reference or ""), catalog
        )
    except Exception:
        return "", "catalog_match_error"
    if len(matches) > 1:
        return "", "ambiguous_catalog_match"
    if len(matches) == 1:
        return str(matches[0].get("id") or ""), ""
    return "", ""


def exact_question_match(reference, candidate_question, *, candidate_question_id="",
                         catalog=None) -> dict:
    """Classify a requested question against one stored candidate question.

    Returns ``exact=True`` only for trusted deterministic exact matches. The result is
    deliberately independent of any lexical similarity score.
    """
    loaded = question_catalog_service.load_catalog() if catalog is None else catalog
    requested = str(reference or "").strip()
    stored = str(candidate_question or "").strip()
    result = {
        "exact": False,
        "classification": "new_unmatched",
        "match_type": "none",
        "reason": "no exact trusted question match",
        "requested_catalog_id": "",
        "candidate_catalog_id": "",
    }
    if not requested or not stored:
        result["reason"] = "question text is empty"
        return result
    requested_id, requested_error = _catalog_match_info(requested, loaded)
    result["requested_catalog_id"] = requested_id
    if requested_error:
        result["classification"] = "ambiguous"
        result["reason"] = (
            "requested question matches multiple catalog questions ambiguously"
            if requested_error == "ambiguous_catalog_match"
            else "requested question could not be matched safely"
        )
        return result

    candidate_text_id, candidate_error = _catalog_match_info(stored, loaded)
    if candidate_error == "ambiguous_catalog_match":
        result["classification"] = "ambiguous"
        result["reason"] = "candidate question matches multiple catalog questions ambiguously"
        return result
    declared_id = str(candidate_question_id or "").strip()
    if declared_id:
        declared_id_value, declared_error = _catalog_match_info(declared_id, loaded)
        if declared_error or not declared_id_value:
            result["classification"] = "ambiguous"
            result["reason"] = "candidate catalog question identity is invalid or ambiguous"
            return result
        if candidate_text_id and declared_id_value != candidate_text_id:
            result["classification"] = "ambiguous"
            result["reason"] = "candidate question identity does not match stored wording"
            return result
    candidate_id = candidate_text_id if candidate_text_id else ""
    result["candidate_catalog_id"] = candidate_id

    if requested_id and candidate_id:
        if requested_id == candidate_id:
            result.update({
                "exact": True,
                "classification": "exact",
                "match_type": "exact_catalog_identity",
                "reason": "same unambiguous catalog question identity",
            })
            return result
        result.update({
            "classification": "new_unmatched",
            "match_type": "none",
            "reason": "different catalog question identities are not equivalent",
        })
        return result

    requested_text = normalize_exact_question_text(requested)
    candidate_text = normalize_exact_question_text(stored)
    if requested_text and requested_text == candidate_text:
        result.update({
            "exact": True,
            "classification": "exact",
            "match_type": "exact_question_text",
            "reason": "identical normalized question wording",
        })
        return result

    if requested_id or candidate_id:
        result["reason"] = (
            "non-identical wording requires a verified catalog identity match "
            "or verified semantic equivalence"
        )
    else:
        result["reason"] = "wordings are not identical; ask the user before reuse"
    return result


# Topic-bearing dimensions only: polarity/temporal/requirement are generic
# qualifiers shared by unrelated yes/no questions and must never by
# themselves establish equivalence. They still must match (context equality).
_STRONG_DIMENSIONS = (
    "intent", "mobility_scope", "employment_type", "availability_kind",
    "jurisdiction", "education_level", "license_type", "license_issuer",
)
_CONFLICT_VALUES = {"conflicting", "mixed", "multiple"}


def _proper_name_tokens(text: str) -> set:
    tokens = set()
    for sentence in re.split(r"(?<=[.!?])\s+", str(text or "")):
        words = re.findall(r"[A-Za-z]+", sentence)
        for word in words[1:]:
            if word[:1].isupper():
                tokens.add(word.casefold())
    return tokens


def verified_semantic_match(reference, candidate_question, *, candidate_question_id="",
                            catalog=None, exact_info=None) -> dict:
    """Deterministic verified-equivalence gate for non-exact paraphrases.

    Verified only when exact matching did not already succeed, the catalog
    identities do not conflict, both deterministic contexts are canonically
    identical, at least one strong dimension is known (discriminating), no
    strong dimension is conflicting/mixed/multiple, and no numeric threshold
    carries conflicting currency evidence. Anything else fails closed.
    """
    info = dict(exact_info or {})
    if info.get("exact") is True:
        return {**info, "verified_semantic": True}
    requested = str(reference or "").strip()
    stored = str(candidate_question or "").strip()
    base = {
        "exact": False,
        "verified_semantic": False,
        "classification": info.get("classification", "new_unmatched"),
        "match_type": "none",
        "reason": info.get("reason") or "no verified semantic equivalence",
        "requested_catalog_id": info.get("requested_catalog_id", ""),
        "candidate_catalog_id": info.get("candidate_catalog_id", ""),
    }
    if not requested or not stored:
        base["reason"] = "question text is empty"
        return base
    requested_id = base["requested_catalog_id"]
    candidate_id = base["candidate_catalog_id"]
    if requested_id and candidate_id and requested_id != candidate_id:
        base["reason"] = "different catalog question identities are not equivalent"
        return base
    try:
        requested_context = _semantics.canonical_context(
            _semantics.extract_question_context(requested)
        )
        candidate_context = _semantics.canonical_context(
            _semantics.extract_question_context(stored)
        )
    except Exception:
        base["reason"] = "question context could not be established safely"
        return base
    if requested_context != candidate_context:
        base["classification"] = "new_unmatched"
        base["reason"] = "question contexts differ; ask the user before reuse"
        return base
    if _proper_name_tokens(requested) != _proper_name_tokens(stored):
        # e.g. relocate to Austin vs relocate to Detroit: same context
        # dimensions, materially different destinations/names.
        base["reason"] = "proper-name tokens differ; ask the user before reuse"
        return base
    discriminating = []
    for key in _STRONG_DIMENSIONS:
        value = requested_context.get(key)
        if value in (None, False):
            continue
        if value in _CONFLICT_VALUES:
            base["reason"] = f"context dimension {key} is ambiguous ({value})"
            return base
        discriminating.append(key)
    if requested_context.get("certification_names"):
        discriminating.append("certification_names")
    if requested_context.get("numeric_thresholds"):
        discriminating.append("numeric_thresholds")
        if any(
            isinstance(item, dict) and item.get("currency") == "conflicting"
            for item in requested_context["numeric_thresholds"]
        ):
            base["reason"] = "numeric currency evidence is conflicting"
            return base
    if not discriminating:
        base["reason"] = (
            "question topic cannot be established from context alone; "
            "exact or catalog identity match required"
        )
        return base
    base.update({
        "verified_semantic": True,
        "classification": "verified_semantic",
        "match_type": "verified_semantic_context",
        "reason": (
            "identical deterministic context with discriminating dimension(s): "
            + ", ".join(discriminating)
        ),
        "discriminating_dimensions": discriminating,
    })
    return base


def effective_match(reference, candidate_question, *, candidate_question_id="",
                    catalog=None) -> dict:
    """Exact match, falling back to the verified-semantic gate."""
    loaded = question_catalog_service.load_catalog() if catalog is None else catalog
    exact_info = exact_question_match(
        reference, candidate_question,
        candidate_question_id=candidate_question_id, catalog=loaded,
    )
    if exact_info.get("exact") is True:
        return {**exact_info, "verified_semantic": False}
    return verified_semantic_match(
        reference, candidate_question,
        candidate_question_id=candidate_question_id, catalog=loaded,
        exact_info=exact_info,
    )
