#!/usr/bin/env python
"""Terminal adapter over the reusable onboarding services.

    python scripts/runtime/onboarding.py init
    python scripts/runtime/onboarding.py status [--text]
    python scripts/runtime/onboarding.py validate
    python scripts/runtime/onboarding.py resume <path-to-resume>
    python scripts/runtime/onboarding.py confirm-resume --approve
    python scripts/runtime/onboarding.py preferences show|validate|init
    python scripts/runtime/onboarding.py preferences set <key> <json-or-string>
    python scripts/runtime/onboarding.py tracker-init
    python scripts/runtime/onboarding.py tracker-status

All business logic lives in `scripts/services/` so a future UI/API layer can call the same
functions directly. Output is JSON; no profile values or secrets are printed.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

_RUNTIME_DIR = Path(__file__).resolve().parent
_SCRIPTS_DIR = _RUNTIME_DIR.parent
for _entry in (str(_RUNTIME_DIR), str(_SCRIPTS_DIR)):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

from services import (  # noqa: E402
    answer_bank_service,
    preferences_service,
    privacy,
    profile_service,
    readiness,
    resume_service,
    tracker_service,
)
import cli_privacy  # noqa: E402

_ACTIVE_ROOT = None


def _emit(payload) -> None:
    print(json.dumps(privacy.redact_sensitive(payload, root=_ACTIVE_ROOT), ensure_ascii=False,
                     separators=(",", ":")))


def _emit_text(text) -> None:
    print(privacy.redact_text(text, root=_ACTIVE_ROOT))


def _parse_value(text: str):
    try:
        return json.loads(text)
    except ValueError:
        return text


def main(argv: list[str] | None = None) -> int:
    global _ACTIVE_ROOT
    parser = cli_privacy.RedactingArgumentParser(description=__doc__.splitlines()[0])
    _ACTIVE_ROOT = cli_privacy.redaction_root(None)
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("init", help="initialize the profile tree, blank profile.json, and empty bank")

    status_parser = sub.add_parser("status", help="structured profile readiness report")
    status_parser.add_argument("--text", action="store_true", help="plain-text summary")

    sub.add_parser("validate", help="validate profile.json structure and safety rules")

    resume_parser = sub.add_parser("resume", help="extract a resume review artifact (not saved)")
    resume_parser.add_argument("path")

    confirm_parser = sub.add_parser("confirm-resume",
                                    help="save reviewed resume extraction after explicit approval")
    confirm_parser.add_argument("--approve", action="store_true",
                                help="explicitly confirm the reviewed extraction")
    confirm_parser.add_argument("--review", default=None, help="review artifact path")

    preferences_parser = sub.add_parser("preferences", help="manage job preferences")
    preferences_sub = preferences_parser.add_subparsers(dest="preferences_command",
                                                        required=True)
    preferences_sub.add_parser("init", help="initialize empty preferences if missing")
    preferences_sub.add_parser("show", help="show current preferences")
    preferences_sub.add_parser("validate", help="validate preference types")
    set_parser = preferences_sub.add_parser("set", help="set one preference key")
    set_parser.add_argument("key")
    set_parser.add_argument("value")

    sub.add_parser("tracker-init", help="explicitly create the empty Excel tracker if missing")
    sub.add_parser("tracker-status", help="validate the Excel tracker schema")

    sub.add_parser("answer-bank-init", help="initialize an empty Answer Bank if missing")

    args = parser.parse_args(argv)

    if args.command == "init":
        profile = profile_service.initialize_profile()
        bank = answer_bank_service.initialize()
        preferences = preferences_service.initialize_preferences()
        ok = all(result.get("ok") for result in (profile, bank, preferences))
        _emit({"ok": ok, "profile": profile, "answer_bank": bank, "preferences": preferences})
        return 0 if ok else 1

    if args.command == "status":
        report = readiness.build_readiness_report()
        if args.text:
            _emit_text(readiness.render_report_text(report, root=_ACTIVE_ROOT))
        else:
            _emit(report)
        return 0

    if args.command == "validate":
        result = profile_service.validate_profile()
        _emit(result)
        return 0 if result.get("valid") else 1

    if args.command == "resume":
        result = resume_service.create_review_artifact(args.path)
        _emit(result)
        return 0 if result.get("ok") else 1

    if args.command == "confirm-resume":
        result = resume_service.confirm_review(approve=args.approve, review_path=args.review)
        _emit(result)
        return 0 if result.get("ok") else 1

    if args.command == "preferences":
        if args.preferences_command == "init":
            result = preferences_service.initialize_preferences()
            _emit(result)
            return 0 if result.get("ok") else 1
        if args.preferences_command == "show":
            prefs = preferences_service.load_preferences()
            validation = preferences_service.validate_preferences(prefs)
            _emit({"preferences": prefs, "validation": validation})
            return 0
        if args.preferences_command == "validate":
            result = preferences_service.validate_preferences()
            _emit(result)
            return 0 if result.get("valid") else 1
        result = preferences_service.update_preferences(
            {args.key: _parse_value(args.value)}
        )
        _emit(result)
        return 0 if result.get("ok") else 1

    if args.command == "tracker-init":
        result = tracker_service.initialize_tracker()
        _emit(result)
        return 0 if result.get("ok") else 1

    if args.command == "tracker-status":
        result = tracker_service.validate_tracker()
        _emit(result)
        return 0 if result.get("status") == "Ready" else 1

    if args.command == "answer-bank-init":
        result = answer_bank_service.initialize()
        _emit(result)
        return 0 if result.get("ok") else 1

    return 2


if __name__ == "__main__":
    raise SystemExit(cli_privacy.run_safely(main))
