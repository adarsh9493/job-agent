"""Versioned, read-only application-question catalog loader and validator.

The catalog is a shared, version-controlled JSON data file (``question_catalog.json`` in this
package). It contains canonical question definitions, categories, answer types, aliases,
sensitivity/reuse metadata, and optional profile-source references. Personal answers are never
stored here; they live in the user's profile Answer Bank.
"""
from __future__ import annotations

import copy
import json
import re
import threading
from pathlib import Path

CATALOG_SCHEMA_VERSION = 1
DEFAULT_CATALOG_PATH = Path(__file__).resolve().parent / "question_catalog.json"
_CATALOG_CACHE: dict[str, tuple[int, int, dict]] = {}
_CATALOG_CACHE_LOCK = threading.Lock()

SUPPORTED_ANSWER_TYPES = (
    "single_choice",
    "multi_choice",
    "boolean",
    "text",
    "numeric",
    "date",
    "range",
    "location",
)
CHOICE_ANSWER_TYPES = frozenset({"single_choice", "multi_choice"})

SUPPORTED_SENSITIVITIES = (
    "none",
    "personal_contact",
    "preference",
    "professional_background",
    "compensation",
    "work_authorization",
    "legal",
    "voluntary_demographic",
)
SENSITIVE_SENSITIVITIES = frozenset({
    "compensation",
    "work_authorization",
    "legal",
    "voluntary_demographic",
})

REUSE_REUSABLE_AFTER_APPROVAL = "reusable_after_approval"
REUSE_PER_APPLICATION_CONFIRMATION = "per_application_confirmation"
SUPPORTED_REUSE_POLICIES = (
    REUSE_REUSABLE_AFTER_APPROVAL,
    REUSE_PER_APPLICATION_CONFIRMATION,
)

VALID_ANSWER_SOURCES = ("onboarding", "application", "manual")
VALID_ANSWER_SCOPES = ("global", "application")

IDENTITY_PROFILE_SOURCES = frozenset({
    "identity.legal_name",
    "identity.email",
    "identity.phone",
    "identity.location",
    "identity.linkedin",
    "identity.portfolio",
})
PREFERENCE_PROFILE_SOURCES = frozenset({
    "preferences.target_titles",
    "preferences.locations",
    "preferences.work_modes",
    "preferences.employment_types",
    "preferences.employment_type_preference",
    "preferences.exclusions",
    "preferences.hard_exclusions",
    "preferences.notice_period",
    "preferences.start_date",
    "preferences.cover_letter_tone",
    "preferences.relocation",
    "preferences.willing_to_relocate",
})
PROFILE_SECTION_SOURCES = frozenset({
    "education",
    "experience",
    "skills",
    "projects",
    "certifications",
})
ALLOWED_PROFILE_SOURCES = (
    IDENTITY_PROFILE_SOURCES | PREFERENCE_PROFILE_SOURCES | PROFILE_SECTION_SOURCES
)

REQUIRED_QUESTION_FIELDS = (
    "id",
    "question",
    "category_id",
    "description",
    "answer_type",
    "aliases",
    "required",
    "onboarding_suitable",
    "sensitivity",
    "reuse_policy",
    "explicit_confirmation_required",
)
FORBIDDEN_DEFAULT_FIELDS = frozenset({
    "default",
    "default_answer",
    "default_value",
    "default_choice",
    "preselected",
    "preselected_value",
    "inferred",
    "inferred_default",
    "auto_answer",
    "prefill_value",
})
CONDITIONAL_OPERATORS = frozenset({"equals", "not_equals", "in", "answered"})
_ID_WHITESPACE_RE = re.compile(r"\s")


class QuestionCatalogError(ValueError):
    """Raised when the question catalog is missing, unreadable, or invalid."""


