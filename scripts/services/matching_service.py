"""Explainable full-JD matching: candidate evidence, tiering, scoring, and ranking.

The engine evaluates mandatory and preferred qualifications separately, distinguishes direct
evidence from transferable/partial/missing evidence, keeps legal/immigration unknowns as
needs-confirmation items, and never penalizes a role solely for a different title.
"""
from __future__ import annotations

import copy
import json
import re
from datetime import date
from pathlib import Path

from . import candidate_evidence_service, jd_analysis_service, preferences_service, profile_service

SCHEMA_VERSION = 1
TIER_LABELS = {"A": "Strong match", "B": "Potential match", "C": "Weak match",
               None: "Incomplete"}
TIER_ORDER = {"A": 0, "B": 1, "C": 2, None: 3}
STATUS_COMPLETE = "Complete"
STATUS_CONFIRM = "Needs confirmation"
STATUS_INCOMPLETE = "Incomplete analysis"
STATUS_NEEDS_PROFILE = "Needs profile"

# Evidence weights: transferable and partial evidence count, but less than direct evidence.
EVIDENCE_WEIGHTS = {"direct": 1.0, "transferable": 0.6, "partial": 0.3, "missing": 0.0}
REQUIRED_COMPONENT_WEIGHTS = {
    "skills": 0.35,
    "responsibilities": 0.25,
    "domain": 0.15,
    "experience": 0.15,
    "education": 0.05,
    "certifications": 0.05,
}
TIER_A_COVERAGE = 0.72
TIER_B_COVERAGE = 0.40
TIER_A_MAX_CORE_GAPS = 1

_STOP = set(
    "the and for with that this from your you will have are our their has been must able who what "
    "when where into such other more than using use used work working role team teams company "
    "companies job position candidate candidates experience years year skills ability strong "
    "excellent including etc across within while about under over between per plus preferred "
    "required requirements responsibilities qualifications benefits equal opportunity employer "
    "please apply application status united states america based location onsite remote hybrid "
    "salary compensation range".split()
)

_RELATED = {
    "hil": {"hardware-in-the-loop", "hardware in the loop", "hardware validation", "test bench",
            "dspace", "labcar", "real-time test"},
    "sil": {"software-in-the-loop", "model-in-the-loop", "simulation", "simulink", "mil"},
    "mil": {"model-in-the-loop", "software-in-the-loop", "simulation", "simulink"},
    "canoe": {"canalyzer", "can", "can fd", "vehicle spy", "canape", "vector"},
    "can": {"canoe", "canalyzer", "can fd", "vehicle spy", "canape"},
    "canalyzer": {"canoe", "can", "can fd", "vehicle spy"},
    "canape": {"inca", "calibration", "canoe", "can"},
    "python": {"scripting", "automation", "data analysis", "pandas", "numpy"},
    "c++": {"c#", "python", "scripting", "software"},
    "c#": {"c++", "python", "scripting", "software"},
    "simulink": {"matlab", "stateflow", "model-in-the-loop", "mil", "simulation"},
    "matlab": {"simulink", "stateflow", "model-in-the-loop"},
    "dspace": {"control desk", "automation desk", "hil", "hardware-in-the-loop"},
    "validation": {"verification", "test", "testing", "test automation", "v&v"},
    "verification": {"validation", "test", "testing", "test automation", "v&v"},
    "adas": {"autonomous", "autonomy", "advanced driver assistance", "perception",
             "sensor fusion", "lidar", "radar", "camera"},
    "autonomous": {"adas", "autonomy", "planning", "perception", "self-driving"},
    "autonomy": {"adas", "autonomous", "planning", "perception"},
    "perception": {"sensor fusion", "lidar", "radar", "camera", "adas", "computer vision"},
    "sensor fusion": {"perception", "lidar", "radar", "camera", "fusion", "adas"},
    "lidar": {"radar", "camera", "perception", "sensor", "adas"},
    "radar": {"lidar", "camera", "perception", "sensor", "adas"},
    "test automation": {"automation", "python", "scripting", "ci/cd", "jenkins", "regression"},
    "ci/cd": {"jenkins", "git", "docker", "automation"},
    "jenkins": {"ci/cd", "git", "docker", "automation"},
    "iso 26262": {"asil", "functional safety", "safety", "automotive"},
    "asil": {"iso 26262", "functional safety", "safety"},
    "aspice": {"automotive spice", "process", "requirements"},
    "autosar": {"mcal", "bsw", "embedded", "ecu"},
    "embedded": {"firmware", "microcontroller", "ecu", "autosar"},
    "diagnostics": {"uds", "doip", "can", "canoe"},
    "uds": {"diagnostics", "doip", "can", "canoe"},
    "requirements": {"doors", "polarion", "jama", "traceability"},
    "doors": {"polarion", "jama", "traceability", "requirements"},
    "polarion": {"doors", "jama", "traceability", "requirements"},
    "jama": {"doors", "polarion", "traceability", "requirements"},
    "calibration": {"inca", "canape", "etas"},
    "vehicle dynamics": {"chassis", "brake", "steering", "suspension"},
    "chassis": {"brake", "steering", "suspension", "vehicle dynamics"},
    "test": {"validation", "verification", "testing", "test automation"},
    "testing": {"validation", "verification", "test", "test automation"},
    "automation": {"test automation", "python", "scripting", "ci/cd"},
}

_LEGAL_CATEGORIES = ("work_authorization", "sponsorship", "clearance")


