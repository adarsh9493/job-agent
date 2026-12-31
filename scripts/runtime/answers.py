#!/usr/bin/env python
"""Look up or manage answers in `my_profile/secrets/answer_bank.txt`.

    python scripts/runtime/answers.py init
    python scripts/runtime/answers.py find "Do you require sponsorship?"
    python scripts/runtime/answers.py find "Willing to relocate?" --approved-only
    python scripts/runtime/answers.py add "Willing to relocate?" "Yes"
    python scripts/runtime/answers.py update "Willing to relocate?" "No"
    python scripts/runtime/answers.py approve "Willing to relocate?"
    python scripts/runtime/answers.py revoke "Willing to relocate?"
    python scripts/runtime/answers.py review
    python scripts/runtime/answers.py needs-review
    python scripts/runtime/answers.py delete "Willing to relocate?"
    python scripts/runtime/answers.py count

New or edited answers start as `needs_review`; legal/immigration/sensitive questions are
`restricted` until the user explicitly approves that exact answer. Approval is content-bound and
is invalidated by edits, source/question/policy changes, or revocation. Only answers with a valid
explicit approval are returned by `find --approved-only` / `retrieve_approved_answers`.
Use `review --unified`, `profile-list`, `profile-approve`, and `profile-revoke` to manage the
unified Answer Bank including explicitly approved profile-backed facts.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

_SCRIPTS_DIR = Path(__file__).resolve().parents[1]
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

from _common import ANSWERS_PATH, emit, norm, read_json, today, words, write_json  # noqa: E402
from services import answer_bank_service as bank  # noqa: E402
from services import unified_answer_service  # noqa: E402
import cli_privacy  # noqa: E402

EMPTY = {"version": 1, "updated_at": today(), "answers": {}}


def missing_guidance() -> str:
    return bank.setup_guidance(ANSWERS_PATH)


def load() -> dict:
    data = read_json(ANSWERS_PATH, default=None)
    if not isinstance(data, dict) or not isinstance(data.get("answers"), dict):
        return dict(EMPTY)
    return data


def score(question: str, candidate: str) -> float:
    return bank.score(question, candidate)


def find(question: str, limit: int = 3, approved_only: bool = False) -> list[dict]:
    return bank.find_similar(question, limit=limit, path=ANSWERS_PATH,
                             approved_only=approved_only)


@cli_privacy.redact_io
def main(argv: list[str] | None = None) -> int:
    parser = cli_privacy.RedactingArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("init", help="create an empty answers bank if missing")

    finder = sub.add_parser("find", help="top matches for a question")
    finder.add_argument("question")
    finder.add_argument("--limit", type=int, default=3)
    finder.add_argument("--approved-only", action="store_true",
                        help="only return explicitly approved answers for automatic reuse")

    adder = sub.add_parser("add", help="record a new answer (starts as needs_review)")
    adder.add_argument("question")
    adder.add_argument("answer")

    updater = sub.add_parser("update", help="update an answer (resets to needs_review)")
    updater.add_argument("question")
    updater.add_argument("answer")

    deleter = sub.add_parser("delete", help="delete an answer")
    deleter.add_argument("question")

    reviewer = sub.add_parser("review", help="list answers with approval status")
    reviewer.add_argument("--status", choices=bank.VALID_STATUSES)
    reviewer.add_argument("--unified", action="store_true",
                          help="include global answers and profile-backed facts")

    profile_list = sub.add_parser("profile-list",
                                  help="list profile-backed facts eligible for approval")
    profile_list.add_argument("--all", action="store_true",
                              help="include profile-backed questions without a current value")
    profile_approve = sub.add_parser("profile-approve",
                                     help="explicitly approve an exact profile-backed fact")
    profile_approve.add_argument("question_id")
    profile_revoke = sub.add_parser("profile-revoke",
                                    help="revoke approval for a profile-backed fact")
    profile_revoke.add_argument("question_id")

    approver = sub.add_parser("approve", help="explicitly approve an answer for reuse")
    approver.add_argument("question")

    revoker = sub.add_parser("revoke", help="revoke approval for an answer")
    revoker.add_argument("question")

    sub.add_parser("needs-review", help="questions requiring user confirmation")
    sub.add_parser("count", help="how many answers are stored")

    groups_parser = sub.add_parser(
        "groups", help="grouped review of the unified Answer Bank by category")
    groups_parser.add_argument("--question", default="",
                               help="also show full entries matching this exact question")
    groups_parser.add_argument("--include-application", action="store_true",
                               help="include application-scoped answers in groups")

    args = parser.parse_args(argv)
    path = ANSWERS_PATH

    if args.command == "init":
        result = bank.initialize(path=path)
        emit(result)
        return 0 if result.get("ok") else 1

    if args.command == "find":
        payload = {"question": args.question,
                   "matches": bank.find_similar(args.question, limit=args.limit, path=path,
                                                approved_only=args.approved_only)}
        if not path.is_file():
            payload["setup"] = missing_guidance()
        emit(payload)
        return 0

    if args.command == "count":
        payload = {"answers": bank.count(path=path)}
        if not path.is_file():
            payload["setup"] = missing_guidance()
        emit(payload)
        return 0

    if args.command == "review":
        if args.unified:
            result = unified_answer_service.list_answers(
                root=None, status=args.status,
                include_global=True, include_profile=True,
            )
            emit({"ok": result.get("ok"), "answers": result.get("answers", []),
                  "summary": result.get("summary", {}),
                  "warnings": result.get("warnings", [])})
            return 0
        entries = bank.list_answers(path=path, status=args.status)
        payload = {"answers": entries}
        if not path.is_file():
            payload["setup"] = missing_guidance()
        emit(payload)
        return 0

    if args.command == "groups":
        result = unified_answer_service.list_answers(
            root=None, include_global=True, include_profile=True,
            include_application=bool(args.include_application),
        )
        groups = []
        for group in result.get("groups", []):
            groups.append({
                "name": group.get("name"),
                "total": group.get("count"),
                "approved": group.get("approved_count"),
                "unapproved": (group.get("needs_review_count", 0)
                               + group.get("restricted_count", 0)),
                "restricted": group.get("restricted_count"),
                "questions": [a.get("question") for a in group.get("answers", [])],
            })
        payload = {"ok": result.get("ok"), "groups": groups,
                   "summary": result.get("summary", {})}
        if args.question:
            matches = [
                answer for group in result.get("groups", [])
                for answer in group.get("answers", [])
                if answer.get("question") == args.question
            ]
            payload["question"] = args.question
            payload["entries"] = matches
            emit(payload)
            return 0 if matches else 1
        emit(payload)
        return 0

    if args.command == "profile-list":
        result = unified_answer_service.list_profile_facts(
            root=None, include_missing=bool(args.all)
        )
        emit(result)
        return 0 if result.get("ok") else 1

    if args.command == "profile-approve":
        result = unified_answer_service.approve_profile_fact(args.question_id, root=None)
        emit(result)
        return 0 if result.get("ok") else 1

    if args.command == "profile-revoke":
        result = unified_answer_service.revoke_profile_fact(args.question_id, root=None)
        emit(result)
        return 0 if result.get("ok") else 1

    if args.command == "needs-review":
        payload = {"questions": bank.needs_review_questions(path=path)}
        if not path.is_file():
            payload["setup"] = missing_guidance()
        emit(payload)
        return 0

    if args.command == "add":
        result = bank.add_question(args.question, args.answer, path=path)
        if not result.get("ok"):
            print(result.get("error", "unable to add answer"), file=sys.stderr)
            return 2
        emit({"ok": True, "question": result["question"], "answer": result["answer"],
              "status": result["status"], "answers": result["answer_count"]})
        return 0

    if args.command == "update":
        result = bank.update_answer(args.question, args.answer, path=path)
        if not result.get("ok"):
            print(result.get("error", "unable to update answer"), file=sys.stderr)
            return 1
        emit({"ok": True, "question": result["question"], "answer": result["answer"],
              "status": result["status"], "answers": result["answer_count"]})
        return 0

    if args.command == "delete":
        result = bank.delete_answer(args.question, path=path)
        if not result.get("ok"):
            print(result.get("error", "unable to delete answer"), file=sys.stderr)
            return 1
        emit({"ok": True, "deleted": result["deleted"], "answers": result["answer_count"]})
        return 0

    if args.command == "approve":
        result = bank.approve_answer(args.question, path=path)
        emit(result)
        return 0 if result.get("ok") else 1

    if args.command == "revoke":
        result = bank.revoke_approval(args.question, path=path)
        emit(result)
        return 0 if result.get("ok") else 1

    return 2


if __name__ == "__main__":
    raise SystemExit(cli_privacy.run_safely(main))
