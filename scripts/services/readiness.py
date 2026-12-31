"""Structured profile readiness report for onboarding and future UI display."""
from __future__ import annotations

import sys
from pathlib import Path

_RUNTIME = Path(__file__).resolve().parents[1] / "runtime"
if str(_RUNTIME) not in sys.path:
    sys.path.insert(0, str(_RUNTIME))

import profile_paths  # noqa: E402
from . import (  # noqa: E402
    answer_bank_service,
    preferences_service,
    privacy,
    profile_service,
    resume_service,
    scanning_service,
    storage,
    tracker_service,
)

READY = "Ready"
MISSING = "Missing"
OPTIONAL = "Optional"
NEEDS_REVIEW = "Needs review"
INVALID = "Invalid"
_STATUS_RANK = {READY: 0, OPTIONAL: 1, NEEDS_REVIEW: 2, MISSING: 3, INVALID: 4}


def _worst(statuses) -> str:
    statuses = [status for status in statuses if status]
    if not statuses:
        return READY
    return max(statuses, key=lambda status: _STATUS_RANK.get(status, 0))


def _operation(status: str, message: str, next_step: str = "", checks=None) -> dict:
    result = {
        "status": status,
        "ready": status in (READY, OPTIONAL),
        "message": message,
    }
    if next_step:
        result["next_step"] = next_step
    if checks is not None:
        result["checks"] = checks
    return result


def _identity_status(profile: dict) -> tuple[str, list[str]]:
    identity = profile.get("identity") if isinstance(profile.get("identity"), dict) else {}
    missing = [field for field in ("legal_name", "email", "phone")
               if not str(identity.get(field) or "").strip()]
    if missing:
        return MISSING, missing
    return READY, []