def _clean_text(value) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def _has_term(evidence: dict, term: str) -> bool:
    term = str(term).lower().strip()
    if not term:
        return False
    if term in evidence.get("terms", []):
        return True
    if term in evidence.get("domain_terms", []):
        return True
    return bool(re.search(r"(?<![a-z0-9])" + re.escape(term) + r"(?![a-z0-9])",
                          evidence.get("normalized_text", "")))


def _related_terms(term: str) -> set[str]:
    term = str(term).lower().strip()
    related = set()
    for key, values in _RELATED.items():
        group = {key, *values}
        if term == key or term in values:
            related.update(group)
    related.discard(term)
    return related


def _meaningful_tokens(text: str) -> set[str]:
    return {
        word for word in re.findall(r"[a-z][a-z0-9+#/.\-]{2,}", str(text).lower())
        if word not in _STOP
    }


def _term_result(term: str, evidence: dict) -> dict:
    if _has_term(evidence, term):
        return {"status": "direct", "term": term, "matched": [term], "related": []}
    related = sorted(item for item in _related_terms(term) if _has_term(evidence, item))
    if related:
        return {"status": "transferable", "term": term, "matched": [], "related": related}
    words = [word for word in re.split(r"\s+", term.lower()) if len(word) > 2 and word not in _STOP]
    if len(words) > 1 and any(word in evidence.get("tokens", []) for word in words):
        matched = [word for word in words if word in evidence.get("tokens", [])]
        if matched:
            return {"status": "partial", "term": term, "matched": matched, "related": []}
    return {"status": "missing", "term": term, "matched": [], "related": []}


def _item_tokens_status(text: str, evidence: dict) -> str:
    wanted = _meaningful_tokens(text)
    if not wanted:
        return "needs_confirmation"
    overlap = wanted & set(evidence.get("tokens", []))
    if not overlap:
        return "missing"
    ratio = len(overlap) / len(wanted)
    if ratio >= 0.5 or len(overlap) >= 3:
        return "direct"
    return "partial"


def _item_result(item: dict, evidence: dict) -> dict:
    terms = list(dict.fromkeys([*item.get("terms", []), *item.get("domain_terms", [])]))
    term_results = [_term_result(term, evidence) for term in terms]
    direct = [result["term"] for result in term_results if result["status"] == "direct"]
    transferable = [result for result in term_results if result["status"] == "transferable"]
    partial = [result["term"] for result in term_results if result["status"] == "partial"]
    missing = [result["term"] for result in term_results if result["status"] == "missing"]
    if direct and not missing and not partial:
        status = "direct" if not transferable else "partial"
    elif direct:
        status = "partial"
    elif transferable:
        status = "transferable"
    elif partial:
        status = "partial"
    elif terms:
        status = "missing"
    else:
        status = _item_tokens_status(item.get("text", ""), evidence)
    return {
        "text": item.get("text", ""),
        "kind": item.get("kind", "other"),
        "status": status,
        "matched_terms": sorted(set(direct + partial)),
        "transferable_terms": [result["term"] for result in transferable],
        "related_terms": sorted({term for result in transferable
                                 for term in result["related"]}),
        "missing_terms": missing,
        "years_required": item.get("years"),
    }


def _education_result(item: dict, evidence: dict) -> dict:
    requirement = str(item.get("text", "")).lower()
    candidate = " ".join(evidence.get("education", [])).lower()
    levels = (("phd", 4), ("doctorate", 4), ("master", 3), ("m.s.", 3), ("mba", 3),
              ("bachelor", 2), ("b.s.", 2), ("b.a.", 2), ("associate", 1))
    required_level = max((level for word, level in levels if word in requirement), default=0)
    candidate_level = max((level for word, level in levels if word in candidate), default=0)
    if not candidate:
        status = "missing"
    elif required_level and candidate_level >= required_level:
        status = "direct"
    elif candidate_level:
        status = "partial"
    else:
        status = _item_tokens_status(requirement, evidence)
    return {"text": item.get("text", ""), "kind": "education", "status": status,
            "matched_terms": [], "transferable_terms": [], "related_terms": [],
            "missing_terms": [], "years_required": None}


def _experience_result(item: dict, evidence: dict) -> dict:
    result = _item_result(item, evidence)
    required_years = item.get("years")
    if required_years:
        candidate_years = evidence.get("experience_years")
        if candidate_years is None:
            result["status"] = "needs_confirmation"
            result["missing_terms"] = result.get("missing_terms", [])
            result["reason"] = "required years of experience could not be verified from the " \
                               "confirmed profile"
        elif candidate_years >= required_years:
            result["status"] = "direct"
        elif candidate_years >= required_years * 0.75:
            result["status"] = "partial"
        else:
            result["status"] = "missing"
    return result


def _certification_result(item: dict, evidence: dict) -> dict:
    result = _item_result(item, evidence)
    candidate = " ".join(evidence.get("certifications", [])).lower()
    if candidate and result["status"] == "missing":
        requirement_words = _meaningful_tokens(item.get("text", ""))
        if requirement_words & set(_meaningful_tokens(candidate)):
            result["status"] = "partial"
    return result


def _component(evals: list[dict]) -> dict:
    counts = {"direct": 0, "transferable": 0, "partial": 0, "missing": 0,
              "needs_confirmation": 0}
    for item in evals:
        counts[item["status"]] = counts.get(item["status"], 0) + 1
    scored = [item for item in evals if item["status"] != "needs_confirmation"]
    applicable = bool(scored)
    value = 0.0
    if applicable:
        value = sum(EVIDENCE_WEIGHTS.get(item["status"], 0.0) for item in scored) / len(scored)
    return {
        "applicable": applicable,
        "coverage": round(value, 3),
        "counts": counts,
        "evaluated": len(scored),
        "needs_confirmation": counts["needs_confirmation"],
    }


