"""Conservative exact-question matching boundary for Phase 1.2.

Phase 2 owns semantic/context matching. Until then, only deterministic exact matches may
authorize automatic answer reuse:

- the same unambiguous catalog question identity, or
- identical normalized question text (case and whitespace only).

Meaningful punctuation and symbols (for example ``+``, ``#``, ``.``, ``-``, ``,``, or ``%``)
are preserved so materially different qualifiers such as ``C++`` vs ``C``, ``2+ years`` vs
``2 years``, or version markers cannot collapse into each other. Lexical similarity scores,
token overlap, and substring matching alone are never treated as authorization. Different
catalog identities or non-identical wording remain unresolved.
"""
from __future__ import annotations

from . import question_catalog_service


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
            "non-identical wording requires a verified catalog identity match until Phase 2"
        )
    else:
        result["reason"] = "wordings are not identical; ask the user before reuse"
    return result
