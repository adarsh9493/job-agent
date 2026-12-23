"""Guided questionnaire service over the Phase 1 question catalog and Answer Bank.

This module is the Phase 2 backend for:
- deterministic catalog/category/question retrieval,
- conditional-question availability,
- answer validation and persistence with optional catalog metadata,
- profile/preferences source-of-truth display and controlled updates,
- persistent skip/progress state,
- review/approval/stale-catalog inspection.

The shared catalog file is read-only. Personal answers live in the existing Answer Bank schema
v1 (optional metadata extended); skip/progress state lives in
``career/answers/questionnaire-progress.json``.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
import re
import sys
from pathlib import Path

_RUNTIME = Path(__file__).resolve().parents[1] / "runtime"
if str(_RUNTIME) not in sys.path:
    sys.path.insert(0, str(_RUNTIME))

import profile_paths  # noqa: E402
from . import (  # noqa: E402
    answer_bank_service as banks,
    preferences_service,
    profile_service,
    question_catalog_service as catalog_service,
    storage,
)

PROGRESS_SCHEMA_VERSION = 1
MAX_ANSWER_CHARS = 5000

STATE_NOT_ANSWERED = "not_answered"
STATE_NEEDS_REVIEW = "answered_needs_review"
STATE_APPROVED = "answered_approved"
STATE_FROM_PROFILE = "answered_from_profile"
STATE_SKIPPED = "skipped"
STATE_REQUIRES_CONFIRMATION = "requires_confirmation"
STATE_CONDITIONALLY_UNAVAILABLE = "conditional_unavailable"
PROGRESS_STATES = (
    STATE_NOT_ANSWERED,
    STATE_NEEDS_REVIEW,
    STATE_APPROVED,
    STATE_FROM_PROFILE,
    STATE_SKIPPED,
    STATE_REQUIRES_CONFIRMATION,
    STATE_CONDITIONALLY_UNAVAILABLE,
)
ANSWERED_STATES = frozenset({
    STATE_NEEDS_REVIEW,
    STATE_APPROVED,
    STATE_FROM_PROFILE,
    STATE_REQUIRES_CONFIRMATION,
})

PROFILE_SECTION_SOURCES = frozenset({
    "education", "experience", "skills", "projects", "certifications",
})
LIST_PREFERENCE_KEYS = frozenset(preferences_service.LIST_KEYS)
STRING_PREFERENCE_KEYS = frozenset(preferences_service.STRING_KEYS)
BOOL_PREFERENCE_KEYS = frozenset(preferences_service.BOOL_OR_NULL_KEYS)
SCALAR_PREFERENCE_KEYS = frozenset(preferences_service.SCALAR_OR_NULL_KEYS)
SINGLE_PREFERENCE_KEYS = frozenset(preferences_service.SINGLE_SELECT_KEYS)


class QuestionnaireError(ValueError):
    """Raised for malformed questionnaire/progress requests that cannot be expressed as a result."""


def _today() -> str:
    return storage.today()


def _normalise_text(value) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _question_norm(value) -> str:
    return re.sub(r"[^a-z0-9]", "", str(value or "").lower())


def _has_value(value) -> bool:
    if value is None:
        return False
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, (list, dict)):
        return bool(value)
    return True


def _format_number(number) -> str:
    if isinstance(number, bool) or not isinstance(number, (int, float)):
        return str(number)
    if isinstance(number, float) and number.is_integer():
        return str(int(number))
    return str(number)


def _to_number(value):
    if isinstance(value, bool):
        raise ValueError("boolean is not numeric")
    if isinstance(value, (int, float)):
        if isinstance(value, float) and not math.isfinite(value):
            raise ValueError("number must be finite")
        return int(value) if isinstance(value, float) and value.is_integer() else value
    if isinstance(value, str):
        text = value.strip()
        if not text:
            raise ValueError("number is empty")
        try:
            number = float(text)
        except ValueError as error:
            raise ValueError(f"{value!r} is not numeric") from error
        if not math.isfinite(number):
            raise ValueError("number must be finite")
        return int(number) if number.is_integer() else number
    raise ValueError("value must be numeric")


def _parse_range(value):
    """Parse range value into (min, max) numeric pair."""
    minimum = maximum = None
    if isinstance(value, dict):
        if "min" in value and "max" in value:
            minimum, maximum = value.get("min"), value.get("max")
        elif "minimum" in value and "maximum" in value:
            minimum, maximum = value.get("minimum"), value.get("maximum")
        else:
            raise ValueError("range object requires min and max")
    elif isinstance(value, (list, tuple)) and len(value) == 2:
        minimum, maximum = value[0], value[1]
    elif isinstance(value, str):
        match = re.fullmatch(
            r"\s*([+-]?\d+(?:\.\d+)?)\s*(?:-|–|—|to)\s*([+-]?\d+(?:\.\d+)?)\s*",
            value,
            re.IGNORECASE,
        )
        if not match:
            raise ValueError("range string must look like '100000 - 120000'")
        minimum, maximum = match.group(1), match.group(2)
    else:
        raise ValueError("range must be an object, a two-item list, or a range string")
    low = _to_number(minimum)
    high = _to_number(maximum)
    if low > high:
        raise ValueError("range minimum must not exceed maximum")
    return low, high


def _compact_choice(value) -> str:
    return re.sub(r"[^a-z0-9]", "", str(value or "").strip().casefold())


def _match_choice(value, choices, *, allow_label=True):
    if isinstance(value, str):
        wanted = value.strip()
        for choice in choices:
            if choice.get("value") == wanted:
                return choice
        if allow_label:
            folded = wanted.casefold()
            for choice in choices:
                if str(choice.get("label", "")).strip().casefold() == folded:
                    return choice
            for choice in choices:
                if str(choice.get("value", "")).strip().casefold() == folded:
                    return choice
            compact = _compact_choice(wanted)
            if compact:
                for choice in choices:
                    if _compact_choice(choice.get("value")) == compact \
                            or _compact_choice(choice.get("label")) == compact:
                        return choice
    return None


def validate_answer_value(question, value) -> dict:
    """Validate and normalize a value against a catalog question definition.

    Returns ``{"valid": bool, "errors": [...], "answer": display_string,
    "value": structured_value}``. A catalog question ID string is accepted for convenience.
    """
    if isinstance(question, str):
        loaded = catalog_service.load_catalog()
        found = next((item for item in loaded["questions"] if item["id"] == question), None)
        if found is None:
            return {"valid": False, "errors": [f"unknown question_id {question!r}"],
                    "answer": None, "value": None}
        question = found
    if not isinstance(question, dict) or not question.get("id") or not question.get("answer_type"):
        return {"valid": False, "errors": ["invalid question definition"],
                "answer": None, "value": None}
    answer_type = question.get("answer_type")
    choices = question.get("choices") or []
    errors: list[str] = []
    display = None
    structured = None
    if answer_type == "boolean":
        if isinstance(value, bool):
            structured = value
        elif isinstance(value, str):
            folded = value.strip().casefold()
            if folded in ("true", "yes", "y", "1"):
                structured = True
            elif folded in ("false", "no", "n", "0"):
                structured = False
            else:
                errors.append("boolean answer must be true/false or yes/no")
        else:
            errors.append("boolean answer must be true/false or yes/no")
        if not errors:
            display = "Yes" if structured else "No"
    elif answer_type in ("text", "location"):
        if not isinstance(value, str) or not value.strip():
            errors.append(f"{answer_type} answer must be a non-empty string")
        elif len(value.strip()) > MAX_ANSWER_CHARS:
            errors.append(f"answer must be at most {MAX_ANSWER_CHARS} characters")
        else:
            display = value.strip()
            structured = display
    elif answer_type == "numeric":
        try:
            structured = _to_number(value)
            display = _format_number(structured)
        except ValueError as error:
            errors.append(str(error))
    elif answer_type == "date":
        if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value.strip()):
            errors.append("date answer must use YYYY-MM-DD format")
        else:
            import datetime
            try:
                structured = datetime.date.fromisoformat(value.strip()).isoformat()
                display = structured
            except ValueError:
                errors.append("date answer is not a valid calendar date")
    elif answer_type == "range":
        try:
            low, high = _parse_range(value)
            structured = {"min": low, "max": high}
            display = f"{_format_number(low)} - {_format_number(high)}"
        except ValueError as error:
            errors.append(str(error))
    elif answer_type == "single_choice":
        if not isinstance(value, str) or not value.strip():
            errors.append("single_choice answer must be one of the available choice values")
        else:
            choice = _match_choice(value, choices)
            if choice is None:
                errors.append(
                    "invalid choice; allowed values: "
                    + ", ".join(str(item.get("value")) for item in choices)
                )
            else:
                structured = choice["value"]
                display = str(choice.get("label") or choice["value"])
    elif answer_type == "multi_choice":
        selected = []
        if isinstance(value, str):
            raw_items = [part.strip() for part in value.split(",") if part.strip()]
        elif isinstance(value, (list, tuple)):
            raw_items = list(value)
        else:
            raw_items = []
            errors.append("multi_choice answer must be a list of choice values")
        if not raw_items and not errors:
            errors.append("multi_choice answer must contain at least one choice")
        seen = set()
        for item in raw_items:
            if not isinstance(item, str) or not item.strip():
                errors.append("multi_choice entries must be non-empty strings")
                continue
            choice = _match_choice(item, choices)
            if choice is None:
                errors.append(f"invalid choice {item!r}")
                continue
            if choice["value"] in seen:
                continue
            seen.add(choice["value"])
            selected.append(choice)
        if not errors:
            selected.sort(key=lambda choice: next(
                index for index, catalog_choice in enumerate(choices)
                if catalog_choice.get("value") == choice.get("value")
            ))
            structured = [choice["value"] for choice in selected]
            display = ", ".join(str(choice.get("label") or choice["value"])
                               for choice in selected)
    else:
        errors.append(f"unsupported answer_type {answer_type!r}")
    if errors:
        return {"valid": False, "errors": errors, "answer": None, "value": None}
    return {"valid": True, "errors": [], "answer": display, "value": structured}


# --------------------------------------------------------------------- catalog/question retrieval
def _load_catalog(catalog=None) -> dict:
    return catalog_service.load_catalog() if catalog is None else catalog_service.validate_catalog(catalog)


def _categories_from_catalog(loaded: dict) -> list[dict]:
    categories = loaded.get("categories", [])
    indexed = list(enumerate(categories))
    indexed.sort(key=lambda pair: (
        pair[1].get("order", pair[0]), pair[0], pair[1].get("id", "")
    ))
    return [copy.deepcopy(category) for _index, category in indexed]


def list_categories(catalog=None, *, root=None) -> list[dict]:
    """Return all catalog categories in deterministic order (root is accepted/ignored)."""
    _ = root
    loaded = _load_catalog(catalog)
    questions = loaded.get("questions", [])
    result = []
    for category in _categories_from_catalog(loaded):
        cid = category["id"]
        count = sum(1 for question in questions if question.get("category_id") == cid)
        onboarding_count = sum(
            1 for question in questions
            if question.get("category_id") == cid and question.get("onboarding_suitable") is True
        )
        item = dict(category)
        item["question_count"] = count
        item["onboarding_question_count"] = onboarding_count
        result.append(item)
    return result


def _read_progress(root=None) -> tuple[dict, str | None]:
    path = profile_paths.questionnaire_progress_path(root)
    empty = {
        "schema_version": PROGRESS_SCHEMA_VERSION,
        "catalog_version": "",
        "updated_at": "",
        "skipped": {},
    }
    if not path.is_file():
        return empty, None
    data = storage.read_json(path, default=None)
    if not isinstance(data, dict):
        return empty, "questionnaire progress file is unreadable; left untouched"
    version = data.get("schema_version", PROGRESS_SCHEMA_VERSION)
    if version != PROGRESS_SCHEMA_VERSION or isinstance(version, bool):
        return empty, f"unsupported questionnaire progress schema_version: {version!r}"
    skipped = data.get("skipped", {})
    if skipped is None:
        skipped = {}
    if not isinstance(skipped, dict):
        return empty, "questionnaire progress skipped map is malformed; left untouched"
    cleaned = {}
    for question_id, info in skipped.items():
        if not isinstance(question_id, str) or not question_id:
            return empty, "questionnaire progress contains invalid skipped question IDs"
        if info is None:
            info = {}
        if not isinstance(info, dict):
            return empty, "questionnaire progress contains malformed skipped metadata"
        cleaned[question_id] = copy.deepcopy(info)
    return {
        "schema_version": PROGRESS_SCHEMA_VERSION,
        "catalog_version": str(data.get("catalog_version") or ""),
        "updated_at": str(data.get("updated_at") or ""),
        "skipped": cleaned,
    }, None


def _confirmation_signal(*, confirm=None, confirmed=None, explicit_confirmation=None,
                         confirmation=None) -> tuple[bool, dict | None]:
    values = []
    for name, value in (
        ("confirm", confirm),
        ("confirmed", confirmed),
        ("explicit_confirmation", explicit_confirmation),
        ("confirmation", confirmation),
    ):
        if value is None:
            continue
        if not isinstance(value, bool):
            return False, {
                "ok": False,
                "code": "invalid_confirmation",
                "error": f"{name} must be true or false",
            }
        values.append(value)
    if values and len(set(values)) > 1:
        return False, {
            "ok": False,
            "code": "invalid_confirmation",
            "error": "conflicting confirmation flags",
        }
    return (bool(values[0]) if values else False), None


def _structured_source_mapping_supported(question: dict, source: str) -> bool:
    """Structured profile lists may only back free-text answers without inference."""
    if source not in PROFILE_SECTION_SOURCES:
        return True
    return question.get("answer_type") == "text"


def _progress_payload(skipped: dict, catalog_version: str) -> dict:
    return {
        "schema_version": PROGRESS_SCHEMA_VERSION,
        "catalog_version": catalog_version,
        "updated_at": _today(),
        "skipped": copy.deepcopy(skipped),
    }


def _mutate_skipped(root, catalog_version, mutator):
    path = profile_paths.questionnaire_progress_path(root)
    try:
        with storage.file_lock(path):
            current, error = _read_progress(root)
            if error:
                return False, error
            skipped = copy.deepcopy(current["skipped"])
            mutator(skipped)
            storage.write_json(path, _progress_payload(skipped, catalog_version))
    except storage.LockTimeoutError as error:
        return False, str(error)
    return True, None


class _Context:
    def __init__(self, root, catalog):
        self.root = root
        self.catalog = _load_catalog(catalog)
        self.catalog_version = str(self.catalog.get("catalog_version") or "")
        self.categories = _categories_from_catalog(self.catalog)
        self.questions = self.catalog.get("questions", [])
        self.questions_by_id = {question["id"]: question for question in self.questions}
        self.warnings: list[str] = []

        bank_summary = banks.summary(root=root, validate_conditions=False)
        self.bank_valid = bank_summary.get("status") != "Invalid"
        if not self.bank_valid:
            self.warnings.append("answer bank is invalid; existing file left untouched")
        self.bank_entries = (
            banks.list_answers(root=root, include_answers=True, validate_conditions=False)
            if self.bank_valid else []
        )
        self.entries_by_qid: dict[str, list[dict]] = {}
        for entry in self.bank_entries:
            qid = entry.get("question_id", "")
            if qid:
                self.entries_by_qid.setdefault(qid, []).append(entry)

        self.progress, progress_error = _read_progress(root)
        if progress_error:
            self.warnings.append(progress_error)
        self.progress_valid = progress_error is None
        self.progress_error = progress_error
        self.skipped = self.progress.get("skipped", {}) if self.progress_valid else {}

        self.profile_read = profile_service.read_profile(root)
        self.profile_valid = bool(
            self.profile_read.get("exists") and self.profile_read.get("valid")
        )
        if self.profile_read.get("exists") and not self.profile_valid:
            self.warnings.append("profile.json is invalid; authoritative profile values are unavailable")
        self.profile = self.profile_read.get("profile") if self.profile_valid else None
        self.preferences = (
            preferences_service.load_preferences(root) if self.profile_valid else {}
        )
        if self.profile_valid:
            self.warnings.extend(
                preferences_service.employment_type_review_warnings(self.preferences)
            )
            for question in self.questions:
                source = question.get("profile_source")
                if source in PROFILE_SECTION_SOURCES and not _structured_source_mapping_supported(
                    question, source
                ):
                    self.warnings.append(
                        f"profile.{source} is structured list data and cannot populate "
                        f"{question['id']} ({question.get('answer_type')}) without inference; "
                        "answer left unanswered"
                    )

    def find_bank_entry(self, question: dict):
        """Return (entry, match_type, duplicate_keys) for one catalog question."""
        qid = question["id"]
        matches = self.entries_by_qid.get(qid, [])
        if matches:
            ordered = sorted(matches, key=lambda item: str(item.get("question", "")).casefold())
            return ordered[0], "question_id", [item.get("question", "") for item in ordered[1:]]
        exact = next(
            (entry for entry in self.bank_entries
             if entry.get("question") == question["question"]),
            None,
        )
        if exact is not None:
            return exact, "question_text", []
        wanted = {_question_norm(question["question"])}
        wanted.update(_question_norm(alias) for alias in question.get("aliases", []))
        alias_matches = [
            entry for entry in self.bank_entries
            if _question_norm(entry.get("question", "")) in wanted
        ]
        if alias_matches:
            ordered = sorted(alias_matches, key=lambda item: str(item.get("question", "")).casefold())
            return ordered[0], "alias", [item.get("question", "") for item in ordered[1:]]
        return None, "", []


def _source_origin(profile_source: str) -> str:
    if not profile_source:
        return ""
    if profile_source.startswith("identity."):
        return "profile"
    if profile_source.startswith("preferences."):
        return "preferences"
    if profile_source in PROFILE_SECTION_SOURCES:
        return "profile"
    return ""


def _format_source_display(question: dict, origin: str, raw) -> str:
    if origin == "preferences":
        source = question.get("profile_source")
        if source == "preferences.employment_types" and isinstance(raw, list):
            raw = [
                preferences_service.normalize_employment_type(item)
                if isinstance(item, str) else item
                for item in raw
            ]
        elif source == "preferences.employment_type_preference" and isinstance(raw, str):
            raw = preferences_service.normalize_employment_type_preference(raw) or raw
    if isinstance(raw, list):
        if origin == "profile" and question.get("answer_type") in ("single_choice", "multi_choice"):
            # Profile education/certification lists are not choice values; preserve readable entries.
            parts = []
            for item in raw:
                if isinstance(item, dict):
                    parts.append(" | ".join(
                        str(item.get(key) or "").strip()
                        for key in ("title", "employer", "dates")
                        if str(item.get(key) or "").strip()
                    ))
                else:
                    parts.append(str(item))
            return "; ".join(part for part in parts if part)
        if question.get("answer_type") in ("single_choice", "multi_choice"):
            choices = {choice.get("value"): choice.get("label", choice.get("value"))
                       for choice in question.get("choices", []) or []}
            return ", ".join(str(choices.get(item, item)) for item in raw)
        parts = []
        for item in raw:
            if isinstance(item, dict):
                parts.append(" | ".join(
                    str(item.get(key) or "").strip()
                    for key in ("title", "employer", "dates")
                    if str(item.get(key) or "").strip()
                ))
            else:
                parts.append(str(item))
        return "; ".join(part for part in parts if part)
    if isinstance(raw, bool):
        return "Yes" if raw else "No"
    if question.get("answer_type") == "single_choice":
        for choice in question.get("choices", []) or []:
            if choice.get("value") == raw:
                return str(choice.get("label") or raw)
    return str(raw)


def _source_value(question: dict, ctx: _Context) -> dict:
    source = question.get("profile_source")
    if not source:
        return {
            "managed": False, "origin": "", "profile_source": "",
            "available": False, "present": False, "value": None, "display_value": "",
            "authoritative_source": "", "error": "", "mapping_supported": True,
        }
    origin = _source_origin(source)
    info = {
        "managed": True,
        "origin": origin,
        "profile_source": source,
        "available": False,
        "present": False,
        "value": None,
        "display_value": "",
        "authoritative_source": source,
        "error": "",
        "mapping_supported": True,
    }
    if question.get("sensitivity") in catalog_service.SENSITIVE_SENSITIVITIES:
        info["mapping_supported"] = False
        info["error"] = "restricted questions cannot use profile or preference sources"
        return info
    if not ctx.profile_valid:
        info["error"] = (
            "profile.json is missing" if not ctx.profile_read.get("exists")
            else "profile.json is invalid"
        )
        return info
    if origin == "profile":
        info["available"] = True
        if source.startswith("identity."):
            field = source.split(".", 1)[1]
            identity = ctx.profile.get("identity") if isinstance(ctx.profile.get("identity"), dict) else {}
            raw = identity.get(field)
            if _has_value(raw):
                info["present"] = True
                info["value"] = str(raw).strip()
                info["display_value"] = str(raw).strip()
            return info
        if source in PROFILE_SECTION_SOURCES:
            raw = ctx.profile.get(source)
            if isinstance(raw, list) and raw:
                if not _structured_source_mapping_supported(question, source):
                    info["mapping_supported"] = False
                    info["error"] = (
                        f"profile.{source} is structured list data and cannot populate "
                        f"{question.get('answer_type')} answer without inference"
                    )
                    return info
                display = _format_source_display(question, origin, raw)
                info["present"] = True
                info["value"] = display
                info["display_value"] = display
            return info
        info["error"] = f"unknown profile source {source!r}"
        return info
    if origin == "preferences":
        info["available"] = True
        key = source.split(".", 1)[1]
        raw = ctx.preferences.get(key)
        if _has_value(raw):
            info["present"] = True
            normalized_raw = raw
            if source == "preferences.employment_types" and isinstance(raw, list):
                normalized_raw = [
                    preferences_service.normalize_employment_type(item)
                    if isinstance(item, str) else item
                    for item in raw
                ]
            elif source == "preferences.employment_type_preference" and isinstance(raw, str):
                normalized_raw = (
                    preferences_service.normalize_employment_type_preference(raw) or raw
                )
            info["value"] = copy.deepcopy(normalized_raw)
            info["display_value"] = _format_source_display(question, origin, raw)
        return info
    info["error"] = f"unknown profile source {source!r}"
    return info


def _condition_value(question: dict, ctx: _Context):
    source = _source_value(question, ctx)
    if source["present"]:
        return _coerce_condition_value(question, source["value"])
    entry, _match, _dupes = ctx.find_bank_entry(question)
    if entry is not None:
        raw = entry.get("structured_value") if "structured_value" in entry else entry.get("answer")
        return _coerce_condition_value(question, raw)
    return None


def _coerce_condition_value(question: dict, raw):
    if raw is None:
        return None
    answer_type = question.get("answer_type")
    if answer_type == "boolean":
        if isinstance(raw, bool):
            return raw
        if isinstance(raw, str):
            folded = raw.strip().casefold()
            if folded in ("yes", "true", "1", "y"):
                return True
            if folded in ("no", "false", "0", "n"):
                return False
        return raw
    if answer_type == "multi_choice" and isinstance(raw, str):
        return [part.strip() for part in raw.split(",") if part.strip()]
    if answer_type == "range" and isinstance(raw, dict):
        return raw
    return raw


def _values_equal(left, right) -> bool:
    if isinstance(left, bool) or isinstance(right, bool):
        def as_bool(value):
            if isinstance(value, bool):
                return value
            if isinstance(value, str):
                folded = value.strip().casefold()
                if folded in ("yes", "true", "1", "y"):
                    return True
                if folded in ("no", "false", "0", "n"):
                    return False
            return value
        return as_bool(left) == as_bool(right)
    if isinstance(left, (int, float)) and not isinstance(left, bool) \
            and isinstance(right, (int, float)) and not isinstance(right, bool):
        return float(left) == float(right)
    if isinstance(left, list) and isinstance(right, list):
        return {str(item).casefold() for item in left} == {str(item).casefold() for item in right}
    if isinstance(left, str) and isinstance(right, str):
        return left.strip().casefold() == right.strip().casefold()
    return left == right


def condition_satisfied(question: dict, ctx: _Context) -> bool:
    condition = question.get("conditional_on")
    if not condition:
        return True
    target_id = condition.get("question_id")
    target_question = ctx.questions_by_id.get(target_id)
    if target_question is None:
        return False
    actual = _condition_value(target_question, ctx)
    if "operator" in condition:
        operator = condition.get("operator")
        expected = condition.get("value")
    else:
        operator = next((key for key in ("equals", "not_equals", "in", "answered")
                         if key in condition), None)
        expected = condition.get(operator) if operator else None
    if operator == "answered":
        return (actual is not None) == (bool(expected) if isinstance(expected, bool) else True)
    if actual is None:
        return False
    if operator == "equals":
        return _values_equal(actual, expected)
    if operator == "not_equals":
        return not _values_equal(actual, expected)
    if operator == "in":
        if not isinstance(expected, list):
            return False
        if isinstance(actual, list):
            return all(
                any(_values_equal(item, candidate) for candidate in expected)
                for item in actual
            )
        return any(_values_equal(actual, candidate) for candidate in expected)
    return False


def question_is_available(question_id: str, root=None, catalog=None) -> bool:
    ctx = _Context(root, catalog)
    question = ctx.questions_by_id.get(question_id)
    return bool(question and condition_satisfied(question, ctx))


def _approval_dependency_for_question(question: dict, ctx: _Context) -> dict | None:
    """Return an approval dependency bound to the current parent condition value/state."""
    condition = question.get("conditional_on")
    if not isinstance(condition, dict):
        return None
    parent_id = condition.get("question_id")
    parent = ctx.questions_by_id.get(parent_id)
    actual = _condition_value(parent, ctx) if parent is not None else None
    payload = {
        "condition": condition,
        "parent_question_id": parent_id,
        "value": actual,
    }
    encoded = json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str
    ).encode("utf-8")
    return {
        "parent_question_id": parent_id,
        "condition_satisfied": bool(condition_satisfied(question, ctx)),
        "parent_value_fingerprint": hashlib.sha256(encoded).hexdigest(),
        "catalog_version": ctx.catalog_version,
    }


def _stored_dependency_matches(stored, current: dict | None) -> bool:
    if not isinstance(stored, dict) or not isinstance(current, dict):
        return False
    return bool(
        current.get("condition_satisfied") is True
        and stored.get("parent_question_id") == current.get("parent_question_id")
        and stored.get("parent_value_fingerprint") == current.get("parent_value_fingerprint")
        and stored.get("catalog_version") == current.get("catalog_version")
        and stored.get("condition_satisfied") is True
    )


def _conditional_entry_approval_valid(question: dict, entry: dict, ctx: _Context) -> bool:
    if not question.get("conditional_on"):
        return True
    current = _approval_dependency_for_question(question, ctx)
    stored = entry.get("approval_dependency") if isinstance(entry, dict) else None
    return _stored_dependency_matches(stored, current)


def approval_condition_dependency(question_id: str, root=None, catalog=None) -> dict | None:
    """Public dependency snapshot used when approving a conditional Answer Bank entry."""
    ctx = _Context(root, catalog)
    question = ctx.questions_by_id.get(question_id)
    if question is None or not question.get("conditional_on"):
        return None
    return _approval_dependency_for_question(question, ctx)


def conditional_approval_status(question_id: str, entry: dict, root=None,
                                catalog=None) -> dict:
    """Independently validate conditional availability and stored approval dependency."""
    ctx = _Context(root, catalog)
    question = ctx.questions_by_id.get(question_id)
    if question is None:
        return {"valid": False, "condition_satisfied": False, "dependency_valid": False,
                "reason": "unknown conditional question"}
    if not question.get("conditional_on"):
        return {"valid": True, "condition_satisfied": True, "dependency_valid": True,
                "reason": ""}
    satisfied = bool(condition_satisfied(question, ctx))
    current = _approval_dependency_for_question(question, ctx)
    stored = entry.get("approval_dependency") if isinstance(entry, dict) else None
    dependency_valid = _stored_dependency_matches(stored, current)
    if not satisfied:
        reason = "conditional prerequisite not satisfied"
    elif not dependency_valid:
        reason = "conditional approval dependency changed or missing"
    else:
        reason = ""
    return {
        "valid": bool(satisfied and dependency_valid),
        "condition_satisfied": satisfied,
        "dependency_valid": dependency_valid,
        "reason": reason,
    }


def conditional_approval_valid(question_id: str, entry: dict, root=None,
                               catalog=None) -> bool:
    return bool(conditional_approval_status(
        question_id, entry, root=root, catalog=catalog
    ).get("valid"))


def conditional_approval_revocations(root=None, catalog=None) -> dict:
    """Return Answer Bank keys whose approved dependency/condition is no longer valid."""
    ctx = _Context(root, catalog)
    if not ctx.bank_valid:
        return {"ok": False, "code": "answer_bank_invalid", "keys": [],
                "reasons": {}, "failed": []}
    keys = []
    reasons = {}
    for question in ctx.questions:
        if not question.get("conditional_on"):
            continue
        entry, _match_type, _dupes = ctx.find_bank_entry(question)
        if entry is None or entry.get("status") != banks.STATUS_APPROVED:
            continue
        if _conditional_entry_approval_valid(question, entry, ctx):
            continue
        satisfied = condition_satisfied(question, ctx)
        reason = ("conditional prerequisite not satisfied" if not satisfied
                  else "conditional approval dependency changed or missing")
        keys.append(entry["question"])
        reasons[entry["question"]] = reason
    return {"ok": True, "keys": keys, "reasons": reasons, "failed": []}


# --------------------------------------------------------------------- questionnaire retrieval
def _merge_question_state(question: dict, state: dict) -> dict:
    merged = copy.deepcopy(question)
    merged.update(copy.deepcopy(state))
    merged["state"] = copy.deepcopy(state)
    return merged


def _entry_stale_reasons(question: dict, entry: dict, catalog_version: str) -> list[str]:
    reasons: list[str] = []
    if not entry:
        return reasons
    if entry.get("question_id"):
        if str(entry.get("catalog_version") or "") != catalog_version:
            reasons.append("catalog_version_changed")
        comparisons = (
            ("category", question.get("category_id")),
            ("answer_type", question.get("answer_type")),
            ("sensitivity", question.get("sensitivity")),
            ("reuse_policy", question.get("reuse_policy")),
        )
        for field, expected in comparisons:
            if field in entry and entry.get(field) != expected:
                reasons.append(f"{field}_changed")
        if "explicit_confirmation_required" in entry \
                and entry.get("explicit_confirmation_required") is not question.get(
                    "explicit_confirmation_required"):
            reasons.append("explicit_confirmation_required_changed")
        stored_value = entry.get("structured_value") if "structured_value" in entry \
            else entry.get("answer")
        validation = validate_answer_value(question, stored_value)
        if not validation["valid"]:
            reasons.append("answer_value_not_valid_for_current_catalog")
    return list(dict.fromkeys(reasons))


def _state_for_question(question: dict, ctx: _Context) -> dict:
    qid = question["id"]
    source = _source_value(question, ctx)
    entry, match_type, duplicate_keys = ctx.find_bank_entry(question)
    stale_reasons = _entry_stale_reasons(question, entry, ctx.catalog_version) if entry else []
    policy_requires_confirmation = (
        question.get("sensitivity") in catalog_service.SENSITIVE_SENSITIVITIES
        or question.get("reuse_policy") == catalog_service.REUSE_PER_APPLICATION_CONFIRMATION
        or question.get("explicit_confirmation_required") is True
    )
    available = condition_satisfied(question, ctx)
    state = {
        "question_id": qid,
        "question": question["question"],
        "category_id": question["category_id"],
        "answer_type": question["answer_type"],
        "sensitivity": question["sensitivity"],
        "reuse_policy": question["reuse_policy"],
        "explicit_confirmation_required": question["explicit_confirmation_required"],
        "onboarding_suitable": question["onboarding_suitable"],
        "required": question["required"],
        "profile_source": question.get("profile_source"),
        "available": available,
        "conditional_on": copy.deepcopy(question.get("conditional_on")),
        "status": STATE_NOT_ANSWERED,
        "state": STATE_NOT_ANSWERED,
        "answered": False,
        "skipped": False,
        "requires_review": False,
        "requires_confirmation": False,
        "approved": False,
        "origin": "",
        "source": "",
        "answer_source": "",
        "answer_status": "",
        "answer": "",
        "value": None,
        "structured_value": None,
        "display_value": "",
        "answer_bank_question": "",
        "catalog_version": ctx.catalog_version,
        "catalog_aligned": True,
        "stale_reasons": [],
        "from_source_of_truth": False,
        "authoritative_source": "",
        "source_of_truth": question.get("profile_source") or "",
        "source_mapping_supported": bool(source.get("mapping_supported", True)),
        "source_mapping_error": (
            source.get("error", "") if not source.get("mapping_supported", True) else ""
        ),
        "conditional_invalid": False,
        "reusable": False,
        "approval_status": "",
        "approval_valid": False,
        "approval_fingerprint": "",
        "approval_version": None,
        "approval_id": "",
        "approval": None,
        "approval_invalid_reason": "",
        "explicitly_confirmed": False,
        "approval_dependency_valid": True,
        "existing_value": None,
        "duplicate_answer_entries": list(duplicate_keys),
        "reason": "",
    }
    if source.get("managed") and not source.get("mapping_supported", True):
        state["reason"] = str(source.get("error") or "unsupported source mapping")
    if source["present"]:
        state.update({
            "status": STATE_FROM_PROFILE,
            "state": STATE_FROM_PROFILE,
            "answered": True,
            "origin": source["origin"],
            "source": source["origin"],
            "answer_source": source["origin"],
            "answer_status": "source_of_truth",
            "answer": source["display_value"],
            "value": copy.deepcopy(source["value"]),
            "structured_value": copy.deepcopy(source["value"]),
            "display_value": source["display_value"],
            "existing_value": copy.deepcopy(source["value"]),
            "answer_bank_question": entry.get("question", "") if entry else "",
            "from_source_of_truth": True,
            "authoritative_source": source["authoritative_source"],
        })
        from . import unified_answer_service
        profile_state = {
            "origin": source["origin"],
            "source": source["origin"],
            "display_value": source["display_value"],
            "answer": source["display_value"],
            "value": copy.deepcopy(source["value"]),
            "structured_value": copy.deepcopy(source["value"]),
            "from_source_of_truth": True,
            "answered": True,
            "source_mapping_supported": True,
            "available": available,
        }
        profile_record = unified_answer_service.profile_approval_state(
            question, profile_state, root=ctx.root, catalog=ctx.catalog
        )
        state.update({
            "approval_status": profile_record.get("approval_status", ""),
            "approval_valid": bool(profile_record.get("approval_valid")),
            "approval_fingerprint": profile_record.get("approval_fingerprint", ""),
            "approval_version": profile_record.get("approval_version"),
            "approval_id": profile_record.get("approval_id", ""),
            "approval": copy.deepcopy(profile_record.get("approval")),
            "approval_invalid_reason": profile_record.get("approval_invalid_reason", ""),
            "approved": bool(profile_record.get("approved")),
            "reusable": bool(profile_record.get("reusable")),
        })
    elif entry is not None and entry.get("answer") is not None:
        bank_status = entry.get("status", banks.STATUS_NEEDS_REVIEW)
        if bank_status == banks.STATUS_RESTRICTED:
            state.update({
                "status": STATE_REQUIRES_CONFIRMATION,
                "state": STATE_REQUIRES_CONFIRMATION,
                "requires_review": True,
                "requires_confirmation": True,
            })
        elif bank_status == banks.STATUS_APPROVED:
            state.update({
                "status": STATE_APPROVED,
                "state": STATE_APPROVED,
                "approved": True,
            })
        else:
            state.update({
                "status": STATE_NEEDS_REVIEW,
                "state": STATE_NEEDS_REVIEW,
                "requires_review": True,
            })
        stored_value = entry.get("structured_value") if "structured_value" in entry \
            else entry.get("answer")
        state.update({
            "answered": True,
            "origin": "answer_bank",
            "source": entry.get("source", banks.SOURCE_MANUAL),
            "answer_source": entry.get("source", banks.SOURCE_MANUAL),
            "answer_status": bank_status,
            "answer": entry.get("answer", ""),
            "value": copy.deepcopy(stored_value),
            "structured_value": copy.deepcopy(stored_value),
            "display_value": entry.get("answer", ""),
            "answer_bank_question": entry.get("question", ""),
            "catalog_version": entry.get("catalog_version") or ctx.catalog_version,
            "explicitly_confirmed": bool(entry.get("confirmed_at")),
            "approval_status": entry.get("approval_status", ""),
            "approval_valid": bool(entry.get("approval_valid")),
            "approval_fingerprint": entry.get("approval_fingerprint", ""),
            "approval_version": entry.get("approval_version"),
            "approval_id": entry.get("approval_id", ""),
            "approval": copy.deepcopy(entry.get("approval")),
            "approval_invalid_reason": entry.get("approval_invalid_reason", ""),
            "reason": entry.get("reason", ""),
        })
        if state["status"] == STATE_APPROVED:
            state["reusable"] = bool(entry.get("reusable", True))
            if question.get("conditional_on") and available:
                if not _conditional_entry_approval_valid(question, entry, ctx):
                    state.update({
                        "status": STATE_NEEDS_REVIEW,
                        "state": STATE_NEEDS_REVIEW,
                        "approved": False,
                        "reusable": False,
                        "requires_review": True,
                        "conditional_invalid": True,
                        "approval_dependency_valid": False,
                        "reason": (
                            "conditional approval dependency changed or missing; renewed "
                            "approval required"
                        ),
                    })
                    stale_reasons = list(stale_reasons)
                    stale_reasons.append("conditional_approval_dependency_changed")
        elif question.get("conditional_on") and state["answered"] \
                and entry.get("approval_status") == "invalidated":
            state.update({
                "conditional_invalid": True,
                "approval_dependency_valid": False,
            })
            stale_reasons = list(stale_reasons)
            stale_reasons.append("conditional_approval_dependency_changed")
    elif qid in ctx.skipped:
        info = ctx.skipped.get(qid) or {}
        state.update({
            "status": STATE_SKIPPED,
            "state": STATE_SKIPPED,
            "skipped": True,
            "skipped_at": info.get("skipped_at", ""),
        })
    if question.get("conditional_on") and not available and state["answered"]:
        stored_status = state["status"]
        stored_requires_confirmation = state["requires_confirmation"]
        state.update({
            "status": STATE_CONDITIONALLY_UNAVAILABLE,
            "state": STATE_CONDITIONALLY_UNAVAILABLE,
            "answered": True,
            "approved": False,
            "requires_review": True,
            "requires_confirmation": False,
            "reusable": False,
            "conditional_invalid": True,
            "approval_dependency_valid": False,
            "stored_status": stored_status,
            "stored_requires_confirmation": stored_requires_confirmation,
            "reason": (
                "conditional prerequisite is not currently satisfied; stored answer is "
                "preserved for review and requires renewed approval or confirmation"
            ),
        })
        stale_reasons = list(stale_reasons)
        stale_reasons.append("conditional_prerequisite_not_satisfied")
        if stored_status == STATE_APPROVED:
            stale_reasons.append("conditional_approval_invalidated")
    if stale_reasons:
        state["catalog_aligned"] = False
        state["stale_reasons"] = list(dict.fromkeys(stale_reasons))
    return state


def get_question_state(question_id: str, root=None, catalog=None) -> dict | None:
    """Return the questionnaire state for one canonical question ID, or None."""
    ctx = _Context(root, catalog)
    question = ctx.questions_by_id.get(question_id)
    if question is None:
        return None
    return _state_for_question(question, ctx)


def get_question(question_id: str, root=None, catalog=None, *, include_state=True) -> dict | None:
    """Return a catalog question (with current questionnaire state by default), or None."""
    ctx = _Context(root, catalog)
    question = ctx.questions_by_id.get(question_id)
    if question is None:
        return None
    if not include_state:
        return copy.deepcopy(question)
    return _merge_question_state(question, _state_for_question(question, ctx))


def get_catalog_question(question_id: str, catalog=None) -> dict | None:
    """Return the raw catalog definition only (no personal state)."""
    return catalog_service.get_question(question_id, _load_catalog(catalog))


def answer_bank_entry_is_catalog_linked(entry, catalog=None) -> bool:
    """Return True when a saved Answer Bank entry matches any canonical catalog question.

    Classification uses the shared catalog matching rules: stored metadata question_id,
    canonical question text, normalized text, and aliases. Ambiguous matches are treated
    as catalog-linked (fail closed) so they are never duplicated in the legacy manager.
    """
    if not isinstance(entry, dict):
        return False
    loaded = _load_catalog(catalog)
    references = []
    question_id = entry.get("question_id")
    if isinstance(question_id, str) and question_id.strip():
        references.append(question_id.strip())
    question = entry.get("question")
    if isinstance(question, str) and question.strip():
        references.append(question.strip())
    for reference in references:
        if catalog_service.match_question_references(reference, loaded):
            return True
    return False


def _grouped_from_context(ctx: _Context, *, onboarding_only: bool, apply_conditions: bool,
                          include_empty: bool = True) -> list[dict]:
    grouped = []
    for category in ctx.categories:
        cid = category["id"]
        questions = []
        for question in ctx.questions:
            if question.get("category_id") != cid:
                continue
            if onboarding_only and question.get("onboarding_suitable") is not True:
                continue
            if apply_conditions and not condition_satisfied(question, ctx):
                continue
            state = _state_for_question(question, ctx)
            questions.append(_merge_question_state(question, state))
        questions.sort(key=lambda item: (
            item.get("order", 0), item.get("id", "")
        ))
        if not questions and not include_empty:
            continue
        grouped.append({
            "id": cid,
            "name": category.get("name", ""),
            "description": category.get("description", ""),
            "order": category.get("order", 0),
            "questions": questions,
        })
    grouped.sort(key=lambda item: (item.get("order", 0), item["id"]))
    return grouped


def grouped_questions(root=None, *, onboarding_only=False, apply_conditions=True,
                      include_empty=True, catalog=None) -> list[dict]:
    """Return categories with questions in deterministic order and current state."""
    ctx = _Context(root, catalog)
    return _grouped_from_context(
        ctx, onboarding_only=onboarding_only, apply_conditions=apply_conditions,
        include_empty=include_empty,
    )


def category_questions(category_id: str, root=None, *, onboarding_only=False,
                       apply_conditions=True, catalog=None) -> list[dict]:
    """Return the questions for one category (with current state), in deterministic order."""
    ctx = _Context(root, catalog)
    if category_id not in {category["id"] for category in ctx.categories}:
        raise QuestionnaireError(f"unknown questionnaire category {category_id!r}")
    question_ids = [
        question["id"] for question in ctx.questions
        if question.get("category_id") == category_id
    ]
    results = []
    for question in ctx.questions:
        if question.get("category_id") != category_id:
            continue
        if onboarding_only and question.get("onboarding_suitable") is not True:
            continue
        if apply_conditions and not condition_satisfied(question, ctx):
            continue
        results.append(_merge_question_state(question, _state_for_question(question, ctx)))
    results.sort(key=lambda item: (item.get("order", 0), item.get("id", "")))
    _ = question_ids
    return results


def onboarding_questions(root=None, *, catalog=None, apply_conditions=True) -> list[dict]:
    """Return onboarding-suitable questions grouped by category."""
    return grouped_questions(
        root, onboarding_only=True, apply_conditions=apply_conditions,
        include_empty=False, catalog=catalog,
    )


# --------------------------------------------------------------------- progress
def _stale_entries(ctx: _Context) -> list[dict]:
    stale = []
    for entry in sorted(ctx.bank_entries, key=lambda item: str(item.get("question", "")).casefold()):
        reasons: list[str] = []
        qid = entry.get("question_id", "")
        question = ctx.questions_by_id.get(qid) if qid else None
        if qid and question is None:
            reasons.append("question_id_not_in_catalog")
        if question is None and entry.get("question"):
            try:
                question = catalog_service.match_question_reference(
                    entry.get("question"), ctx.catalog
                )
            except Exception:
                question = None
        if question is not None:
            reasons.extend(_entry_stale_reasons(question, entry, ctx.catalog_version))
            if question.get("conditional_on"):
                if not condition_satisfied(question, ctx):
                    reasons.append("conditional_prerequisite_not_satisfied")
                if (entry.get("status") == banks.STATUS_APPROVED
                        or entry.get("approval_status") == "invalidated") \
                        and not _conditional_entry_approval_valid(question, entry, ctx):
                    reasons.append("conditional_approval_dependency_changed")
        if reasons:
            stale.append({
                "question_key": entry.get("question", ""),
                "question_id": qid or (question or {}).get("id", ""),
                "question": entry.get("question", ""),
                "answer": entry.get("answer", ""),
                "status": entry.get("status", ""),
                "catalog_version": entry.get("catalog_version", ""),
                "reasons": list(dict.fromkeys(reasons)),
            })
    return stale


def _progress_from_context(ctx: _Context, *, onboarding_only: bool,
                           apply_conditions: bool) -> dict:
    counts = {state: 0 for state in PROGRESS_STATES}
    category_counts: dict[str, dict] = {
        category["id"]: {"total": 0, **{state: 0 for state in PROGRESS_STATES}}
        for category in ctx.categories
    }
    states = []
    total = 0
    for question in ctx.questions:
        if onboarding_only and question.get("onboarding_suitable") is not True:
            continue
        if apply_conditions and not condition_satisfied(question, ctx):
            continue
        state = _state_for_question(question, ctx)
        status = state["status"]
        counts[status] = counts.get(status, 0) + 1
        total += 1
        category_bucket = category_counts.setdefault(
            question["category_id"], {"total": 0, **{item: 0 for item in PROGRESS_STATES}}
        )
        category_bucket["total"] += 1
        category_bucket[status] = category_bucket.get(status, 0) + 1
        states.append(state)
    answered_count = sum(counts[state] for state in ANSWERED_STATES)
    ready_count = counts[STATE_APPROVED] + counts[STATE_FROM_PROFILE]
    complete = total > 0 and ready_count == total and not (
        counts[STATE_NEEDS_REVIEW] or counts[STATE_REQUIRES_CONFIRMATION]
        or counts[STATE_SKIPPED] or counts[STATE_NOT_ANSWERED]
        or counts[STATE_CONDITIONALLY_UNAVAILABLE]
    )
    categories = []
    for category in ctx.categories:
        bucket = category_counts.get(category["id"], {"total": 0})
        item = {
            "id": category["id"],
            "name": category.get("name", ""),
            "order": category.get("order", 0),
            "total": bucket.get("total", 0),
            "answered": sum(bucket.get(state, 0) for state in ANSWERED_STATES),
            "counts": {state: bucket.get(state, 0) for state in PROGRESS_STATES},
        }
        categories.append(item)
    categories.sort(key=lambda item: (item.get("order", 0), item["id"]))
    return {
        "schema_version": PROGRESS_SCHEMA_VERSION,
        "catalog_version": ctx.catalog_version,
        "total": total,
        "answered": answered_count,
        "ready_count": ready_count,
        "not_answered": counts[STATE_NOT_ANSWERED],
        "skipped": counts[STATE_SKIPPED],
        "answered_needs_review": counts[STATE_NEEDS_REVIEW],
        "answered_approved": counts[STATE_APPROVED],
        "answered_from_profile": counts[STATE_FROM_PROFILE],
        "requires_confirmation": counts[STATE_REQUIRES_CONFIRMATION],
        "requires_explicit_confirmation": counts[STATE_REQUIRES_CONFIRMATION],
        "conditional_unavailable": counts[STATE_CONDITIONALLY_UNAVAILABLE],
        "counts": counts,
        "categories": categories,
        "questions": states,
        "complete": complete,
        "stale_answers": _stale_entries(ctx),
        "warnings": list(ctx.warnings),
    }


def progress(root=None, *, onboarding_only=True, apply_conditions=True, catalog=None) -> dict:
    """Calculate progress from actual questionnaire state for current catalog questions."""
    ctx = _Context(root, catalog)
    return _progress_from_context(
        ctx, onboarding_only=onboarding_only, apply_conditions=apply_conditions
    )


def get_progress(root=None, **kwargs) -> dict:
    return progress(root, **kwargs)


def questionnaire_snapshot(root=None, *, onboarding_only=True, apply_conditions=True,
                           catalog=None) -> dict:
    """Combined onboarding/questionnaire payload: categories, states, progress, stale warnings."""
    ctx = _Context(root, catalog)
    categories = _grouped_from_context(
        ctx, onboarding_only=onboarding_only, apply_conditions=apply_conditions,
        include_empty=False,
    )
    progress_data = _progress_from_context(
        ctx, onboarding_only=onboarding_only, apply_conditions=apply_conditions
    )
    return {
        "ok": True,
        "schema_version": PROGRESS_SCHEMA_VERSION,
        "catalog_version": ctx.catalog_version,
        "catalog": {
            "schema_version": ctx.catalog.get("schema_version"),
            "catalog_version": ctx.catalog_version,
        },
        "categories": categories,
        "progress": progress_data,
        "stale_answers": progress_data["stale_answers"],
        "warnings": list(ctx.warnings),
        "profile_status": {
            "exists": bool(ctx.profile_read.get("exists")),
            "valid": bool(ctx.profile_valid),
            "status": ctx.profile_read.get("status", ""),
        },
    }


def get_questionnaire(root=None, **kwargs) -> dict:
    return questionnaire_snapshot(root, **kwargs)


# --------------------------------------------------------------------- answer writes
def _authoritative_preference_value(question: dict, normalized: dict | None,
                                    *, clearing: bool, ctx=None):
    source = question["profile_source"]
    key = source.split(".", 1)[1]
    if clearing:
        if key == "employment_types" and ctx is not None:
            existing = ctx.preferences.get("employment_types") if isinstance(
                ctx.preferences, dict
            ) else []
            return preferences_service.merge_catalog_employment_types(
                existing, [], clearing=True
            )
        if key in LIST_PREFERENCE_KEYS:
            return []
        if key in BOOL_PREFERENCE_KEYS or key in SCALAR_PREFERENCE_KEYS \
                or key in SINGLE_PREFERENCE_KEYS:
            return None
        return ""
    answer_type = question.get("answer_type")
    if key in LIST_PREFERENCE_KEYS:
        if answer_type == "multi_choice":
            selected = list(normalized["value"])
            if key == "employment_types" and ctx is not None:
                existing = ctx.preferences.get("employment_types") if isinstance(
                    ctx.preferences, dict
                ) else []
                return preferences_service.merge_catalog_employment_types(
                    existing, selected
                )
            return selected
        if answer_type == "text":
            lines = [line.strip() for line in str(normalized["answer"]).splitlines()
                     if line.strip()]
            return lines or [normalized["answer"]]
        if answer_type == "single_choice":
            return [normalized["value"]]
        return [normalized["answer"]]
    if key in SINGLE_PREFERENCE_KEYS:
        mapped = preferences_service.normalize_employment_type_preference(
            normalized.get("value") if normalized.get("value") is not None
            else normalized.get("answer")
        )
        if mapped is None:
            raise ValueError(
                "employment_type_preference must be one of full_time, contract, either"
            )
        return mapped
    if key in BOOL_PREFERENCE_KEYS:
        return bool(normalized["value"]) if isinstance(normalized["value"], bool) else normalized["answer"]
    if key in SCALAR_PREFERENCE_KEYS:
        if isinstance(normalized["value"], (int, float)) and not isinstance(
                normalized["value"], bool):
            return normalized["value"]
        return normalized["answer"]
    if key in STRING_PREFERENCE_KEYS:
        return normalized["answer"]
    raise ValueError(f"unsupported preference source {source!r}")


def _write_authoritative_value(question: dict, normalized: dict | None, ctx: _Context,
                               *, clearing: bool, profile_explicit_update=True):
    source = question.get("profile_source")
    origin = _source_origin(source)
    if not source or origin not in ("profile", "preferences"):
        return {"ok": False, "code": "invalid_source", "error": "question has no authoritative source"}
    if not ctx.profile_valid:
        return {
            "ok": False,
            "code": "profile_unavailable",
            "error": "profile.json is missing or invalid; authoritative data was not overwritten",
        }
    try:
        if origin == "profile" and source.startswith("identity."):
            if not profile_explicit_update:
                return {"ok": False, "code": "source_of_truth_read_only",
                        "error": "profile values are read-only in this operation"}
            field = source.split(".", 1)[1]
            new_value = "" if clearing else str(normalized["answer"])

            def mutate_identity(profile):
                identity = profile.get("identity") if isinstance(
                    profile.get("identity"), dict
                ) else {}
                identity[field] = new_value
                profile["identity"] = identity
                return profile

            saved = profile_service.update_profile(mutate_identity, root=ctx.root)
            if not saved.get("ok"):
                return {"ok": False, "code": saved.get("code") or "profile_save_failed",
                        "error": saved.get("error", "could not update profile"),
                        "errors": list(saved.get("errors") or [])}
            try:
                from . import unified_answer_service
                unified_answer_service.invalidate_profile_fact_approvals(root=ctx.root)
            except Exception:
                pass
            return {
                "ok": True,
                "origin": "profile",
                "source_of_truth": source,
                "profile_updated": True,
                "updated": True,
                "unchanged": False,
                "cleared": bool(clearing),
                "answer": "" if clearing else normalized["answer"],
                "value": None if clearing else normalized["value"],
            }
        if origin == "profile" and source in PROFILE_SECTION_SOURCES:
            return {
                "ok": False,
                "code": "source_of_truth_requires_profile_edit",
                "error": (
                    f"This answer comes from confirmed profile.{source}, which is structured "
                    "profile data. Edit it through the profile settings/profile service instead "
                    "of creating a conflicting Answer Bank copy."
                ),
            }
        if origin == "preferences":
            value = _authoritative_preference_value(
                question, normalized, clearing=clearing, ctx=ctx
            )
            updated = preferences_service.update_preferences({source.split(".", 1)[1]: value},
                                                             root=ctx.root)
            if not updated.get("ok"):
                return {"ok": False, "code": "preferences_save_failed",
                        "error": updated.get("error", "could not update preferences"),
                        "errors": list(updated.get("errors") or [])}
            try:
                from . import unified_answer_service
                unified_answer_service.invalidate_profile_fact_approvals(root=ctx.root)
            except Exception:
                pass
            return {
                "ok": True,
                "origin": "preferences",
                "source_of_truth": source,
                "preferences_updated": True,
                "updated": True,
                "unchanged": False,
                "cleared": bool(clearing),
                "answer": "" if clearing else normalized["answer"],
                "value": None if clearing else normalized["value"],
            }
    except (OSError, ValueError) as error:
        return {"ok": False, "code": "source_update_failed", "error": str(error)}
    return {"ok": False, "code": "invalid_source", "error": "unsupported profile/preferences source"}


def _providing_source_value(question: dict, value):
    """Return (normalized, error_result) for profile/preferences source question values."""
    normalized = validate_answer_value(question, value)
    if not normalized["valid"]:
        return None, {
            "ok": False,
            "code": "invalid_value",
            "error": "; ".join(normalized["errors"]),
            "errors": normalized["errors"],
        }
    return normalized, None


def _remove_skipped(root, catalog_version: str, question_id: str):
    path = profile_paths.questionnaire_progress_path(root)
    if not path.is_file():
        return None
    current, error = _read_progress(root)
    if error or question_id not in current["skipped"]:
        return error

    def mutate(skipped):
        skipped.pop(question_id, None)

    ok, error = _mutate_skipped(root, catalog_version, mutate)
    return None if ok else error


def _metadata_for_catalog_answer(question: dict, catalog: dict, normalized: dict,
                                 *, confirmed: bool = False) -> dict:
    metadata = {
        "question_id": question["id"],
        "original_question": question["question"],
        "category": question["category_id"],
        "answer_type": question["answer_type"],
        "sensitivity": question["sensitivity"],
        "reuse_policy": question["reuse_policy"],
        "source": banks.SOURCE_ONBOARDING,
        "scope": banks.SCOPE_GLOBAL,
        "catalog_version": str(catalog.get("catalog_version") or ""),
        "explicit_confirmation_required": question["explicit_confirmation_required"],
        "structured_value": normalized["value"],
    }
    if confirmed:
        metadata["confirmed_at"] = _today()
    return metadata


def _save_answer_internal(question_id: str, value, root, catalog, *, update_only: bool,
                          source: str, scope: str, confirmed: bool = False) -> dict:
    if not isinstance(question_id, str) or not question_id.strip():
        return {"ok": False, "code": "invalid_question_id", "error": "question_id is required"}
    question_id = question_id.strip()
    if source not in (banks.SOURCE_ONBOARDING,):
        return {"ok": False, "code": "invalid_source",
                "error": "questionnaire answers must use source='onboarding'"}
    if scope != banks.SCOPE_GLOBAL:
        return {
            "ok": False,
            "code": "application_specific_not_global",
            "error": "application-specific answers must not be written into the global Answer Bank",
        }
    ctx = _Context(root, catalog)
    question = ctx.questions_by_id.get(question_id)
    if question is None:
        return {"ok": False, "code": "unknown_question",
                "error": f"unknown question_id {question_id!r}"}
    if question.get("conditional_on") and not condition_satisfied(question, ctx):
        return {
            "ok": False,
            "code": "conditional_not_satisfied",
            "error": "this question is conditional and its prerequisite condition is not currently satisfied",
        }
    if catalog_service.question_requires_restriction(question) and not confirmed:
        return {
            "ok": False,
            "code": "explicit_confirmation_required",
            "error": "restricted answers require explicit user confirmation for this question "
                     "(pass confirm=true)",
        }
    normalized = validate_answer_value(question, value)
    if not normalized["valid"]:
        return {
            "ok": False,
            "code": "invalid_value",
            "error": "; ".join(normalized["errors"]),
            "errors": normalized["errors"],
        }
    existing_source = _source_value(question, ctx)
    if question.get("profile_source"):
        if update_only and not existing_source["present"]:
            return {"ok": False, "code": "no_existing_answer",
                    "error": "no existing authoritative answer to update"}
        if not update_only and existing_source["present"]:
            same = (
                _normalise_text(existing_source["display_value"])
                == _normalise_text(normalized["answer"])
            )
            if same:
                progress_warning = _remove_skipped(root, ctx.catalog_version, question_id)
                return {
                    "ok": True,
                    "question_id": question_id,
                    "question": question["question"],
                    "answer": existing_source["display_value"],
                    "value": copy.deepcopy(existing_source["value"]),
                    "structured_value": copy.deepcopy(existing_source["value"]),
                    "origin": existing_source["origin"],
                    "source": existing_source["origin"],
                    "source_of_truth": question["profile_source"],
                    "cleared": False,
                    "updated": False,
                    "unchanged": True,
                    "state": _state_for_question(question, ctx),
                    "warnings": [progress_warning] if progress_warning else [],
                }
        written = _write_authoritative_value(question, normalized, ctx, clearing=False)
        if not written["ok"]:
            return written
        progress_warning = _remove_skipped(root, ctx.catalog_version, question_id)
        # Refresh context so returned state reflects authoritative source.
        ctx2 = _Context(root, catalog)
        state = _state_for_question(question, ctx2)
        return {
            "ok": True,
            "question_id": question_id,
            "question": question["question"],
            "answer": state["answer"],
            "value": state["value"],
            "structured_value": state["structured_value"],
            "origin": state["origin"],
            "source": state["source"],
            "source_of_truth": question["profile_source"],
            "updated": bool(written.get("updated", True)),
            "unchanged": bool(written.get("unchanged", False)),
            "cleared": False,
            "state": state,
            "warnings": [progress_warning] if progress_warning else [],
        }
    entry, match_type, duplicate_keys = ctx.find_bank_entry(question)
    if update_only and entry is None:
        return {"ok": False, "code": "no_existing_answer",
                "error": "no existing answer to update; use save_answer to create one"}
    if not ctx.bank_valid:
        return {"ok": False, "code": "answer_bank_invalid",
                "error": "answer bank is invalid; existing file was left untouched"}
    metadata = _metadata_for_catalog_answer(
        question, ctx.catalog, normalized, confirmed=confirmed
    )
    if entry is not None:
        existing_key = entry["question"]
        existing_answer = entry.get("answer")
        same_value = existing_answer == normalized["answer"]
        # Metadata drift or missing link also gets synchronized on save.
        metadata_aligned = all(
            entry.get(field) == expected for field, expected in (
                ("question_id", metadata["question_id"]),
                ("category", metadata["category"]),
                ("answer_type", metadata["answer_type"]),
                ("sensitivity", metadata["sensitivity"]),
                ("reuse_policy", metadata["reuse_policy"]),
                ("explicit_confirmation_required",
                 metadata["explicit_confirmation_required"]),
                ("catalog_version", metadata["catalog_version"]),
                ("source", metadata["source"]),
                ("scope", metadata["scope"]),
                ("structured_value", metadata["structured_value"]),
                ("confirmed_at", metadata.get("confirmed_at", "")),
            )
        )
        if same_value:
            if metadata_aligned:
                ctx2 = _Context(root, catalog)
                state = _state_for_question(question, ctx2)
                return {
                    "ok": True,
                    "question_id": question_id,
                    "question": question["question"],
                    "answer": existing_answer,
                    "value": normalized["value"],
                    "structured_value": normalized["value"],
                    "origin": "answer_bank",
                    "source": entry.get("source", banks.SOURCE_MANUAL),
                    "status": entry.get("status", banks.STATUS_NEEDS_REVIEW),
                    "updated": False,
                    "unchanged": True,
                    "cleared": False,
                    "entry": copy.deepcopy(entry),
                    "state": state,
                }
            attached = banks.attach_answer_metadata(existing_key, metadata, root=root)
            if not attached.get("ok"):
                return {"ok": False, "code": "answer_save_failed",
                        "error": attached.get("error", "could not update answer metadata")}
            result = attached
            updated = False
            unchanged = True
        else:
            result = banks.update_answer(existing_key, normalized["answer"], root=root,
                                         metadata=metadata)
            if not result.get("ok"):
                return {"ok": False, "code": "answer_save_failed",
                        "error": result.get("error", "could not update answer")}
            updated = True
            unchanged = False
    else:
        result = banks.add_question(question["question"], normalized["answer"], root=root,
                                    metadata=metadata)
        if not result.get("ok"):
            return {"ok": False, "code": "answer_save_failed",
                    "error": result.get("error", "could not save answer")}
        updated = True
        unchanged = False
    progress_warning = _remove_skipped(root, ctx.catalog_version, question_id)
    ctx2 = _Context(root, catalog)
    state = _state_for_question(question, ctx2)
    entry2, _match_type2, _dupes2 = ctx2.find_bank_entry(question)
    return {
        "ok": True,
        "question_id": question_id,
        "question": question["question"],
        "answer": normalized["answer"],
        "value": normalized["value"],
        "structured_value": normalized["value"],
        "origin": "answer_bank",
        "source": banks.SOURCE_ONBOARDING,
        "status": state["answer_status"],
        "updated": updated,
        "unchanged": unchanged,
        "cleared": False,
        "entry": copy.deepcopy(entry2) if entry2 else copy.deepcopy(result.get("answer")),
        "state": state,
        "warnings": [progress_warning] if progress_warning else [],
    }


_MISSING = object()


def save_answer(question_id: str, value=_MISSING, root=None, catalog=None, *,
                source: str = banks.SOURCE_ONBOARDING,
                scope: str = banks.SCOPE_GLOBAL,
                answer=_MISSING,
                confirm=None, confirmed=None, explicit_confirmation=None,
                confirmation=None) -> dict:
    """Save (create or update) an answer to a catalog question (`answer` is a value alias)."""
    if value is _MISSING and answer is not _MISSING:
        value = answer
    if value is _MISSING:
        return {"ok": False, "code": "invalid_value", "error": "value is required"}
    confirmation_value, error = _confirmation_signal(
        confirm=confirm, confirmed=confirmed, explicit_confirmation=explicit_confirmation,
        confirmation=confirmation,
    )
    if error:
        return error
    return _save_answer_internal(
        question_id, value, root, catalog, update_only=False, source=source,
        scope=scope, confirmed=confirmation_value,
    )


def save_question_answer(question_id: str, value=_MISSING, root=None, catalog=None,
                         **kwargs) -> dict:
    return save_answer(question_id, value, root=root, catalog=catalog, **kwargs)


def update_answer(question_id: str, value=_MISSING, root=None, catalog=None, *,
                  source: str = banks.SOURCE_ONBOARDING,
                  scope: str = banks.SCOPE_GLOBAL,
                  answer=_MISSING,
                  confirm=None, confirmed=None, explicit_confirmation=None,
                  confirmation=None) -> dict:
    """Update an existing answer; prior approval is reset unless the value is unchanged."""
    if value is _MISSING and answer is not _MISSING:
        value = answer
    if value is _MISSING:
        return {"ok": False, "code": "invalid_value", "error": "value is required"}
    confirmation_value, error = _confirmation_signal(
        confirm=confirm, confirmed=confirmed, explicit_confirmation=explicit_confirmation,
        confirmation=confirmation,
    )
    if error:
        return error
    return _save_answer_internal(
        question_id, value, root, catalog, update_only=True, source=source,
        scope=scope, confirmed=confirmation_value,
    )


def update_question_answer(question_id: str, value=_MISSING, root=None, catalog=None,
                           **kwargs) -> dict:
    return update_answer(question_id, value, root=root, catalog=catalog, **kwargs)


def invalidate_unavailable_conditional_answers(root=None, catalog=None) -> dict:
    """Revoke approvals for saved conditional answers whose prerequisite or dependency is stale.

    Called while the authoritative parent mutation lock is held so a concurrent false->true
    transition cannot skip invalidation. Reads never mutate state; stored answers are preserved.
    """
    if not banks.has_approved_answers(root=root):
        return {"ok": True, "invalidated": [], "failed": []}
    ctx = _Context(root, catalog)
    if not ctx.bank_valid:
        return {"ok": False, "code": "answer_bank_invalid", "invalidated": [],
                "failed": [{"code": "answer_bank_invalid",
                            "error": "answer bank is invalid; left untouched"}]}
    invalidated = []
    failed = []
    for question in ctx.questions:
        if not question.get("conditional_on"):
            continue
        entry, _match_type, _dupes = ctx.find_bank_entry(question)
        if entry is None or entry.get("status") != banks.STATUS_APPROVED:
            continue
        if _conditional_entry_approval_valid(question, entry, ctx):
            continue
        revoked = banks.revoke_approval(entry["question"], root=root)
        if revoked.get("ok"):
            invalidated.append({
                "question_id": question["id"],
                "question": entry["question"],
                "status": revoked.get("status", ""),
            })
        else:
            failed.append({
                "question_id": question["id"],
                "question": entry["question"],
                "code": revoked.get("code", "revocation_failed"),
                "error": revoked.get("error", "could not revoke conditional approval"),
            })
    return {"ok": not failed, "invalidated": invalidated, "failed": failed,
            "catalog_version": ctx.catalog_version}


def clear_answer(question_id: str, root=None, catalog=None, *,
                 profile_update: bool = True) -> dict:
    """Explicitly clear an existing answer (profile/preferences or Answer Bank)."""
    if not isinstance(question_id, str) or not question_id.strip():
        return {"ok": False, "code": "invalid_question_id", "error": "question_id is required"}
    question_id = question_id.strip()
    ctx = _Context(root, catalog)
    question = ctx.questions_by_id.get(question_id)
    if question is None:
        return {"ok": False, "code": "unknown_question",
                "error": f"unknown question_id {question_id!r}"}
    if question.get("profile_source"):
        source = _source_value(question, ctx)
        if not source["present"]:
            progress_error = _remove_skipped(root, ctx.catalog_version, question_id)
            return {
                "ok": True,
                "question_id": question_id,
                "cleared": False,
                "origin": source["origin"],
                "source_of_truth": question.get("profile_source"),
                "state": _state_for_question(question, _Context(root, catalog)),
                "warnings": [progress_error] if progress_error and ctx.progress_valid else [],
            }
        written = _write_authoritative_value(
            question, None, ctx, clearing=True, profile_explicit_update=profile_update
        )
        if not written["ok"]:
            return written
        ctx2 = _Context(root, catalog)
        return {
            "ok": True,
            "question_id": question_id,
            "cleared": True,
            "origin": written["origin"],
            "source_of_truth": question["profile_source"],
            "state": _state_for_question(question, ctx2),
            "warnings": list(ctx2.warnings),
        }
    if not ctx.bank_valid:
        return {"ok": False, "code": "answer_bank_invalid",
                "error": "answer bank is invalid; existing file was left untouched"}
    entry, _match_type, _dupes = ctx.find_bank_entry(question)
    cleared = False
    if entry is not None:
        deleted = banks.delete_answer(entry["question"], root=root)
        if not deleted.get("ok"):
            return {"ok": False, "code": "answer_clear_failed",
                    "error": deleted.get("error", "could not clear answer")}
        cleared = True
    progress_error = _remove_skipped(root, ctx.catalog_version, question_id)
    warnings = []
    if progress_error and ctx.progress_valid:
        warnings.append(progress_error)
    ctx2 = _Context(root, catalog)
    return {
        "ok": True,
        "question_id": question_id,
        "cleared": cleared,
        "state": _state_for_question(question, ctx2),
        "warnings": warnings + list(ctx2.warnings),
    }


def clear_question_answer(question_id: str, root=None, catalog=None, **kwargs) -> dict:
    return clear_answer(question_id, root=root, catalog=catalog, **kwargs)


# --------------------------------------------------------------------- skip/progress writes
def skip_question(question_id: str, root=None, catalog=None) -> dict:
    """Mark a question skipped without creating a fabricated answer."""
    if not isinstance(question_id, str) or not question_id.strip():
        return {"ok": False, "code": "invalid_question_id", "error": "question_id is required"}
    question_id = question_id.strip()
    ctx = _Context(root, catalog)
    question = ctx.questions_by_id.get(question_id)
    if question is None:
        return {"ok": False, "code": "unknown_question",
                "error": f"unknown question_id {question_id!r}"}
    if not ctx.progress_valid:
        return {"ok": False, "code": "progress_invalid",
                "error": ctx.progress_error or "questionnaire progress is invalid; left untouched"}
    state = _state_for_question(question, ctx)
    if state["answered"]:
        return {
            "ok": False,
            "code": "already_answered",
            "error": "this question already has an answer; clear it before skipping",
            "state": state,
        }
    if question_id in ctx.skipped:
        return {
            "ok": True,
            "question_id": question_id,
            "skipped": True,
            "updated": False,
            "state": _state_for_question(question, _Context(root, catalog)),
        }

    def mutate(skipped):
        skipped[question_id] = {
            "skipped_at": _today(),
            "catalog_version": ctx.catalog_version,
        }

    ok, error = _mutate_skipped(root, ctx.catalog_version, mutate)
    if not ok:
        return {"ok": False, "code": "progress_write_failed",
                "error": error or "could not save questionnaire progress"}
    ctx2 = _Context(root, catalog)
    return {
        "ok": True,
        "question_id": question_id,
        "skipped": True,
        "updated": True,
        "state": _state_for_question(question, ctx2),
    }


def skip_question_answer(question_id: str, root=None, catalog=None) -> dict:
    return skip_question(question_id, root=root, catalog=catalog)


def unskip_question(question_id: str, root=None, catalog=None) -> dict:
    """Return a skipped question to the unanswered state without answering it."""
    if not isinstance(question_id, str) or not question_id.strip():
        return {"ok": False, "code": "invalid_question_id", "error": "question_id is required"}
    question_id = question_id.strip()
    ctx = _Context(root, catalog)
    question = ctx.questions_by_id.get(question_id)
    if question is None:
        return {"ok": False, "code": "unknown_question",
                "error": f"unknown question_id {question_id!r}"}
    if not ctx.progress_valid:
        return {"ok": False, "code": "progress_invalid",
                "error": ctx.progress_error or "questionnaire progress is invalid; left untouched"}
    if question_id not in ctx.skipped:
        return {
            "ok": True,
            "question_id": question_id,
            "skipped": False,
            "updated": False,
            "state": _state_for_question(question, ctx),
        }

    def mutate(skipped):
        skipped.pop(question_id, None)

    ok, error = _mutate_skipped(root, ctx.catalog_version, mutate)
    if not ok:
        return {"ok": False, "code": "progress_write_failed",
                "error": error or "could not save questionnaire progress"}
    ctx2 = _Context(root, catalog)
    return {
        "ok": True,
        "question_id": question_id,
        "skipped": False,
        "updated": True,
        "state": _state_for_question(question, ctx2),
    }


def reopen_question(question_id: str, root=None, catalog=None) -> dict:
    return unskip_question(question_id, root=root, catalog=catalog)


# --------------------------------------------------------------------- review/approval
def _merged_state_question(question: dict, state: dict) -> dict:
    return _merge_question_state(question, state)


def review_answers(root=None, *, category_id=None, include_skipped=True,
                   include_profile=False, catalog=None) -> dict:
    """View saved/source-backed questionnaire answers grouped by category."""
    ctx = _Context(root, catalog)
    if category_id is not None and category_id not in {item["id"] for item in ctx.categories}:
        return {"ok": False, "code": "unknown_category",
                "error": f"unknown questionnaire category {category_id!r}"}
    categories = []
    flat = []
    for category in ctx.categories:
        if category_id is not None and category["id"] != category_id:
            continue
        questions = []
        for question in ctx.questions:
            if question.get("category_id") != category["id"]:
                continue
            state = _state_for_question(question, ctx)
            if state["status"] == STATE_NOT_ANSWERED:
                continue
            if state["status"] == STATE_SKIPPED and not include_skipped:
                continue
            if state["origin"] in ("profile", "preferences") and not include_profile:
                continue
            merged = _merged_state_question(question, state)
            questions.append(merged)
            flat.append(merged)
        questions.sort(key=lambda item: (item.get("order", 0), item.get("id", "")))
        if questions:
            categories.append({
                "id": category["id"],
                "name": category.get("name", ""),
                "description": category.get("description", ""),
                "order": category.get("order", 0),
                "questions": questions,
            })
    return {
        "ok": True,
        "catalog_version": ctx.catalog_version,
        "categories": categories,
        "answers": flat,
        "count": len(flat),
        "warnings": list(ctx.warnings),
    }


def answers_by_category(root=None, **kwargs) -> dict:
    return review_answers(root, **kwargs)


def get_answer(question_id: str, root=None, catalog=None) -> dict | None:
    """Return the current state merged with the catalog question, or None."""
    return get_question(question_id, root=root, catalog=catalog, include_state=True)


def review_answer(question_id: str, root=None, catalog=None) -> dict | None:
    """Return one reviewed answer state merged with its catalog definition, or None."""
    return get_answer(question_id, root=root, catalog=catalog)


def answers_requiring_confirmation(root=None, catalog=None) -> dict:
    """Return answered restricted/sensitive questions requiring explicit confirmation."""
    ctx = _Context(root, catalog)
    answers = []
    for question in ctx.questions:
        state = _state_for_question(question, ctx)
        if state["requires_confirmation"]:
            answers.append(_merged_state_question(question, state))
    answers.sort(key=lambda item: (
        item.get("category_id", ""), item.get("order", 0), item.get("id", "")
    ))
    return {
        "ok": True,
        "catalog_version": ctx.catalog_version,
        "answers": answers,
        "count": len(answers),
        "warnings": list(ctx.warnings),
    }


def stale_answers(root=None, catalog=None) -> dict:
    """Identify saved answers no longer aligned with the current catalog definition."""
    ctx = _Context(root, catalog)
    stale = _stale_entries(ctx)
    return {
        "ok": True,
        "catalog_version": ctx.catalog_version,
        "answers": stale,
        "count": len(stale),
        "warnings": list(ctx.warnings),
    }


def find_stale_answers(root=None, catalog=None) -> dict:
    return stale_answers(root=root, catalog=catalog)


def approve_answer(question_id: str, root=None, catalog=None) -> dict:
    """Approve one catalog-linked answer/fact for reuse via the unified lifecycle."""
    if not isinstance(question_id, str) or not question_id.strip():
        return {"ok": False, "code": "invalid_question_id", "error": "question_id is required"}
    question_id = question_id.strip()
    ctx = _Context(root, catalog)
    question = ctx.questions_by_id.get(question_id)
    if question is None:
        return {"ok": False, "code": "unknown_question",
                "error": f"unknown question_id {question_id!r}"}
    if question.get("conditional_on") and not condition_satisfied(question, ctx):
        return {
            "ok": False,
            "code": "conditional_not_satisfied",
            "status": banks.STATUS_NEEDS_REVIEW,
            "error": "conditional question is not currently available for approval",
        }
    if question.get("profile_source"):
        from . import unified_answer_service
        approved = unified_answer_service.approve_profile_fact(question_id, root=root)
        if not approved.get("ok"):
            return {
                "ok": False,
                "code": approved.get("code", "approval_failed"),
                "error": approved.get("error", "could not approve profile-backed fact"),
            }
        ctx2 = _Context(root, catalog)
        state = _state_for_question(question, ctx2)
        return {
            "ok": True,
            "question_id": question_id,
            "question": question["question"],
            "status": banks.STATUS_APPROVED,
            "approved_at": approved.get("approved_at", ""),
            "approval": copy.deepcopy(approved.get("approval")),
            "approval_fingerprint": approved.get("approval_fingerprint", ""),
            "approval_version": approved.get("approval_version"),
            "approval_id": approved.get("approval_id", ""),
            "state": state,
            "entry": copy.deepcopy(approved.get("entry")),
        }
    if not ctx.bank_valid:
        return {"ok": False, "code": "answer_bank_invalid",
                "error": "answer bank is invalid; existing file was left untouched"}
    entry, _match_type, _dupes = ctx.find_bank_entry(question)
    if entry is None:
        return {"ok": False, "code": "no_saved_answer",
                "error": "no saved Answer Bank answer exists for this question"}
    key = entry["question"]
    if not entry.get("question_id"):
        metadata = _metadata_for_catalog_answer(
            question, ctx.catalog,
            {"value": entry.get("structured_value", entry.get("answer"))}
        )
        attached = banks.attach_answer_metadata(key, metadata, root=root)
        if not attached.get("ok"):
            return {"ok": False, "code": "approval_failed",
                    "error": attached.get("error", "could not link answer metadata")}
        ctx = _Context(root, catalog)
    approved = banks.approve_answer(key, root=root)
    if not approved.get("ok"):
        return {"ok": False, "code": "approval_failed", "status": approved.get("status", ""),
                "error": approved.get("error", "could not approve answer")}
    ctx2 = _Context(root, catalog)
    state = _state_for_question(question, ctx2)
    return {
        "ok": True,
        "question_id": question_id,
        "question": question["question"],
        "status": approved.get("status"),
        "approved_at": approved.get("approved_at", ""),
        "approval": copy.deepcopy(approved.get("approval")),
        "approval_fingerprint": approved.get("approval_fingerprint", ""),
        "approval_version": approved.get("approval_version"),
        "approval_id": approved.get("approval_id", ""),
        "state": state,
        "entry": _entry_for_key(ctx2, key),
    }


def revoke_approval(question_id: str, root=None, catalog=None) -> dict:
    """Revoke approval for a catalog-linked Answer Bank answer or profile-backed fact."""
    if not isinstance(question_id, str) or not question_id.strip():
        return {"ok": False, "code": "invalid_question_id", "error": "question_id is required"}
    question_id = question_id.strip()
    ctx = _Context(root, catalog)
    question = ctx.questions_by_id.get(question_id)
    if question is None:
        return {"ok": False, "code": "unknown_question",
                "error": f"unknown question_id {question_id!r}"}
    if question.get("profile_source"):
        from . import unified_answer_service
        revoked = unified_answer_service.revoke_profile_fact(question_id, root=root)
        if not revoked.get("ok"):
            return {"ok": False, "code": revoked.get("code", "revocation_failed"),
                    "error": revoked.get("error", "could not revoke profile-backed approval")}
        ctx2 = _Context(root, catalog)
        state = _state_for_question(question, ctx2)
        return {
            "ok": True,
            "question_id": question_id,
            "question": question["question"],
            "status": revoked.get("status"),
            "revoked": bool(revoked.get("revoked")),
            "state": state,
            "entry": copy.deepcopy(revoked.get("entry")),
        }
    if not ctx.bank_valid:
        return {"ok": False, "code": "answer_bank_invalid",
                "error": "answer bank is invalid; existing file was left untouched"}
    entry, _match_type, _dupes = ctx.find_bank_entry(question)
    if entry is None:
        return {"ok": False, "code": "no_saved_answer",
                "error": "no saved Answer Bank answer exists for this question"}
    revoked = banks.revoke_approval(entry["question"], root=root)
    if not revoked.get("ok"):
        return {"ok": False, "code": "revocation_failed",
                "error": revoked.get("error", "could not revoke approval")}
    ctx2 = _Context(root, catalog)
    state = _state_for_question(question, ctx2)
    return {
        "ok": True,
        "question_id": question_id,
        "question": question["question"],
        "status": revoked.get("status"),
        "state": state,
        "entry": _entry_for_key(ctx2, entry["question"]),
    }


def _entry_for_key(ctx: _Context, question_key: str):
    for entry in ctx.bank_entries:
        if entry.get("question") == question_key:
            return copy.deepcopy(entry)
    return None


# Convenient aliases for future UI/API consumers.
get_grouped_questions = grouped_questions
get_category_questions = category_questions
get_onboarding_questions = onboarding_questions
get_question_by_id = get_question
get_question_details = get_question
get_answers_by_category = review_answers
get_stale_answers = stale_answers
validate_question_answer = validate_answer_value
skip = skip_question
unskip = unskip_question
clear = clear_answer
approve = approve_answer
revoke = revoke_approval


def get_categories(root=None, catalog=None) -> list[dict]:
    return list_categories(catalog)