def _weighted_coverage(components: dict, weights: dict) -> tuple[float | None, dict]:
    used = {name: component for name, component in components.items()
            if component.get("applicable")}
    if not used:
        return None, {}
    total_weight = sum(weights[name] for name in used if name in weights)
    if not total_weight:
        return None, {}
    value = sum(components[name]["coverage"] * weights[name]
                for name in used if name in weights) / total_weight
    return value, used


def _profile_value(profile: dict, *keys):
    """Read an explicit profile value only; absence stays absent (never inferred)."""
    for key in keys:
        if key in profile and profile[key] not in (None, ""):
            return profile[key]
    return None


def _profile_bool(profile: dict, *keys):
    value = _profile_value(profile, *keys)
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in ("true", "yes", "y", "1"):
            return True
        if lowered in ("false", "no", "n", "0", "none"):
            return False
    return None


def _explicit_bool_state(mapping, key):
    """Return ('valid'|'missing'|'invalid', bool|None) for one optional boolean field."""
    if not isinstance(mapping, dict) or key not in mapping:
        return "missing", None
    value = mapping.get(key)
    if value is None:
        return "missing", None
    if isinstance(value, str):
        if not value.strip():
            return "missing", None
        lowered = value.strip().lower()
        if lowered in ("true", "yes", "y", "1"):
            return "valid", True
        if lowered in ("false", "no", "n", "0", "none"):
            return "valid", False
        return "invalid", None
    if isinstance(value, bool):
        return "valid", value
    if isinstance(value, int) and value in (0, 1):
        return "valid", bool(value)
    return "invalid", None


def _sponsorship_profile_state(profile: dict) -> dict:
    """Resolve canonical sponsorship booleans with explicit legacy fallback/conflicts.

    Canonical fields (work_authorization.sponsorship_now / sponsorship_future) take
    precedence per period. Legacy single-value aliases fill only missing periods and
    any disagreement fails closed as ambiguous.
    """
    profile = profile if isinstance(profile, dict) else {}
    work_auth = profile.get("work_authorization") if isinstance(
        profile.get("work_authorization"), dict) else {}
    canonical: dict[str, bool] = {}
    invalid_fields: list[str] = []
    for period, key in (("now", "sponsorship_now"), ("future", "sponsorship_future")):
        state, value = _explicit_bool_state(work_auth, key)
        if state == "invalid":
            invalid_fields.append(f"work_authorization.{key}")
        elif state == "valid":
            canonical[period] = value

    legacy_values: list[tuple[str, bool]] = []
    for mapping, key, label in (
        (profile, "sponsorship_required", "sponsorship_required"),
        (work_auth, "requires_sponsorship", "work_authorization.requires_sponsorship"),
        (work_auth, "sponsorship_required", "work_authorization.sponsorship_required"),
        (work_auth, "needs_sponsorship", "work_authorization.needs_sponsorship"),
    ):
        state, value = _explicit_bool_state(mapping, key)
        if state == "invalid":
            invalid_fields.append(label)
        elif state == "valid":
            legacy_values.append((label, value))

    legacy_distinct = {value for _label, value in legacy_values}
    legacy = next(iter(legacy_distinct)) if len(legacy_distinct) == 1 else None
    reason = ""
    conflict = False
    if invalid_fields:
        conflict = True
        reason = "invalid sponsorship field value(s): " + ", ".join(invalid_fields)
    elif len(legacy_distinct) > 1:
        conflict = True
        reason = "legacy sponsorship aliases disagree"
    elif legacy is not None and canonical:
        any_canonical_true = any(value is True for value in canonical.values())
        all_canonical_false = all(value is False for value in canonical.values())
        if legacy is False and any_canonical_true:
            conflict = True
            reason = "legacy sponsorship aliases conflict with canonical sponsorship fields"
        elif legacy is True and all_canonical_false:
            # A legacy single-value need cannot safely override an explicit canonical
            # "no sponsorship" period; the remaining period is ambiguous.
            conflict = True
            reason = "legacy sponsorship aliases conflict with canonical sponsorship fields"

    now = canonical.get("now")
    future = canonical.get("future")
    if conflict:
        now = None
        future = None
    elif legacy is not None:
        if now is None:
            now = legacy
        if future is None:
            future = legacy
    return {
        "now": now,
        "future": future,
        "conflict": conflict,
        "ambiguous": conflict,
        "has_canonical": bool(canonical),
        "has_legacy": bool(legacy_values),
        "reason": reason,
    }


def _states_no_sponsorship(text: str) -> bool:
    lowered = str(text or "").lower()
    return bool(re.search(r"(no|not|unable|without|does not|cannot|will not).{0,20}"
                          r"(sponsor|visa)", lowered)
                or re.search(r"(sponsor|visa).{0,20}(unavailable|not available)", lowered))


def _constraint_periods(text: str, category: str) -> tuple[str, ...]:
    """Infer whether a posting constraint concerns current and/or future sponsorship."""
    lowered = str(text or "").lower()
    mentions_future = bool(re.search(
        r"\b(future|later|eventually|long[- ]term|after\s+starting)\b", lowered
    ))
    mentions_now = bool(re.search(
        r"\b(now|current|currently|present|immediate|immediately|existing|today)\b",
        lowered,
    ))
    if mentions_future and not mentions_now:
        return ("future",)
    if mentions_now and not mentions_future:
        return ("now",)
    if mentions_now and mentions_future:
        return ("now", "future")
    if category == "work_authorization" or re.search(
            r"\b(authori[sz]ed\s+to\s+work|right\s+to\s+work|work\s+authori[sz]ation|"
            r"eligible\s+to\s+work)\b", lowered):
        return ("now",)
    return ("now", "future")