def _is_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_nonempty_str(value) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _validate_choice_definitions(question_id: str, answer_type: str, choices,
                                 sensitivity: str, errors: list[str]) -> None:
    if answer_type in CHOICE_ANSWER_TYPES:
        if not isinstance(choices, list) or not choices:
            errors.append(
                f"question {question_id!r} requires a non-empty choices list for "
                f"answer_type {answer_type!r}"
            )
            return
        values = set()
        labels = set()
        has_decline = False
        for index, choice in enumerate(choices):
            label = f"question {question_id!r} choices[{index}]"
            if not isinstance(choice, dict):
                errors.append(f"{label} must be an object")
                continue
            if not _is_nonempty_str(choice.get("value")):
                errors.append(f"{label}.value must be a non-empty string")
            if not _is_nonempty_str(choice.get("label")):
                errors.append(f"{label}.label must be a non-empty string")
            if "is_decline" in choice and not isinstance(choice.get("is_decline"), bool):
                errors.append(f"{label}.is_decline must be true or false")
            value = choice.get("value")
            if _is_nonempty_str(value):
                if value in values:
                    errors.append(f"question {question_id!r} has duplicate choice value {value!r}")
                values.add(value)
            choice_label = choice.get("label")
            if _is_nonempty_str(choice_label):
                normalized_label = choice_label.strip().casefold()
                if normalized_label in labels:
                    errors.append(
                        f"question {question_id!r} has duplicate choice label {choice_label!r}"
                    )
                labels.add(normalized_label)
            if choice.get("is_decline") is True:
                has_decline = True
        if sensitivity == "voluntary_demographic" and not has_decline:
            errors.append(
                f"question {question_id!r} is a voluntary demographic choice question and "
                "must include an explicit decline/prefer-not-to-answer choice"
            )
    elif choices not in (None, []):
        errors.append(
            f"question {question_id!r} has choices but answer_type {answer_type!r} is not "
            "single_choice or multi_choice"
        )


def _validate_condition(question_id: str, condition, all_ids: set[str],
                        errors: list[str]) -> None:
    if condition is None:
        return
    if not isinstance(condition, dict):
        errors.append(f"question {question_id!r} conditional_on must be an object or null")
        return
    target = condition.get("question_id")
    if not _is_nonempty_str(target):
        errors.append(f"question {question_id!r} conditional_on.question_id is required")
        return
    if target not in all_ids:
        errors.append(
            f"question {question_id!r} conditional_on references unknown question_id {target!r}"
        )
    if target == question_id:
        errors.append(f"question {question_id!r} conditional_on cannot reference itself")
    has_operator = "operator" in condition
    predicate_keys = [key for key in ("equals", "not_equals", "in", "answered")
                      if key in condition]
    if has_operator:
        operator = condition.get("operator")
        if operator not in CONDITIONAL_OPERATORS:
            errors.append(
                f"question {question_id!r} conditional_on has unsupported operator {operator!r}"
            )
            return
        if predicate_keys:
            errors.append(
                f"question {question_id!r} conditional_on must use either operator/value or "
                "equals/not_equals/in/answered, not both"
            )
            return
        if operator in ("equals", "not_equals") and "value" not in condition:
            errors.append(
                f"question {question_id!r} conditional_on operator {operator!r} requires value"
            )
        elif operator == "in" and (
                not isinstance(condition.get("value"), list) or not condition.get("value")):
            errors.append(
                f"question {question_id!r} conditional_on operator 'in' requires a non-empty list"
            )
        elif operator == "answered" and "value" in condition \
                and not isinstance(condition.get("value"), bool):
            errors.append(
                f"question {question_id!r} conditional_on operator 'answered' value must be bool"
            )
    else:
        predicate_keys = [key for key in ("equals", "not_equals", "in", "answered")
                          if key in condition]
        if len(predicate_keys) != 1:
            errors.append(
                f"question {question_id!r} conditional_on requires exactly one condition "
                "predicate (equals, not_equals, in, or answered)"
            )
            return
        key = predicate_keys[0]
        if key == "in":
            value = condition.get(key)
            if not isinstance(value, list) or not value:
                errors.append(
                    f"question {question_id!r} conditional_on.in must be a non-empty list"
                )
        elif key == "answered":
            if not isinstance(condition.get(key), bool):
                errors.append(f"question {question_id!r} conditional_on.answered must be bool")
        else:
            value = condition.get(key)
            if isinstance(value, (list, dict)) or value is None:
                errors.append(
                    f"question {question_id!r} conditional_on.{key} must be a scalar value"
                )


