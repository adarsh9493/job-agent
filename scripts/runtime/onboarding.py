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
    questionnaire_service,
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

    profile_parser = sub.add_parser("profile", help="show or set confirmed profile fields")
    profile_sub = profile_parser.add_subparsers(dest="profile_command", required=True)
    profile_sub.add_parser("show", help="print the confirmed profile (redacted output)")
    profile_set = profile_sub.add_parser(
        "set", help="set one dotted profile field, e.g. identity.phone <json-or-string>")
    profile_set.add_argument("path")
    profile_set.add_argument("value")

    questionnaire_parser = sub.add_parser(
        "questionnaire", help="canonical questionnaire (terminal, service-backed)")
    q_sub = questionnaire_parser.add_subparsers(
        dest="questionnaire_command", required=True)
    q_sub.add_parser("categories", help="list catalog categories")
    q_list = q_sub.add_parser("list", help="list questions with current state")
    q_list.add_argument("--category", default="")
    q_list.add_argument("--onboarding-only", action="store_true")
    q_show = q_sub.add_parser("show", help="show one question and its current state")
    q_show.add_argument("question_id")
    q_answer = q_sub.add_parser("answer", help="save an answer to a catalog question")
    q_answer.add_argument("question_id")
    q_answer.add_argument("value")
    q_answer.add_argument("--confirm", action="store_true",
                          help="explicitly confirm restricted/sensitive answer")
    q_update = q_sub.add_parser("update", help="update an existing answer (resets approval)")
    q_update.add_argument("question_id")
    q_update.add_argument("value")
    q_update.add_argument("--confirm", action="store_true",
                          help="explicitly confirm restricted/sensitive answer")
    q_clear = q_sub.add_parser("clear", help="clear an existing answer")
    q_clear.add_argument("question_id")
    q_skip = q_sub.add_parser("skip", help="skip a question")
    q_skip.add_argument("question_id")
    q_unskip = q_sub.add_parser("unskip", help="unskip a question")
    q_unskip.add_argument("question_id")
    q_review = q_sub.add_parser("review", help="review saved answers by category")
    q_review.add_argument("--category", default="")
    q_review.add_argument("--exclude-skipped", action="store_true")
    q_sub.add_parser("unanswered", help="list unanswered, unskipped questions")
    q_sub.add_parser("progress", help="questionnaire progress counts")
    q_approve = q_sub.add_parser(
        "approve", help="explicitly approve one answer globally for reuse")
    q_approve.add_argument("question_id")
    q_revoke = q_sub.add_parser("revoke", help="revoke global approval for one answer")
    q_revoke.add_argument("question_id")
    q_interactive = q_sub.add_parser(
        "interactive", help="prompt through unanswered questions in the terminal")
    q_interactive.add_argument("--category", default="")
    q_interactive.add_argument("--onboarding-only", action="store_true")
    q_interactive.add_argument("--all", action="store_true",
                               help="include already-answered questions")
    q_interactive.add_argument("--skip-blank", action="store_true",
                               help="skip questions left blank at the prompt")

    args = parser.parse_args(argv)

    if args.command == "init":
        import profile_paths
        resume_dir = profile_paths.resume_dir()
        resume_dir.mkdir(parents=True, exist_ok=True)
        prefs_path = profile_paths.user_preferences_path()
        prefs_path.parent.mkdir(parents=True, exist_ok=True)
        prefs_created = False
        if not prefs_path.is_file():
            prefs_path.write_text(
                "# User Job Search Preferences\n\n## Resume\n\n## Target Job Titles\n",
                encoding="utf-8")
            prefs_created = True
        bank = answer_bank_service.initialize()
        preferences = preferences_service.initialize_preferences()
        profile = {"ok": True, "path": str(profile_paths.profile_json()),
                   "resume_dir": str(resume_dir),
                   "user_preferences": str(prefs_path),
                   "user_preferences_created": prefs_created}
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

    if args.command == "profile":
        if args.profile_command == "show":
            read = profile_service.read_profile()
            _emit({"ok": bool(read.get("valid")), "exists": read.get("exists"),
                   "errors": read.get("errors", []),
                   "profile": read.get("profile") or {}})
            return 0 if read.get("exists") and read.get("valid") else 1
        # set: dotted path into the confirmed profile, validated before save;
        # unrelated fields are preserved and approval invalidation runs via
        # profile_service.save_profile.
        parts = [part for part in str(args.path or "").split(".") if part]
        if not parts or parts[0] in ("schema_version", "updated_at"):
            _emit({"ok": False, "error": "invalid profile path"})
            return 1
        read = profile_service.read_profile()
        if not read.get("valid"):
            _emit({"ok": False, "error": "profile is missing or invalid; left untouched",
                   "errors": read.get("errors", [])})
            return 1
        import copy as _copy
        payload = _copy.deepcopy(read.get("profile") or {})
        node = payload
        for part in parts[:-1]:
            if not isinstance(node, dict):
                _emit({"ok": False, "error": f"profile path {args.path!r} crosses a non-object field"})
                return 1
            if part not in node or not isinstance(node.get(part), dict):
                node[part] = {}
            node = node[part]
        if not isinstance(node, dict):
            _emit({"ok": False, "error": f"profile path {args.path!r} crosses a non-object field"})
            return 1
        node[parts[-1]] = _parse_value(args.value)
        validation = profile_service.validate_profile(payload)
        if not validation.get("valid"):
            _emit({"ok": False, "error": "profile validation failed",
                   "errors": validation.get("errors", [])})
            return 1
        result = profile_service.save_profile(payload)
        _emit({"ok": bool(result.get("ok")), "path": args.path,
               "error": result.get("error")})
        return 0 if result.get("ok") else 1

    if args.command == "questionnaire":
        def _q_result(result):
            _emit(result)
            return 0 if isinstance(result, dict) and result.get("ok") is not False else 1

        if args.questionnaire_command == "categories":
            _emit({"ok": True, "categories": questionnaire_service.list_categories()})
            return 0
        if args.questionnaire_command == "list":
            if args.category:
                try:
                    questions = questionnaire_service.category_questions(
                        args.category, onboarding_only=bool(args.onboarding_only))
                except questionnaire_service.QuestionnaireError as error:
                    _emit({"ok": False, "error": str(error)})
                    return 1
                _emit({"ok": True, "category": args.category, "questions": questions,
                       "count": len(questions)})
                return 0
            snapshot = questionnaire_service.questionnaire_snapshot(
                onboarding_only=bool(args.onboarding_only))
            questions = [
                q for category in snapshot.get("categories", [])
                for q in category.get("questions", [])
            ]
            _emit({"ok": True, "questions": questions, "count": len(questions),
                   "warnings": snapshot.get("warnings", [])})
            return 0
        if args.questionnaire_command == "show":
            question = questionnaire_service.get_question(args.question_id)
            if question is None:
                _emit({"ok": False, "error": f"unknown question_id {args.question_id!r}"})
                return 1
            _emit({"ok": True, "question": question})
            return 0
        if args.questionnaire_command == "answer":
            return _q_result(questionnaire_service.save_answer(
                args.question_id, _parse_value(args.value), confirm=bool(args.confirm)))
        if args.questionnaire_command == "update":
            return _q_result(questionnaire_service.update_answer(
                args.question_id, _parse_value(args.value), confirm=bool(args.confirm)))
        if args.questionnaire_command == "clear":
            return _q_result(questionnaire_service.clear_answer(args.question_id))
        if args.questionnaire_command == "skip":
            return _q_result(questionnaire_service.skip_question(args.question_id))
        if args.questionnaire_command == "unskip":
            return _q_result(questionnaire_service.unskip_question(args.question_id))
        if args.questionnaire_command == "review":
            return _q_result(questionnaire_service.review_answers(
                category_id=args.category or None,
                include_skipped=not args.exclude_skipped,
                include_profile=True))
        if args.questionnaire_command == "unanswered":
            snapshot = questionnaire_service.questionnaire_snapshot(onboarding_only=False)
            questions = [
                q for category in snapshot.get("categories", [])
                for q in category.get("questions", [])
                if not q.get("answered") and not q.get("skipped")
            ]
            _emit({"ok": True, "questions": questions, "count": len(questions)})
            return 0
        if args.questionnaire_command == "progress":
            _emit({"ok": True, **questionnaire_service.progress()})
            return 0
        if args.questionnaire_command == "approve":
            return _q_result(questionnaire_service.approve_answer(args.question_id))
        if args.questionnaire_command == "revoke":
            return _q_result(questionnaire_service.revoke_approval(args.question_id))
        if args.questionnaire_command == "interactive":
            snapshot = questionnaire_service.questionnaire_snapshot(
                onboarding_only=bool(args.onboarding_only))
            prompts = []
            for category in snapshot.get("categories", []):
                if args.category and category.get("id") != args.category:
                    continue
                for question in category.get("questions", []):
                    if not args.all and (question.get("answered") or question.get("skipped")):
                        continue
                    prompts.append(question)
            answered, skipped, failed = [], [], []
            for question in prompts:
                qid = question.get("question_id") or question.get("id") or ""
                print(f"\n[{question.get('category_id', '')}] {question.get('question', qid)}")
                if question.get("answer"):
                    print(f"  current: {question.get('answer')}")
                try:
                    raw = input("Answer (blank to leave): ").strip()
                except (EOFError, KeyboardInterrupt):
                    print()
                    break
                if not raw:
                    if args.skip_blank:
                        questionnaire_service.skip_question(qid)
                        skipped.append(qid)
                    continue
                result = questionnaire_service.save_answer(
                    qid, _parse_value(raw), confirm=True)
                if result.get("ok") is False:
                    failed.append({"question_id": qid, "error": result.get("error")})
                    print(f"  not saved: {result.get('error')}")
                else:
                    answered.append(qid)
                    print("  saved.")
            _emit({"ok": not failed, "answered": answered, "skipped": skipped,
                   "failed": failed, "prompted": len(prompts)})
            return 0 if not failed else 1

    return 2


if __name__ == "__main__":
    raise SystemExit(cli_privacy.run_safely(main))