def _no_sponsorship_result(text: str, category: str, state: dict) -> tuple[str, str]:
    if state["conflict"]:
        return ("needs_confirmation",
                "profile sponsorship information is ambiguous (" + state["reason"]
                + "); explicit confirmation required")
    periods = _constraint_periods(text, category)
    values = [(period, state.get(period)) for period in periods]
    if any(value is True for _period, value in values):
        required = "now" if state.get("now") is True else "future"
        if state.get("now") is True and state.get("future") is True:
            required = "now and future"
        return ("hard_block",
                "posting states sponsorship is unavailable and profile explicitly "
                f"indicates sponsorship is required ({required})")
    missing = [period for period, value in values if value is None]
    if missing:
        return ("needs_confirmation",
                "profile does not explicitly establish sponsorship need for "
                + " and ".join(missing)
                + "; explicit confirmation required (status/visa text is not used to infer eligibility)")
    return ("satisfied", "profile explicitly indicates no sponsorship is required")


def _legal_constraint_results(analysis: dict, profile: dict) -> list[dict]:
    results = []
    constraints = analysis.get("potential_constraints", {})
    profile = profile if isinstance(profile, dict) else {}
    sponsorship_state = _sponsorship_profile_state(profile)
    clearance = _profile_value(profile, "clearance", "security_clearance",
                               "clearance_status")
    clearance_text = str(clearance).lower() if clearance is not None else ""
    clearance_bool = _profile_bool(profile, "clearance", "security_clearance")

    items = analysis.get("constraint_items")
    if not items:
        items = [
            {"category": category, "text": text, "section": "required"}
            for category in _LEGAL_CATEGORIES
            for text in constraints.get(category, [])
        ]
    for item in items:
        category = item.get("category")
        text = str(item.get("text", ""))
        section = item.get("section", "")
        if category not in _LEGAL_CATEGORIES:
            continue
        no_sponsor = _states_no_sponsorship(text)
        if category == "sponsorship":
            if not no_sponsor:
                status, reason = "needs_confirmation", \
                    "sponsorship statement requires explicit user confirmation"
            else:
                status, reason = _no_sponsorship_result(
                    text, category, sponsorship_state
                )
        elif category == "work_authorization":
            if sponsorship_state["conflict"]:
                status, reason = "needs_confirmation", (
                    "profile sponsorship information is ambiguous ("
                    + sponsorship_state["reason"] + "); explicit confirmation required"
                )
            elif no_sponsor:
                status, reason = _no_sponsorship_result(
                    text, category, sponsorship_state
                )
            else:
                periods = _constraint_periods(text, category)
                values = [(period, sponsorship_state.get(period)) for period in periods]
                if any(value is True for _period, value in values):
                    needed = [period for period, value in values if value is True]
                    status, reason = "needs_confirmation", (
                        "profile indicates sponsorship is required ("
                        + " and ".join(needed)
                        + "); work authorization eligibility requires explicit confirmation"
                    )
                elif any(value is None for _period, value in values):
                    missing = [period for period, value in values if value is None]
                    status, reason = "needs_confirmation", (
                        "profile does not explicitly establish work authorization or "
                        "sponsorship need for " + " and ".join(missing)
                        + " (status/visa text is not used to infer eligibility)"
                    )
                else:
                    status, reason = "satisfied", (
                        "profile explicitly indicates no sponsorship is required"
                    )
        else:  # clearance
            if clearance_bool is True or any(word in clearance_text for word in
                                             ("active", "yes", "eligible", "ts", "secret")):
                status, reason = "satisfied", "profile explicitly records a clearance"
            elif clearance is not None and (clearance_bool is False or
                                            any(word in clearance_text for word in
                                                ("none", "no", "not eligible"))):
                status, reason = "hard_block", \
                    "posting requires clearance and profile explicitly records none"
            else:
                status, reason = "needs_confirmation", \
                    "clearance requirement is not established in the profile"
        if section == "preferred" and status == "hard_block":
            status = "needs_confirmation"
            reason = "preferred (not mandatory) constraint; " + reason
        results.append({"category": category, "requirement": text, "status": status,
                        "reason": reason, "section": section})
    return results