def _validate_profile_source(question_id: str, sensitivity: str, profile_source,
                             errors: list[str]) -> None:
    if profile_source is None:
        return
    if not _is_nonempty_str(profile_source):
        errors.append(f"question {question_id!r} profile_source must be a non-empty string or null")
        return
    if profile_source not in ALLOWED_PROFILE_SOURCES:
        errors.append(
            f"question {question_id!r} has unknown profile_source {profile_source!r}"
        )
        return
    if sensitivity in SENSITIVE_SENSITIVITIES:
        errors.append(
            f"question {question_id!r} with sensitivity {sensitivity!r} must not declare a "
            "profile_source; restricted questions require explicit user input and confirmation"
        )
        return
    if sensitivity == "personal_contact" and profile_source not in IDENTITY_PROFILE_SOURCES:
        errors.append(
            f"question {question_id!r} personal_contact profile_source must reference identity.*"
        )
    elif sensitivity == "preference" and profile_source not in PREFERENCE_PROFILE_SOURCES:
        errors.append(
            f"question {question_id!r} preference profile_source must reference preferences.*"
        )
    elif sensitivity == "professional_background" and profile_source not in PROFILE_SECTION_SOURCES:
        errors.append(
            f"question {question_id!r} professional_background profile_source must reference a "
            "confirmed profile section"
        )
    elif sensitivity == "none":
        errors.append(
            f"question {question_id!r} with sensitivity 'none' must not declare a profile_source"
        )


