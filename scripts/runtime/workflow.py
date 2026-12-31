#!/usr/bin/env python
"""End-to-end Job Agent workflow terminal adapter.

    python scripts/runtime/workflow.py discover --postings postings.json
    python scripts/runtime/workflow.py attach-jd <key> --jd path/to/job-description.md
    python scripts/runtime/workflow.py review [--tiers A,B] [--show-omitted] [--text]
    python scripts/runtime/workflow.py inspect <key>
    python scripts/runtime/workflow.py select <key>
    python scripts/runtime/workflow.py prepare-resume <key> [--no-render]
    python scripts/runtime/workflow.py review-resume <key> --approve
    python scripts/runtime/workflow.py review-question <key> "<question>"
    python scripts/runtime/workflow.py answer-question <key> "<question>" "<answer>" [--approve]
    python scripts/runtime/workflow.py confirm-question <key> "<question>" --approve [--answer A]
    python scripts/runtime/workflow.py approve-answer <key> "<question>"
    python scripts/runtime/workflow.py edit-answer <key> "<question>" "<answer>"
    python scripts/runtime/workflow.py revoke-answer <key> "<question>"
    python scripts/runtime/workflow.py questions-reviewed <key> --confirm
    python scripts/runtime/workflow.py confirm-legal <key> <category> --approve
    python scripts/runtime/workflow.py submission-review <key>
    python scripts/runtime/workflow.py approve-submission <key> --approve
    python scripts/runtime/workflow.py record-submission <key> --confirm
    python scripts/runtime/workflow.py follow-up <key> [--note "..."]
    python scripts/runtime/workflow.py status

Thin adapter over `scripts/services/workflow_service.py`; all workflow state is stored in the
resolved profile runtime (`runtime/workflow.json`) and no command submits an application or clicks
a browser. Submission requires explicit human approval and confirmation.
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

from services import privacy, workflow_service  # noqa: E402
import cli_privacy  # noqa: E402

_ACTIVE_ROOT = None


def _emit(payload) -> None:
    print(json.dumps(privacy.redact_sensitive(payload, root=_ACTIVE_ROOT), ensure_ascii=False,
                     separators=(",", ":")))


def _emit_text(text) -> None:
    print(privacy.redact_text(text, root=_ACTIVE_ROOT))


def _load_postings(args) -> list:
    if args.postings:
        data = json.loads(Path(args.postings).read_text(encoding="utf-8-sig"))
        if isinstance(data, dict):
            data = data.get("postings") or data.get("jobs") or []
        if not isinstance(data, list):
            return []
        # JSON imports keep their provenance distinct from scanner results:
        # an explicit non-scanner source is preserved, while a missing source
        # (or one claiming fresh_scan verification) is labeled as a file import.
        for item in data:
            if isinstance(item, dict):
                source = str(item.get("source") or "").strip()
                if not source or source == "scanner" or source.startswith("fresh_scan"):
                    item["source"] = "import:json"
        return data
    if args.scan_company:
        from fresh_scan import BOARDS, BOARD_FIXES, fetch_board
        specs = BOARDS.get(args.scan_company, []) + BOARD_FIXES.get(args.scan_company, [])
        for spec in specs:
            jobs = fetch_board(spec)
            if jobs is not None:
                for job in jobs:
                    job["company"] = job.get("company") or args.scan_company
                    job["source"] = f"fresh_scan:{spec.get('type')}"
                return jobs
        return []
    return []


def main(argv: list[str] | None = None) -> int:
    global _ACTIVE_ROOT
    parser = cli_privacy.RedactingArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", default=None,
                        help="explicit profile root (default: env/default my_profile)")
    sub = parser.add_subparsers(dest="command", required=True)

    discover = sub.add_parser("discover", help="filter, analyze, evaluate, and rank postings")
    discover.add_argument("--postings", help="JSON list of posting dictionaries")
    discover.add_argument("--scan-company", help="scan one company board (network)")
    discover.add_argument("--max-days", type=int, default=7)
    discover.add_argument("--today", default=None, help="YYYY-MM-DD override for tests")
    discover.add_argument("--allow-unknown-date", action="store_true")

    attach = sub.add_parser("attach-jd", help="attach/refresh full JD and re-evaluate")
    attach.add_argument("key")
    attach.add_argument("--jd", required=True)

    review = sub.add_parser("review", help="review ranked opportunities")
    review.add_argument("--tiers", default="", help="comma-separated tiers, e.g. A,B")
    review.add_argument("--min-score", type=int, default=None)
    review.add_argument("--no-incomplete", action="store_true")
    review.add_argument("--show-omitted", action="store_true", default=True)
    review.add_argument("--text", action="store_true")

    inspect = sub.add_parser("inspect", help="inspect one opportunity's full analysis")
    inspect.add_argument("key")

    select = sub.add_parser("select", help="select an opportunity and create its job folder")
    select.add_argument("key")

    prepare = sub.add_parser("prepare-resume", help="prepare workspace/tailoring brief and generate")
    prepare.add_argument("key")
    prepare.add_argument("--no-render", action="store_true")

    review_resume = sub.add_parser("review-resume", help="explicitly approve a generated resume")
    review_resume.add_argument("key")
    review_resume.add_argument("--approve", action="store_true")
    review_resume.add_argument("--note", default="")

    review_q = sub.add_parser("review-question", help="search Answer Bank for a question")
    review_q.add_argument("key")
    review_q.add_argument("question")
    review_q.add_argument("--min-relevance", type=float, default=0.75)

    answer_q = sub.add_parser("answer-question", help="save a user-provided answer")
    answer_q.add_argument("key")
    answer_q.add_argument("question")
    answer_q.add_argument("answer")
    answer_q.add_argument("--approve", action="store_true")

    confirm_q = sub.add_parser("confirm-question", help="explicit per-use question confirmation")
    confirm_q.add_argument("key")
    confirm_q.add_argument("question")
    confirm_q.add_argument("--approve", action="store_true")
    confirm_q.add_argument("--answer", default=None)

    approve_a = sub.add_parser("approve-answer", help="approve an Answer Bank answer")
    approve_a.add_argument("key")
    approve_a.add_argument("question")

    edit_a = sub.add_parser("edit-answer", help="edit an answer (resets to needs_review)")
    edit_a.add_argument("key")
    edit_a.add_argument("question")
    edit_a.add_argument("answer")

    revoke_a = sub.add_parser("revoke-answer", help="revoke approval for an answer")
    revoke_a.add_argument("key")
    revoke_a.add_argument("question")

    reviewed_q = sub.add_parser("questions-reviewed", help="mark questions reviewed")
    reviewed_q.add_argument("key")
    reviewed_q.add_argument("--confirm", action="store_true")

    legal = sub.add_parser("confirm-legal", help="explicitly confirm a legal/eligibility constraint")
    legal.add_argument("key")
    legal.add_argument("category")
    legal.add_argument("--approve", action="store_true")
    legal.add_argument("--note", default="")

    sub_review = sub.add_parser("submission-review", help="show submission summary/blockers")
    sub_review.add_argument("key")

    approve_sub = sub.add_parser("approve-submission", help="explicit human approval before submit")
    approve_sub.add_argument("key")
    approve_sub.add_argument("--approve", action="store_true")
    approve_sub.add_argument("--note", default="")

    record = sub.add_parser("record-submission", help="record user-submitted application")
    record.add_argument("key")
    record.add_argument("--confirm", action="store_true")
    record.add_argument("--confirmation-file", default=None)
    record.add_argument("--note", default="")

    follow = sub.add_parser("follow-up", help="mark opportunity follow-up/completed")
    follow.add_argument("key")
    follow.add_argument("--note", default="")

    sub.add_parser("process-approved", help="process approved current/ batch: prepare, fill, verify (never submits)")
    reconcile = sub.add_parser("reconcile-email", aliases=["reconcile-gmail"],
                               help="apply email confirmation evidence to tracker")
    reconcile.add_argument("--evidence", required=True, help="structured evidence JSON file")
    sub.add_parser("migrate-folders", help="migrate legacy history folders into job_search roots")
    sub.add_parser("approved-batch", help="rescan job_search/current and list approved batch input")
    sub.add_parser("archive", help="archive genuinely Applied job folders (explicit)")

    sub.add_parser("status", help="workflow state overview")

    args = parser.parse_args(argv)
    root = Path(args.root) if args.root else None
    _ACTIVE_ROOT = cli_privacy.redaction_root(root)

    if args.command == "discover":
        postings = _load_postings(args)
        result = workflow_service.discover_jobs(
            root, postings,
            max_days=args.max_days, today=args.today,
            require_fresh=not args.allow_unknown_date,
        )
        _emit(result)
        return 0 if result.get("ok") else 1
    if args.command == "attach-jd":
        result = workflow_service.attach_job_description(root, args.key, jd_path=args.jd)
        _emit(result)
        return 0 if result.get("ok") else 1
    if args.command == "review":
        tiers = {tier.strip().upper() for tier in args.tiers.split(",") if tier.strip()}
        result = workflow_service.review_opportunities(
            root, tiers=tiers or None, min_score=args.min_score,
            include_incomplete=not args.no_incomplete, show_omitted=True,
        )
        if args.text:
            _emit_text(result["text"])
        else:
            _emit(result)
        return 0
    if args.command == "inspect":
        result = workflow_service.inspect_opportunity(root, args.key)
        _emit(result)
        return 0 if result.get("ok") else 1
    if args.command == "select":
        result = workflow_service.select_opportunity(root, args.key)
        _emit(result)
        return 0 if result.get("ok") else 1
    if args.command == "prepare-resume":
        result = workflow_service.prepare_resume(root, args.key, render=not args.no_render)
        _emit(result)
        return 0 if result.get("ok") else 1
    if args.command == "review-resume":
        result = workflow_service.approve_resume(root, args.key, approve=args.approve,
                                                 note=args.note)
        _emit(result)
        return 0 if result.get("ok") else 1
    if args.command == "review-question":
        result = workflow_service.review_question(root, args.key, args.question,
                                                  min_relevance=args.min_relevance)
        _emit(result)
        return 0 if result.get("ok") else 1
    if args.command == "answer-question":
        result = workflow_service.save_question_answer(
            root, args.key, args.question, args.answer, approve=args.approve
        )
        _emit(result)
        return 0 if result.get("ok") else 1
    if args.command == "confirm-question":
        result = workflow_service.confirm_question_for_job(
            root, args.key, args.question, approve=args.approve, answer=args.answer
        )
        _emit(result)
        return 0 if result.get("ok") else 1
    if args.command == "approve-answer":
        result = workflow_service.approve_question_answer(root, args.key, args.question,
                                                          approve=True)
        _emit(result)
        return 0 if result.get("ok") else 1
    if args.command == "edit-answer":
        result = workflow_service.edit_question_answer(root, args.key, args.question, args.answer)
        _emit(result)
        return 0 if result.get("ok") else 1
    if args.command == "revoke-answer":
        result = workflow_service.approve_question_answer(root, args.key, args.question,
                                                          approve=False)
        _emit(result)
        return 0 if result.get("ok") else 1
    if args.command == "questions-reviewed":
        result = workflow_service.mark_questions_reviewed(root, args.key, confirm=args.confirm)
        _emit(result)
        return 0 if result.get("ok") else 1
    if args.command == "confirm-legal":
        result = workflow_service.confirm_legal_constraint(
            root, args.key, args.category, approve=args.approve, note=args.note
        )
        _emit(result)
        return 0 if result.get("ok") else 1
    if args.command == "submission-review":
        result = workflow_service.submission_review(root, args.key)
        _emit(result)
        return 0 if result.get("ok") else 1
    if args.command == "approve-submission":
        result = workflow_service.approve_submission(root, args.key, approve=args.approve,
                                                     note=args.note)
        _emit(result)
        return 0 if result.get("ok") else 1
    if args.command == "record-submission":
        result = workflow_service.record_submission(
            root, args.key, confirm=args.confirm,
            confirmation_file=args.confirmation_file, note=args.note,
        )
        _emit(result)
        return 0 if result.get("ok") else 1
    if args.command == "follow-up":
        result = workflow_service.follow_up(root, args.key, note=args.note)
        _emit(result)
        return 0 if result.get("ok") else 1
    if args.command == "process-approved":
        result = workflow_service.process_approved_batch(root, progress=print)
        _emit(result)
        return 0 if result.get("ok") else 1
    if args.command in ("reconcile-email", "reconcile-gmail"):
        result = workflow_service.reconcile_gmail_evidence(root, args.evidence)
        _emit(result)
        return 0 if result.get("ok") else 1
    if args.command == "migrate-folders":
        result = workflow_service.migrate_legacy_job_folders(root)
        _emit(result)
        return 0 if result.get("ok") else 1
    if args.command == "approved-batch":
        result = workflow_service.approved_batch_from_folders(root)
        _emit(result)
        return 0 if result.get("ok") else 1
    if args.command == "archive":
        result = workflow_service.archive_applied_opportunities(root)
        _emit(result)
        return 0 if result.get("ok") else 1
    if args.command == "status":
        result = workflow_service.workflow_status(root)
        _emit(result)
        return 0
    return 2


if __name__ == "__main__":
    raise SystemExit(cli_privacy.run_safely(main))