def _preference_results(job: dict, analysis: dict, preferences: dict,
                        jd_text: str = "") -> dict:
    preferences = preferences if isinstance(preferences, dict) else {}
    role = analysis.get("role", {})
    location = str(role.get("location") or job.get("location") or "").lower()
    title = str(role.get("title") or job.get("title") or "")
    work_mode = role.get("work_mode", "unknown")
    mismatches = []
    hard_exclusions = [str(item).lower() for item in
                       preferences.get("hard_exclusions", []) if str(item).strip()]
    exclusions = [str(item).lower() for item in
                  preferences.get("exclusions", []) if str(item).strip()]
    searchable = (title + " " + " ".join(analysis.get("constraint_text", [])) + " " +
                  str(jd_text or analysis.get("text", ""))).lower()
    for phrase in hard_exclusions:
        if phrase and phrase in searchable:
            return {"hard_block": True, "reason": f"hard exclusion matched: {phrase}",
                    "mismatches": mismatches, "title_note": ""}
    for phrase in exclusions:
        if phrase and phrase in searchable:
            mismatches.append(f"excluded preference matched: {phrase}")

    locations = [str(item).lower() for item in preferences.get("locations", [])
                 if str(item).strip()]
    if locations and location:
        if not any(item in location or location in item for item in locations):
            mismatches.append("location differs from preferred locations")
    elif locations and not location:
        mismatches.append("job location is unknown")

    modes = [str(item).lower() for item in preferences.get("work_modes", [])
             if str(item).strip()]
    if modes and work_mode == "unknown":
        mismatches.append("work mode is unknown")
    elif modes and work_mode not in modes:
        mismatches.append(f"work mode '{work_mode}' differs from preferences")

    employment_types = preferences_service.normalize_employment_types(
        preferences.get("employment_types", [])
    )
    job_type_raw = str(role.get("employment_type") or "unknown").strip().lower()
    job_type = (preferences_service.normalize_employment_type(job_type_raw).lower()
                if job_type_raw and job_type_raw != "unknown" else "unknown")
    if employment_types and job_type == "unknown":
        mismatches.append("employment type is unknown")
    elif employment_types and not any(item.lower() in job_type or job_type in item.lower()
                                      for item in employment_types):
        mismatches.append(f"employment type '{job_type}' differs from preferences")

    floor = preferences.get("salary_floor")
    if isinstance(floor, (int, float)) and not isinstance(floor, bool):
        ranges = analysis.get("salary_ranges", [])
        if ranges and max(item.get("max", 0) for item in ranges) < floor:
            mismatches.append("stated salary range is below the salary floor")

    target_titles = [str(item).lower() for item in preferences.get("target_titles", [])
                     if str(item).strip()]
    title_note = ""
    if target_titles and title:
        if not any(item in title.lower() or title.lower() in item for item in target_titles):
            title_note = "title differs from target titles; title difference is not scored"
    return {"hard_block": False, "reason": "", "mismatches": mismatches,
            "title_note": title_note}


def _add_unique(target: list, value):
    text = str(value).strip()
    if text and text not in target:
        target.append(text)


def _evaluate_requirements(analysis: dict, evidence: dict) -> dict:
    required = analysis.get("required", {})
    preferred = analysis.get("preferred", {})
    responsibilities = list(dict.fromkeys(
        [*analysis.get("responsibilities", []),
         *required.get("responsibilities", [])]
    ))
    preferred_responsibilities = list(preferred.get("responsibilities", []))

    skill_results = [_term_result(term, evidence) for term in required.get("skills", [])]
    preferred_skill_results = [
        _term_result(term, evidence) for term in preferred.get("skills", [])
    ]
    domain_results = [
        _term_result(term, evidence) for term in required.get("domain_knowledge", [])
    ]
    item_results = [
        _item_result(item, evidence) for item in required.get("items", [])
        if item.get("kind") not in ("constraint", "skill", "domain", "experience",
                                    "education", "certification")
    ]
    responsibility_results = [
        _item_result({
            "text": text, "kind": "responsibility",
            "terms": jd_analysis_service.terms_in(text, jd_analysis_service.TECH_TERMS),
            "domain_terms": jd_analysis_service.terms_in(
                text, jd_analysis_service.DOMAIN_TERMS),
            "years": None,
        }, evidence)
        for text in responsibilities
    ]
    experience_results = [
        _experience_result(item, evidence) for item in required.get("items", [])
        if item.get("kind") == "experience"
    ]
    education_results = [
        _education_result(item, evidence) for item in required.get("items", [])
        if item.get("kind") == "education"
    ]
    certification_results = [
        _certification_result(item, evidence) for item in required.get("items", [])
        if item.get("kind") == "certification"
    ]
    preferred_text_results = []
    preferred_education = []
    preferred_certifications = []
    for item in preferred.get("items", []):
        kind = item.get("kind")
        if kind == "constraint":
            continue
        if kind == "education":
            preferred_education.append(_education_result(item, evidence))
        elif kind == "certification":
            preferred_certifications.append(_certification_result(item, evidence))
        elif kind == "experience":
            preferred_text_results.append(_experience_result(item, evidence))
        else:
            preferred_text_results.append(_item_result(item, evidence))
    if not preferred_text_results and preferred.get("skills"):
        preferred_text_results = [
            _term_result(term, evidence) for term in preferred["skills"]
        ]

    return {
        "skills": skill_results,
        "preferred_skills": preferred_skill_results,
        "domain": domain_results,
        "items": item_results,
        "responsibilities": responsibility_results,
        "preferred_responsibilities": [
            _item_result({
                "text": text, "kind": "responsibility",
                "terms": jd_analysis_service.terms_in(text, jd_analysis_service.TECH_TERMS),
                "domain_terms": jd_analysis_service.terms_in(
                    text, jd_analysis_service.DOMAIN_TERMS),
                "years": None,
            }, evidence)
            for text in preferred_responsibilities
        ],
        "experience": experience_results,
        "education": education_results,
        "certifications": certification_results,
        "preferred_text": preferred_text_results,
        "preferred_education": preferred_education,
        "preferred_certifications": preferred_certifications,
    }