def _validate_question(question, index: int, category_ids: set[str],
                       all_ids: set[str], errors: list[str]) -> None:
    prefix = f"questions[{index}]"
    if not isinstance(question, dict):
        errors.append(f"{prefix} must be an object")
        return
    qid = question.get("id")
    display_id = qid if _is_nonempty_str(qid) else prefix
    for key in FORBIDDEN_DEFAULT_FIELDS:
        if key in question:
            errors.append(f"question {display_id!r} must not define inferred/default field {key!r}")
    missing = [field for field in REQUIRED_QUESTION_FIELDS if field not in question]
    if missing:
        errors.append(f"question {display_id!r} missing required field(s): {', '.join(missing)}")

    if not _is_nonempty_str(qid):
        errors.append(f"{prefix}.id must be a non-empty string")
    elif _ID_WHITESPACE_RE.search(qid):
        errors.append(f"{prefix}.id must not contain whitespace")
    elif len(qid) > 160:
        errors.append(f"{prefix}.id is too long")

    if "question" in question and not _is_nonempty_str(question.get("question")):
        errors.append(f"question {display_id!r}.question must be a non-empty string")
    if "description" in question and not _is_nonempty_str(question.get("description")):
        errors.append(f"question {display_id!r}.description must be a non-empty string")

    category_id = question.get("category_id")
    if "category_id" in question:
        if not _is_nonempty_str(category_id):
            errors.append(f"question {display_id!r}.category_id must be a non-empty string")
        elif category_id not in category_ids:
            errors.append(
                f"question {display_id!r} references unknown category_id {category_id!r}"
            )

    answer_type = question.get("answer_type")
    if "answer_type" in question and answer_type not in SUPPORTED_ANSWER_TYPES:
        errors.append(
            f"question {display_id!r} has unsupported answer_type {answer_type!r}; "
            f"supported: {', '.join(SUPPORTED_ANSWER_TYPES)}"
        )

    if "aliases" in question:
        aliases = question.get("aliases")
        if not isinstance(aliases, list):
            errors.append(f"question {display_id!r}.aliases must be a list of strings")
        else:
            seen_aliases = set()
            for alias_index, alias in enumerate(aliases):
                if not _is_nonempty_str(alias):
                    errors.append(
                        f"question {display_id!r}.aliases[{alias_index}] must be a non-empty string"
                    )
                    continue
                normalized_alias = alias.strip().casefold()
                if normalized_alias in seen_aliases:
                    errors.append(
                        f"question {display_id!r} has duplicate alias {alias!r}"
                    )
                seen_aliases.add(normalized_alias)

    for field in ("required", "onboarding_suitable", "explicit_confirmation_required"):
        if field in question and not isinstance(question.get(field), bool):
            errors.append(f"question {display_id!r}.{field} must be true or false")

    if "order" in question and (not _is_int(question.get("order")) or question.get("order") < 0):
        errors.append(f"question {display_id!r}.order must be a non-negative integer")

    sensitivity = question.get("sensitivity")
    if "sensitivity" in question and sensitivity not in SUPPORTED_SENSITIVITIES:
        errors.append(
            f"question {display_id!r} has unsupported sensitivity {sensitivity!r}; "
            f"supported: {', '.join(SUPPORTED_SENSITIVITIES)}"
        )

    reuse_policy = question.get("reuse_policy")
    if "reuse_policy" in question and reuse_policy not in SUPPORTED_REUSE_POLICIES:
        errors.append(
            f"question {display_id!r} has unsupported reuse_policy {reuse_policy!r}; "
            f"supported: {', '.join(SUPPORTED_REUSE_POLICIES)}"
        )

    if sensitivity in SENSITIVE_SENSITIVITIES:
        if question.get("explicit_confirmation_required") is not True:
            errors.append(
                f"question {display_id!r} with sensitivity {sensitivity!r} must set "
                "explicit_confirmation_required=true"
            )
        if reuse_policy != REUSE_PER_APPLICATION_CONFIRMATION:
            errors.append(
                f"question {display_id!r} with sensitivity {sensitivity!r} must use "
                f"reuse_policy={REUSE_PER_APPLICATION_CONFIRMATION!r}"
            )
    if reuse_policy == REUSE_PER_APPLICATION_CONFIRMATION \
            and question.get("explicit_confirmation_required") is not True:
        errors.append(
            f"question {display_id!r} with reuse_policy {reuse_policy!r} must set "
            "explicit_confirmation_required=true"
        )
    if reuse_policy == REUSE_REUSABLE_AFTER_APPROVAL \
            and question.get("explicit_confirmation_required") is True:
        errors.append(
            f"question {display_id!r} with reuse_policy {reuse_policy!r} must not require "
            "explicit per-application confirmation"
        )
    if sensitivity == "voluntary_demographic":
        if question.get("required") is not False:
            errors.append(
                f"question {display_id!r} is voluntary_demographic and must not be required"
            )
        if question.get("profile_source") is not None:
            errors.append(
                f"question {display_id!r} is voluntary_demographic and must not declare a "
                "profile_source"
            )

    _validate_profile_source(display_id, sensitivity, question.get("profile_source"), errors)
    _validate_choice_definitions(display_id, answer_type, question.get("choices"),
                                 sensitivity, errors)
    _validate_condition(display_id, question.get("conditional_on"), all_ids, errors)