def build_readiness_report(root=None) -> dict:
    """Evaluate each operation independently; never reads secrets or exposes values."""
    profile_read = profile_service.read_profile(root)
    profile = profile_read.get("profile") if profile_read.get("valid") else None
    profile_validation = {
        "exists": profile_read["exists"],
        "valid": profile_read["valid"],
        "status": profile_read["status"],
        "errors": list(profile_read.get("errors", [])),
        "warnings": list(profile_read.get("warnings", [])),
        "path": profile_read["path"],
    }
    preference_data = preferences_service.load_preferences(root) if profile else {}
    preference_validation = preferences_service.validate_preferences(preference_data)
    resume = resume_service.resume_status(root)
    answers = answer_bank_service.summary(root=root)
    tracker = tracker_service.validate_tracker(root)

    identity_status = MISSING
    missing_identity: list[str] = []
    identity_ready = False
    work_auth_ready = False
    if profile is not None:
        identity_status, missing_identity = _identity_status(profile)
        identity_ready = identity_status == READY
        work = profile.get("work_authorization")
        work_auth_ready = bool(isinstance(work, dict) and str(work.get("status") or "").strip())

    # Profile initialization / basic profile readiness.
    if not profile_read["exists"]:
        profile_op = _operation(
            MISSING, "profile.json is missing",
            "run onboarding init, then import and confirm your master resume",
        )
    elif not profile_read["valid"]:
        profile_op = _operation(
            INVALID, "profile.json is invalid: " + "; ".join(profile_read.get("errors", [])),
            "fix profile.json validation errors without overwriting unrelated data",
        )
    elif resume.get("unconfirmed_review"):
        profile_op = _operation(
            NEEDS_REVIEW, "resume extraction is awaiting user confirmation",
            "review my_profile/resume/ and my_profile/user_preferences/user_preferences.md, then run onboarding confirm-resume --approve",
        )
    elif not identity_ready:
        profile_op = _operation(
            MISSING, "required identity fields missing: " + ", ".join(missing_identity),
            "fill identity.legal_name, identity.email, and identity.phone",
        )
    else:
        profile_op = _operation(READY, "profile.json is valid and has required identity fields")

    # Resume-based tailoring: master resume + profile legal name; independent of answer bank/tracker.
    if profile_read["exists"] and not profile_read["valid"]:
        tailoring_op = _operation(INVALID, "profile.json is invalid",
                                  "fix profile.json validation errors")
    elif resume.get("status") == MISSING:
        tailoring_op = _operation(
            MISSING, "no master resume found",
            "run onboarding resume <path> and confirm the reviewed extraction",
        )
    elif resume.get("unconfirmed_review"):
        tailoring_op = _operation(
            NEEDS_REVIEW, "resume extraction has not been confirmed",
            "review the resume review artifact and run onboarding confirm-resume --approve",
        )
    elif profile is None:
        tailoring_op = _operation(
            MISSING, "profile.json is missing",
            "run onboarding init and confirm your master resume",
        )
    else:
        legal_name = ""
        if isinstance(profile.get("identity"), dict):
            legal_name = str(profile["identity"].get("legal_name") or "").strip()
        if not legal_name:
            tailoring_op = _operation(
                MISSING, "identity.legal_name is missing",
                "confirm reviewed resume details or add identity.legal_name",
            )
        else:
            tailoring_op = _operation(
                READY, "master resume and profile identity are ready for tailoring",
            )

    # Job scanning prerequisites: usable job-board sources (built-in registry or
    # profile-defined boards) and valid preferences. There is no company
    # whitelist — legacy company files never block scanning — and missing
    # answer bank/tracker do not block scanning.
    if preference_validation.get("status") == INVALID:
        scanning_op = _operation(INVALID, "job preferences are invalid",
                                 "fix invalid preference value types")
    else:
        try:
            source_count = len(scanning_service.available_board_keys(root))
        except Exception:
            source_count = 0
        if not source_count:
            scanning_op = _operation(
                MISSING,
                "no usable job-board sources (no built-in adapters and no "
                "profile-defined boards)",
                "register a job board in secrets/preferences/job-boards.json "
                "or restore the built-in board adapters",
            )
        else:
            scanning_op = _operation(
                READY, f"{source_count} scanning sources available "
                       "(built-in and profile-defined boards; nationwide US discovery)",
            )

    # Answer Bank automatic reuse readiness.
    if answers["status"] == MISSING:
        bank_op = _operation(
            MISSING, answers.get("message", "answer bank is missing"),
            "run answers.py init (or onboarding init) and add answers explicitly",
        )
    elif answers["status"] == INVALID:
        bank_op = _operation(INVALID, answers.get("error", "answer bank is invalid"),
                             "repair the answer bank; existing data is left untouched")
    elif answers["answer_count"] == 0:
        bank_op = _operation(
            MISSING, "answer bank exists but is empty",
            "add answers with answers.py add, then explicitly approve them for reuse",
        )
    elif answers["needs_review_count"] or answers["restricted_count"] or \
            answers["approved_count"] == 0:
        bank_op = _operation(
            NEEDS_REVIEW,
            f"{answers['approved_count']} approved, {answers['needs_review_count']} need review, "
            f"{answers['restricted_count']} restricted (explicit approval required)",
            "review/approve answers with answers.py review and answers.py approve",
        )
    else:
        bank_op = _operation(
            READY, f"{answers['approved_count']} approved answers available for reuse",
        )

    # Application fill: needs valid profile, approved/available answer bank, resume, and tracker.
    fill_statuses = []
    fill_notes = []
    if profile_read["status"] == INVALID:
        fill_statuses.append(INVALID)
        fill_notes.append("profile.json invalid")
    elif profile is None or not identity_ready:
        fill_statuses.append(MISSING)
        fill_notes.append("profile identity incomplete")
    if not work_auth_ready:
        fill_statuses.append(NEEDS_REVIEW)
        fill_notes.append("work_authorization.status must be entered explicitly")
    if resume.get("status") == INVALID:
        fill_statuses.append(INVALID)
        fill_notes.append("resume invalid")
    elif resume.get("status") in (MISSING, NEEDS_REVIEW):
        fill_statuses.append(resume["status"])
        fill_notes.append("master resume not ready")
    if answers["status"] == MISSING:
        fill_statuses.append(MISSING)
        fill_notes.append("answer bank missing")
    elif answers["status"] == INVALID:
        fill_statuses.append(INVALID)
        fill_notes.append("answer bank invalid")
    elif answers["needs_review_count"] or answers["restricted_count"]:
        fill_statuses.append(NEEDS_REVIEW)
        fill_notes.append("answers require review or explicit approval")
    if tracker["status"] == MISSING:
        fill_statuses.append(MISSING)
        fill_notes.append("tracker missing")
    elif tracker["status"] == INVALID:
        fill_statuses.append(INVALID)
        fill_notes.append("tracker invalid")
    fill_status = _worst(fill_statuses)
    if fill_status == READY:
        fill_op = _operation(READY, "profile, resume, answer bank, and tracker are ready")
    else:
        fill_op = _operation(
            fill_status, "; ".join(fill_notes) or "not ready",
            "resolve the missing/needs-review items before filling applications",
        )

    # Preferences are optional for profile initialization and scanning.
    pref_status = preference_validation["status"]
    if pref_status == INVALID:
        pref_op = _operation(
            INVALID, "; ".join(preference_validation["errors"]),
            "fix invalid preference value types",
        )
    elif pref_status == OPTIONAL:
        pref_op = _operation(
            OPTIONAL, preference_validation.get("message", "no job preferences set yet"),
            "optionally add job preferences through onboarding preferences or the future UI",
        )
    else:
        pref_op = _operation(READY, "job preferences are valid")

    if tracker["status"] == MISSING:
        tracker_op = _operation(
            MISSING, tracker.get("message", "tracker workbook is missing"),
            "run onboarding tracker-init (or scripts/runtime/tracker.py init) when ready",
        )
    elif tracker["status"] == INVALID:
        tracker_op = _operation(
            INVALID, "; ".join(tracker.get("errors", ["tracker workbook invalid"])),
            "repair or move the invalid workbook; it was left untouched",
        )
    else:
        tracker_op = _operation(READY, "tracker workbook is valid with the fixed schema")

    operations = {
        "profile": profile_op,
        "resume_tailoring": tailoring_op,
        "job_scanning": scanning_op,
        "answer_bank_reuse": bank_op,
        "application_fill": fill_op,
        "preferences": pref_op,
        "tracker": tracker_op,
    }
    core_statuses = [op["status"] for op in operations.values()]
    overall_status = _worst(core_statuses)
    next_steps = []
    for name, operation in operations.items():
        step = operation.get("next_step")
        if step and operation["status"] not in (READY, OPTIONAL):
            next_steps.append(f"{name}: {step}")

    report = {
        "profile_root": str(profile_paths.profile_root(root)),
        "overall": {
            "status": overall_status,
            "operations_ready": sorted(name for name, op in operations.items()
                                       if op["ready"]),
            "operations_blocked": sorted(name for name, op in operations.items()
                                         if not op["ready"]),
        },
        "operations": operations,
        "checks": {
            "profile": profile_validation,
            "completeness": (
                profile_service.completeness(profile)
                if profile is not None else {"status": profile_read["status"]}
            ),
            "resume": resume,
            "answer_bank": answers,
            "preferences": {
                "status": pref_status,
                "valid": preference_validation["valid"],
                "errors": preference_validation["errors"],
                "warnings": preference_validation["warnings"],
                "empty": preference_validation["empty"],
            },
            "tracker": {
                "status": tracker["status"],
                "exists": tracker["exists"],
                "valid": tracker["valid"],
                "errors": tracker.get("errors", []),
            },
        },
        "next_steps": next_steps,
        "generated_at": storage.today(),
        "report_notes": {"vault_read": False, "personal_values_included": False},
    }
    return privacy.redact_sensitive(report, root=profile_paths.profile_root(root))


def render_report_text(report: dict, root=None) -> str:
    """Plain-text summary for terminal display (contains no profile field values)."""
    lines = [f"Profile root: {report['profile_root']}",
             f"Overall: {report['overall']['status']}"]
    for name, operation in report["operations"].items():
        lines.append(f"- {name}: {operation['status']} - {operation['message']}")
    if report["next_steps"]:
        lines.append("Next steps:")
        lines.extend(f"  {index}. {step}" for index, step in
                     enumerate(report["next_steps"], start=1))
    return privacy.redact_text("\n".join(lines), root=root)