def evaluate_job(job, profile=None, *, preferences=None, candidate_evidence=None,
                 analysis=None, root=None) -> dict:
    """Evaluate one job and return structured, explainable match data."""
    if isinstance(job, str):
        job = {"jd_text": job}
    job = dict(job or {})
    jd_text = job.get("jd_text", job.get("description", ""))
    if not jd_text and job.get("jd_path"):
        try:
            jd_text = Path(job["jd_path"]).read_text(encoding="utf-8-sig", errors="replace")
        except OSError:
            jd_text = ""
    if analysis is None:
        analysis = jd_analysis_service.analyze_job_description(
            jd_text,
            title=job.get("title", ""), company=job.get("company", ""),
            location=job.get("location", ""), url=job.get("url", ""),
            job_id=job.get("job_id", ""), employment_type=job.get("employment_type", ""),
        )
    if profile is None:
        read = profile_service.read_profile(root)
        profile = read["profile"] if read["valid"] else None
    if candidate_evidence is None:
        if profile is None:
            candidate_evidence = candidate_evidence_service.load_candidate_evidence(root)
        else:
            candidate_evidence = candidate_evidence_service.build_candidate_evidence(
                profile, resume_text=job.get("resume_text", ""), root=root
            )
    if preferences is None:
        preferences = {}
        if profile and isinstance(profile.get("preferences"), dict):
            preferences = profile["preferences"]

    result = {
        "schema_version": SCHEMA_VERSION,
        "job": {
            **analysis.get("role", {}),
            "url": job.get("url", analysis.get("role", {}).get("url", "")),
            "job_id": job.get("job_id", analysis.get("role", {}).get("job_id", "")),
            **{key: job[key] for key in ("source", "posted", "folder", "key", "job_folder")
               if job.get(key) not in (None, "")},
        },
        "tier": None,
        "tier_label": TIER_LABELS[None],
        "match_score": None,
        "analysis_completeness": analysis.get("analysis_completeness", "missing"),
        "status": STATUS_INCOMPLETE,
        "confidence": "low",
        "strong_matching_qualifications": [],
        "partially_matching_qualifications": [],
        "transferable_experience": [],
        "missing_qualifications": [],
        "mandatory_requirement_gaps": [],
        "preferred_qualification_gaps": [],
        "potential_constraints": [],
        "items_requiring_confirmation": [],
        "needs_confirmation": False,
        "hard_constraint": False,
        "preference_mismatches": [],
        "constraint_evaluations": [],
        "score_breakdown": {},
        "jd_analysis": analysis,
        "candidate_sources": candidate_evidence.get("sources", {}),
        "candidate_warnings": candidate_evidence.get("warnings", []),
        "explanation": "",
    }

    if analysis.get("analysis_completeness") == "missing":
        result["explanation"] = (
            "The complete job description is unavailable, so the role cannot be evaluated. "
            "This is an incomplete analysis, not a weak match."
        )
        result["items_requiring_confirmation"].append("full job description")
        result["needs_confirmation"] = True
        return result
    if not candidate_evidence.get("usable"):
        result["status"] = STATUS_NEEDS_PROFILE
        result["explanation"] = (
            "The confirmed candidate profile has no usable professional evidence. "
            "Complete onboarding and confirm profile/resume details before matching."
        )
        result["needs_confirmation"] = True
        return result

    evaluations = _evaluate_requirements(analysis, candidate_evidence)
    required_components = {
        "skills": _component(evaluations["skills"]),
        "responsibilities": _component(evaluations["responsibilities"]),
        "domain": _component(evaluations["domain"]),
        "experience": _component(evaluations["experience"]),
        "education": _component(evaluations["education"]),
        "certifications": _component(evaluations["certifications"]),
    }
    preferred_results = [
        *evaluations["preferred_text"], *evaluations["preferred_education"],
        *evaluations["preferred_certifications"], *evaluations["preferred_responsibilities"],
    ]
    preferred_component = _component(preferred_results)
    required_score, used_components = _weighted_coverage(
        required_components, REQUIRED_COMPONENT_WEIGHTS
    )
    preferred_score = preferred_component["coverage"] if preferred_component["applicable"] else None
    preference = _preference_results(job, analysis, preferences, jd_text=jd_text)
    legal = _legal_constraint_results(analysis, profile or {})

    for term_result in evaluations["skills"]:
        term = term_result["term"]
        if term_result["status"] == "direct":
            _add_unique(result["strong_matching_qualifications"], term)
        elif term_result["status"] == "transferable":
            related = ", ".join(term_result["related"][:3])
            _add_unique(result["transferable_experience"], f"{term} (related: {related})")
        elif term_result["status"] == "partial":
            _add_unique(result["partially_matching_qualifications"], term)
            _add_unique(result["missing_qualifications"], term)
        else:
            _add_unique(result["missing_qualifications"], term)
            _add_unique(result["mandatory_requirement_gaps"], term)
    for term_result in evaluations["domain"]:
        term = term_result["term"]
        if term_result["status"] == "direct":
            _add_unique(result["strong_matching_qualifications"], term)
        elif term_result["status"] == "transferable":
            _add_unique(result["transferable_experience"], term)
        elif term_result["status"] in ("partial", "missing"):
            _add_unique(result["missing_qualifications"], term)

    for key, target in (("items", "mandatory_requirement_gaps"),
                        ("responsibilities", "mandatory_requirement_gaps")):
        for item in evaluations[key]:
            if item["status"] == "direct":
                _add_unique(result["strong_matching_qualifications"], item["text"])
            elif item["status"] == "transferable":
                _add_unique(result["transferable_experience"], item["text"])
            elif item["status"] == "partial":
                _add_unique(result["partially_matching_qualifications"], item["text"])
                _add_unique(result["mandatory_requirement_gaps"], item["text"])
            elif item["status"] == "missing":
                _add_unique(result["missing_qualifications"], item["text"])
                _add_unique(result[target], item["text"])
            else:
                _add_unique(result["items_requiring_confirmation"], item["text"])
    for key in ("experience", "education", "certifications"):
        for item in evaluations[key]:
            if item["status"] == "direct":
                _add_unique(result["strong_matching_qualifications"], item["text"])
            elif item["status"] == "partial":
                _add_unique(result["partially_matching_qualifications"], item["text"])
                _add_unique(result["mandatory_requirement_gaps"], item["text"])
            elif item["status"] == "missing":
                _add_unique(result["missing_qualifications"], item["text"])
                _add_unique(result["mandatory_requirement_gaps"], item["text"])
            else:
                _add_unique(result["items_requiring_confirmation"], item["text"])

    for item in preferred_results:
        label = item.get("text") or item.get("term") or ""
        if item["status"] == "missing":
            _add_unique(result["preferred_qualification_gaps"], label)
        elif item["status"] in ("partial", "transferable"):
            _add_unique(result["preferred_qualification_gaps"], label)
        elif item["status"] == "needs_confirmation":
            _add_unique(result["items_requiring_confirmation"], label)

    result["constraint_evaluations"] = legal
    for item in analysis.get("constraint_text", []):
        _add_unique(result["potential_constraints"], item)
    for item in legal:
        _add_unique(result["potential_constraints"], item["requirement"])
        if item["status"] == "needs_confirmation":
            _add_unique(result["items_requiring_confirmation"], item["requirement"])
    result["preference_mismatches"] = list(preference["mismatches"])
    hard_block = preference["hard_block"] or any(
        item["status"] == "hard_block" for item in legal
    )
    needs_confirmation = bool(result["items_requiring_confirmation"]) or any(
        item["status"] == "needs_confirmation" for item in legal
    )
    result["hard_constraint"] = hard_block
    result["needs_confirmation"] = needs_confirmation
    if preference["reason"]:
        _add_unique(result["potential_constraints"], preference["reason"])

    required_coverage = required_score if required_score is not None else 0.0
    missing_core = len(result["mandatory_requirement_gaps"])
    if hard_block:
        tier = "C"
    elif required_score is None:
        tier = "B" if any(component["applicable"] for component in required_components.values()) \
            else None
    elif required_coverage >= TIER_A_COVERAGE and missing_core <= TIER_A_MAX_CORE_GAPS and \
            (not required_components["responsibilities"]["applicable"]
             or required_components["responsibilities"]["coverage"] >= 0.5):
        tier = "A"
    elif required_coverage >= TIER_B_COVERAGE:
        tier = "B"
    else:
        tier = "C"
    if tier is None:
        status = STATUS_INCOMPLETE
    elif analysis.get("analysis_completeness") != "complete":
        status = STATUS_CONFIRM
    elif needs_confirmation:
        status = STATUS_CONFIRM
    else:
        status = STATUS_COMPLETE
    if preference["title_note"]:
        result["title_alignment_note"] = preference["title_note"]

    base_score = None
    if required_score is not None:
        base_score = required_score * 100
        if preferred_score is not None:
            base_score = 0.85 * base_score + 0.15 * preferred_score * 100
    preference_penalty = min(len(preference["mismatches"]) * 10, 30)
    final_score = None if base_score is None else round(max(0.0, base_score - preference_penalty))
    result.update({
        "tier": tier,
        "tier_label": TIER_LABELS.get(tier, "Incomplete"),
        "match_score": final_score,
        "status": status,
        "confidence": ("high" if status == STATUS_COMPLETE
                       else "medium" if status == STATUS_CONFIRM else "low"),
        "score_breakdown": {
            "required": required_components,
            "preferred": preferred_component,
            "required_coverage": None if required_score is None else round(required_score, 3),
            "preferred_coverage": None if preferred_score is None else round(preferred_score, 3),
            "base_score": None if base_score is None else round(base_score, 1),
            "preference_penalty": preference_penalty,
            "final_score": final_score,
            "weights": REQUIRED_COMPONENT_WEIGHTS,
            "evidence_weights": EVIDENCE_WEIGHTS,
        },
    })
    result["explanation"] = _explanation(result, analysis, candidate_evidence,
                                         required_score, missing_core, hard_block,
                                         needs_confirmation)
    return result