def validate_catalog(catalog, *, source: str = "<catalog>") -> dict:
    """Validate a parsed catalog dictionary and return a defensive deep copy.

    Raises ``QuestionCatalogError`` with clear aggregated errors for malformed catalog data.
    """
    if not isinstance(catalog, dict):
        raise QuestionCatalogError(f"{source}: catalog must be a JSON object")
    errors: list[str] = []
    schema_version = catalog.get("schema_version")
    if not _is_int(schema_version):
        errors.append("schema_version must be an integer")
    elif schema_version != CATALOG_SCHEMA_VERSION:
        errors.append(
            f"unsupported schema_version {schema_version!r}; expected {CATALOG_SCHEMA_VERSION}"
        )
    catalog_version = catalog.get("catalog_version")
    if not _is_nonempty_str(catalog_version):
        errors.append("catalog_version must be a non-empty string")
    for optional_field in ("title", "description", "updated_at"):
        if optional_field in catalog and not isinstance(catalog.get(optional_field), str):
            errors.append(f"{optional_field} must be a string")

    categories = catalog.get("categories")
    category_ids: set[str] = set()
    if not isinstance(categories, list) or not categories:
        errors.append("categories must be a non-empty list")
    else:
        for index, category in enumerate(categories):
            prefix = f"categories[{index}]"
            if not isinstance(category, dict):
                errors.append(f"{prefix} must be an object")
                continue
            cid = category.get("id")
            if not _is_nonempty_str(cid):
                errors.append(f"{prefix}.id must be a non-empty string")
            elif _ID_WHITESPACE_RE.search(cid):
                errors.append(f"{prefix}.id must not contain whitespace")
            elif cid in category_ids:
                errors.append(f"duplicate category id {cid!r}")
            else:
                category_ids.add(cid)
            if "name" not in category or not _is_nonempty_str(category.get("name")):
                errors.append(f"{prefix}.name must be a non-empty string")
            if "description" in category and not isinstance(category.get("description"), str):
                errors.append(f"{prefix}.description must be a string")
            if "order" in category and (
                    not _is_int(category.get("order")) or category.get("order") < 0):
                errors.append(f"{prefix}.order must be a non-negative integer")

    questions = catalog.get("questions")
    all_ids: set[str] = set()
    if not isinstance(questions, list) or not questions:
        errors.append("questions must be a non-empty list")
    else:
        for index, question in enumerate(questions):
            if isinstance(question, dict) and _is_nonempty_str(question.get("id")):
                qid = question["id"]
                if qid in all_ids:
                    errors.append(f"duplicate question id {qid!r}")
                else:
                    all_ids.add(qid)
        for index, question in enumerate(questions):
            _validate_question(question, index, category_ids, all_ids, errors)
        # Cross-question references must be unambiguous across IDs, canonical wording,
        # aliases, and normalized equivalents. Same-question self coincidences (for example an
        # ID whose normalized form equals one of that same question's aliases) are harmless and
        # preserved for backward compatibility; collisions between different questions are not.
        reference_owners: dict[str, list[tuple[str, str, str]]] = {}
        for question in questions:
            if not isinstance(question, dict):
                continue
            qid = question.get("id") if _is_nonempty_str(question.get("id")) else ""
            refs: list[tuple[str, str]] = []
            if qid:
                refs.append(("id", qid.strip()))
            if _is_nonempty_str(question.get("question")):
                refs.append(("question", question["question"].strip()))
            aliases = question.get("aliases")
            if isinstance(aliases, list):
                for alias in aliases:
                    if _is_nonempty_str(alias):
                        refs.append(("alias", alias.strip()))
            for kind, reference in refs:
                key = _reference_key(reference)
                if not key:
                    continue
                owners = reference_owners.setdefault(key, [])
                for other_qid, other_reference, other_kind in owners:
                    if other_qid != qid:
                        errors.append(
                            f"ambiguous catalog reference {key!r}: question {qid!r} "
                            f"{kind} {reference!r} collides with question {other_qid!r} "
                            f"{other_kind} {other_reference!r}"
                        )
                        break
                    # Preserve the shipped self-canonicalization form where a question ID
                    # normalizes to one of that same question's aliases; reject other same-
                    # question normalized duplicates (e.g. punctuation-only alias variants).
                    if {kind, other_kind} != {"id", "alias"}:
                        errors.append(
                            f"duplicate normalized catalog reference {key!r} within question "
                            f"{qid!r}: {kind} {reference!r} collides with "
                            f"{other_kind} {other_reference!r}"
                        )
                        break
                owners.append((qid, reference, kind))

    # Detect conditional-question cycles after all IDs/conditions are validated.
    if isinstance(questions, list):
        graph: dict[str, str] = {}
        for question in questions:
            if not isinstance(question, dict):
                continue
            qid = question.get("id")
            condition = question.get("conditional_on")
            if _is_nonempty_str(qid) and isinstance(condition, dict):
                target = condition.get("question_id")
                if _is_nonempty_str(target) and target in all_ids and target != qid:
                    graph[qid] = target
        visiting: set[str] = set()
        visited: set[str] = set()

        def visit(node: str, trail: list[str]) -> None:
            if node in visited:
                return
            if node in visiting:
                start = trail.index(node) if node in trail else 0
                cycle = " -> ".join(trail[start:] + [node])
                errors.append(f"conditional question cycle detected: {cycle}")
                return
            visiting.add(node)
            trail.append(node)
            target = graph.get(node)
            if target:
                visit(target, trail)
            trail.pop()
            visiting.discard(node)
            visited.add(node)

        for qid in graph:
            visit(qid, [])

    if errors:
        # Preserve order but remove accidental duplicates while keeping errors readable.
        unique_errors = list(dict.fromkeys(errors))
        raise QuestionCatalogError(f"{source}: " + "; ".join(unique_errors))
    return copy.deepcopy(catalog)