def _explanation(result: dict, analysis: dict, evidence: dict, coverage, missing_core,
                 hard_block, needs_confirmation) -> str:
    if hard_block:
        return ("Tier C: a hard constraint or explicitly configured hard exclusion makes this "
                "role unsuitable. " + result["items_requiring_confirmation"][0]
                if result["items_requiring_confirmation"] else
                "Tier C: a hard constraint or explicit exclusion makes this role unsuitable.")
    tier = result["tier"] or "incomplete"
    parts = [f"Tier {tier} ({result['tier_label']})."]
    if coverage is not None:
        parts.append(f"Mandatory coverage is {coverage * 100:.0f}% across applicable "
                     "requirement categories; preferred evidence is scored separately.")
    if result["strong_matching_qualifications"]:
        parts.append("Direct support: " + "; ".join(
            result["strong_matching_qualifications"][:5]) + ".")
    if result["transferable_experience"]:
        parts.append("Transferable support: " + "; ".join(
            result["transferable_experience"][:3]) + ".")
    if result["mandatory_requirement_gaps"]:
        parts.append("Mandatory evidence gaps (missing supporting evidence, not proof of lack): " +
                     "; ".join(result["mandatory_requirement_gaps"][:5]) + ".")
    if result["preferred_qualification_gaps"]:
        parts.append("Preferred gaps do not by themselves make this a weak match: " +
                     "; ".join(result["preferred_qualification_gaps"][:3]) + ".")
    if needs_confirmation:
        parts.append("Items requiring user confirmation remain unresolved.")
    if result["preference_mismatches"]:
        parts.append("Soft preference mismatches reduce ranking: " +
                     "; ".join(result["preference_mismatches"]) + ".")
    if analysis.get("analysis_completeness") != "complete":
        parts.append("The job description was incomplete or ambiguous; this is not proof of "
                     "weak candidate qualifications.")
    if result["tier"] == "C":
        parts.append("The role is weak because core mandatory evidence is absent or a hard "
                     "constraint applies, not because of title wording.")
    return " ".join(parts)


def rank_jobs(jobs, profile=None, *, preferences=None, root=None,
              tiers=None, min_score=None, include_incomplete=True,
              candidate_evidence=None) -> list[dict]:
    """Evaluate and sort jobs deterministically; all jobs are returned unless filters are set."""
    evaluated = []
    for index, job in enumerate(jobs or []):
        result = evaluate_job(job, profile=profile, preferences=preferences,
                              candidate_evidence=candidate_evidence, root=root)
        if not include_incomplete and result["tier"] is None:
            continue
        if tiers and result["tier"] not in set(tiers):
            continue
        if min_score is not None and (result["match_score"] is None
                                      or result["match_score"] < min_score):
            continue
        result["_input_index"] = index
        evaluated.append(result)
    evaluated.sort(key=_rank_key)
    for rank, result in enumerate(evaluated, start=1):
        result["rank"] = rank
        result["ranking"] = {
            "tier_rank": TIER_ORDER.get(result["tier"], 3),
            "match_score": result["match_score"],
            "preference_mismatches": len(result["preference_mismatches"]),
            "job_url": result["job"].get("url", ""),
            "reason": _rank_reason(result),
        }
    return evaluated


def rank_evaluated(evaluated, *, tiers=None, min_score=None,
                   include_incomplete=True) -> tuple[list[dict], list[dict]]:
    """Rank already-evaluated results and return (selected, omitted) explicitly."""
    selected = []
    omitted = []
    for result in evaluated or []:
        excluded = False
        if not include_incomplete and result.get("tier") is None:
            excluded = True
        if tiers and result.get("tier") not in set(tiers):
            excluded = True
        if min_score is not None and (result.get("match_score") is None
                                      or result["match_score"] < min_score):
            excluded = True
        if excluded:
            omitted.append({"job": result["job"], "tier": result["tier"],
                            "status": result["status"],
                            "reason": "excluded by explicit ranking filters"})
            continue
        selected.append(result)
    selected.sort(key=_rank_key)
    for rank, result in enumerate(selected, start=1):
        result["rank"] = rank
        result["ranking"] = {
            "tier_rank": TIER_ORDER.get(result["tier"], 3),
            "match_score": result["match_score"],
            "preference_mismatches": len(result["preference_mismatches"]),
            "job_url": result["job"].get("url", ""),
            "reason": _rank_reason(result),
        }
    return selected, omitted


def _rank_key(result: dict):
    return (
        TIER_ORDER.get(result["tier"], 3),
        -(result["match_score"] if result["match_score"] is not None else -1),
        len(result["preference_mismatches"]),
        result["job"].get("company", "").lower(),
        result["job"].get("title", "").lower(),
        result["job"].get("url", ""),
    )


def _rank_reason(result: dict) -> str:
    score = result.get("match_score")
    tier = result.get("tier") or "incomplete"
    score_text = f" score {score}" if score is not None else " no numeric score"
    return f"Tier {tier} rank{score_text}; {len(result.get('mandatory_requirement_gaps', []))} " \
           f"mandatory gaps; {len(result.get('preference_mismatches', []))} soft preference " \
           f"mismatches"


def rank_jobs_report(jobs, profile=None, *, preferences=None, root=None,
                     tiers=None, min_score=None, include_incomplete=True,
                     candidate_evidence=None) -> dict:
    """Ranking report that explicitly preserves filtered-out jobs instead of silently dropping."""
    evaluated = [
        evaluate_job(job, profile=profile, preferences=preferences,
                     candidate_evidence=candidate_evidence, root=root)
        for job in (jobs or [])
    ]
    all_results, omitted = rank_evaluated(
        evaluated, tiers=tiers, min_score=min_score,
        include_incomplete=include_incomplete,
    )
    return {
        "ranked": all_results,
        "omitted": omitted,
        "filters": {"tiers": tiers, "min_score": min_score,
                    "include_incomplete": include_incomplete},
        "ranking_explanation": [item["ranking"]["reason"] for item in all_results],
    }


def load_job_folder(folder) -> dict:
    """Load a saved job folder (`job_description.txt` minimal folders, legacy
    `job-description.md`, + optional tailoring.json metadata)."""
    folder = Path(folder)
    jd_path = None
    for name in ("job_description.txt", "job-description.md", "job-description.txt", "jd.md", "jd.txt"):
        candidate = folder / name
        if candidate.is_file():
            jd_path = candidate
            break
    jd_text = ""
    if jd_path is not None:
        try:
            jd_text = jd_path.read_text(encoding="utf-8-sig", errors="replace")
        except OSError:
            jd_text = ""
    meta = {}
    for name in ("tailoring.json", "job.json", "job-meta.json"):
        path = folder / name
        if path.is_file():
            try:
                data = json.loads(path.read_text(encoding="utf-8-sig"))
            except (OSError, ValueError):
                data = None
            if isinstance(data, dict):
                meta.update(data)
    return {
        "jd_text": jd_text,
        "jd_path": str(jd_path) if jd_path else "",
        "title": meta.get("title") or meta.get("job_title") or "",
        "company": meta.get("company") or "",
        "location": meta.get("location") or "",
        "url": meta.get("url") or meta.get("job_url") or "",
        "job_id": meta.get("job_id") or "",
        "employment_type": meta.get("employment_type") or "",
        "folder": str(folder),
    }


def explain_ranking(results: list[dict]) -> str:
    lines = []
    for result in results:
        lines.append(f"{result.get('rank', '?')}. {result['job'].get('title', '?')} "
                     f"@ {result['job'].get('company', '?')} — {result['tier_label']} "
                     f"({result.get('match_score')}); {result.get('ranking', {}).get('reason', '')}")
    return "\n".join(lines)