def load_catalog(path=None) -> dict:
    """Load and validate the catalog JSON file (default: package question_catalog.json)."""
    catalog_path = Path(path) if path is not None else DEFAULT_CATALOG_PATH
    if not catalog_path.is_file():
        raise QuestionCatalogError(f"question catalog not found at {catalog_path}")
    try:
        stat = catalog_path.stat()
        cache_key = str(catalog_path.resolve())
        signature = (stat.st_mtime_ns, stat.st_size)
    except OSError as error:
        raise QuestionCatalogError(
            f"question catalog at {catalog_path} could not be read: {error}"
        ) from error
    with _CATALOG_CACHE_LOCK:
        cached = _CATALOG_CACHE.get(cache_key)
        if cached and cached[0] == signature[0] and cached[1] == signature[1]:
            return copy.deepcopy(cached[2])
    try:
        data = json.loads(catalog_path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as error:
        raise QuestionCatalogError(
            f"question catalog at {catalog_path} could not be read: {error}"
        ) from error
    loaded = validate_catalog(data, source=str(catalog_path))
    with _CATALOG_CACHE_LOCK:
        _CATALOG_CACHE[cache_key] = (signature[0], signature[1], copy.deepcopy(loaded))
    return copy.deepcopy(loaded)


def _reference_key(value) -> str:
    return re.sub(r"[^a-z0-9]", "", str(value or "").casefold())


def match_question_references(reference, catalog=None) -> list[dict]:
    """Return every distinct catalog question matching an ID, question text, or alias.

    Matching is deterministic and tolerant of case/whitespace/punctuation. Ambiguous callers
    must treat multiple results as fail-closed rather than choosing a weaker policy.
    """
    if not isinstance(reference, str) or not reference.strip():
        return []
    loaded = load_catalog() if catalog is None else validate_catalog(catalog)
    questions = loaded.get("questions", [])
    raw = reference.strip()
    folded = raw.casefold()
    normalized = _reference_key(raw)
    matched_ids: list[str] = []
    matched: dict[str, dict] = {}

    def add(question):
        qid = question.get("id")
        if qid in matched:
            return
        matched[qid] = copy.deepcopy(question)
        matched_ids.append(qid)

    # Exact/priority-aware collection: exact ID, exact text, exact aliases.
    for question in questions:
        if question.get("id") == raw:
            add(question)
    for question in questions:
        if str(question.get("question") or "").strip().casefold() == folded:
            add(question)
        if any(str(alias).strip().casefold() == folded
               for alias in question.get("aliases") or []):
            add(question)
    if normalized:
        for question in questions:
            if _reference_key(question.get("id")) == normalized:
                add(question)
        for question in questions:
            if _reference_key(question.get("question")) == normalized:
                add(question)
            if any(_reference_key(alias) == normalized
                   for alias in question.get("aliases") or []):
                add(question)
    return [matched[qid] for qid in matched_ids]


def match_question_reference(reference, catalog=None) -> dict | None:
    """Resolve one unambiguous catalog question by ID, question text, or alias.

    Returns a defensive copy of the single matching question, or None when there is no match
    or when the reference is ambiguous across multiple questions.
    """
    matches = match_question_references(reference, catalog=catalog)
    return matches[0] if len(matches) == 1 else None


def question_requires_restriction(question) -> bool:
    """True when catalog policy requires restricted handling/no automatic reuse."""
    if not isinstance(question, dict):
        return False
    if question.get("sensitivity") in SENSITIVE_SENSITIVITIES:
        return True
    if question.get("reuse_policy") == REUSE_PER_APPLICATION_CONFIRMATION:
        return True
    return question.get("explicit_confirmation_required") is True


def question_restriction_reason(question) -> str:
    if not isinstance(question, dict):
        return ""
    sensitivity = question.get("sensitivity")
    if sensitivity in SENSITIVE_SENSITIVITIES:
        return f"sensitivity classification '{sensitivity}'"
    if question.get("reuse_policy") == REUSE_PER_APPLICATION_CONFIRMATION:
        return "requires explicit confirmation per application"
    if question.get("explicit_confirmation_required") is True:
        return "explicit confirmation required"
    return ""


def resolve_answer_policy(question_text, *, metadata_question_id=None, catalog=None) -> dict:
    """Authoritative catalog policy for an incoming Answer Bank entry.

    Considers every candidate matching the stored question wording/alias and optional metadata
    question_id. Any restricted candidate, or any ambiguity across distinct catalog questions,
    fails closed to restricted handling.
    """
    loaded = load_catalog() if catalog is None else validate_catalog(catalog)
    text_matches = match_question_references(question_text, loaded)
    meta_matches: list[dict] = []
    if isinstance(metadata_question_id, str) and metadata_question_id.strip():
        meta_matches = match_question_references(metadata_question_id, loaded)
    combined: list[dict] = []
    seen_ids: set[str] = set()
    for item in [*text_matches, *meta_matches]:
        qid = item.get("id", "")
        if qid in seen_ids:
            continue
        seen_ids.add(qid)
        combined.append(item)
    ambiguous = len(combined) > 1
    restricted_candidates = [
        item for item in combined if question_requires_restriction(item)
    ]
    requires_restriction = bool(ambiguous or restricted_candidates)
    if restricted_candidates:
        matched = restricted_candidates[0]
    elif ambiguous:
        matched = None
    else:
        matched = combined[0] if combined else None
    if ambiguous:
        reason = "ambiguous catalog reference across multiple questions"
    elif restricted_candidates:
        reason = question_restriction_reason(restricted_candidates[0])
    else:
        reason = ""
    return {
        "catalog_question": matched,
        "question_id": matched.get("id", "") if matched else "",
        "catalog_version": str(loaded.get("catalog_version") or ""),
        "requires_restriction": requires_restriction,
        "reason": reason,
        "ambiguous": ambiguous,
        "candidate_ids": [item.get("id", "") for item in combined],
    }


def grouped_questions(catalog=None) -> list[dict]:
    """Return categories with their questions in predictable catalog order.

    Categories sort by ``order`` then original catalog position; questions sort by ``order`` then
    original position then ID. Returned structures are defensive copies.
    """
    loaded = load_catalog() if catalog is None else validate_catalog(catalog)
    categories = loaded.get("categories", [])
    questions = loaded.get("questions", [])
    indexed_questions = list(enumerate(questions))
    grouped = []
    for category_index, category in enumerate(categories):
        cid = category["id"]
        members = [
            (index, question)
            for index, question in indexed_questions
            if question.get("category_id") == cid
        ]
        members.sort(key=lambda pair: (
            pair[1].get("order", pair[0]),
            pair[0],
            pair[1].get("id", ""),
        ))
        grouped.append({
            "id": cid,
            "name": category.get("name", ""),
            "description": category.get("description", ""),
            "order": category.get("order", category_index),
            "questions": [copy.deepcopy(question) for _index, question in members],
        })
    grouped.sort(key=lambda item: (item.get("order", 10**9), item["id"]))
    return grouped


def list_questions(catalog=None) -> list[dict]:
    """Return all questions grouped/sorted predictably as a flat defensive list."""
    return [
        copy.deepcopy(question)
        for category in grouped_questions(catalog)
        for question in category["questions"]
    ]


def get_question(question_id: str, catalog=None) -> dict | None:
    """Return one catalog question by canonical ID, or None when absent."""
    for question in list_questions(catalog):
        if question.get("id") == question_id:
            return question
    return None


def catalog_summary(catalog=None) -> dict:
    """Return lightweight version/count metadata without personal answers."""
    loaded = load_catalog() if catalog is None else validate_catalog(catalog)
    return {
        "schema_version": loaded.get("schema_version"),
        "catalog_version": loaded.get("catalog_version"),
        "category_count": len(loaded.get("categories", [])),
        "question_count": len(loaded.get("questions", [])),
    }
