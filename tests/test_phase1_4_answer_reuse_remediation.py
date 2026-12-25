"""Phase 1.4 remediation tests for recommendation approval and exact matching.

All tests use temporary synthetic profiles. No private profile data is read or written.
"""
from __future__ import annotations

import copy
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for sub in ("scripts", "scripts/runtime", "scripts/services"):
    path = str(ROOT / sub)
    if path not in sys.path:
        sys.path.insert(0, path)

import profile_paths  # noqa: E402
from services import (  # noqa: E402
    answer_bank_service as banks,
    answer_match_service as matching,
    preferences_service as prefs,
    profile_service,
    ui_api_service as ui,
    unified_answer_service as unified,
    workflow_service as wf,
)

SYNTHETIC_PROFILE = {
    "schema_version": 1,
    "identity": {
        "legal_name": "Fixture User",
        "email": "fixture@example.test",
        "phone": "555-010-0100",
        "location": "Detroit, MI",
    },
    "work_authorization": {"status": "Fixture authorization"},
    "preferences": {},
    "education": ["B.S. Mechanical Engineering"],
    "experience": [{
        "title": "ADAS Validation Engineer",
        "employer": "Fixture Motors",
        "dates": "2020 - Present",
        "details": ["Developed HIL test plans for ADAS validation"],
    }],
    "skills": ["Python", "CANoe"],
    "projects": [],
    "certifications": ["Fixture Certificate"],
}


def make_root(temp_dir: str) -> Path:
    root = Path(temp_dir) / "profile"
    profile_service.initialize_profile(root)
    saved = profile_service.save_profile(copy.deepcopy(SYNTHETIC_PROFILE), root=root)
    assert saved["ok"], saved
    assert banks.initialize(root=root)["ok"]
    assert prefs.initialize_preferences(root)["ok"]
    return root


def add_opportunity(root: Path, key: str, *, job_id: str = "J1") -> None:
    state = wf.load_workflow_state(root)
    if not isinstance(state.get("opportunities"), dict):
        state = wf._default_state()
    job = {
        "title": "ADAS Validation Engineer",
        "company": "Fixture Motors",
        "location": "Detroit, MI",
        "url": f"https://example.test/job/{job_id}",
        "job_id": job_id,
        "source": "fixture",
    }
    state["opportunities"][key] = {
        "key": key,
        "job": job,
        "jd_text": "Fixture job description for ADAS validation work.",
        "jd_meta": {"fingerprint": f"fixture-fp-{job_id}"},
        "state": wf.STAGE_DISCOVERED,
        "match": {
            "job": job,
            "tier": "A",
            "match_score": 80,
            "preference_mismatches": [],
        },
        "resume": {},
        "questions": [],
        "legal_confirmations": {},
        "submission": {
            "approved": False, "approved_at": "", "approval_note": "",
            "submitted": False, "submitted_at": "", "confirmation_file": "",
            "tracker_recorded": False, "tracker_error": "",
        },
        "history": [],
        "selected": True,
    }
    order = list(state.get("order") or [])
    if key not in order:
        order.append(key)
    state["order"] = order
    wf.save_workflow_state(state, root)


def run_cli(script: str, *args: str, env: dict):
    return subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "runtime" / script), *args],
        cwd=ROOT, env=env, capture_output=True, text=True, check=False,
    )


def state_bytes(root: Path) -> tuple[bytes, bytes]:
    return (
        profile_paths.workflow_path(root).read_bytes(),
        profile_paths.answers_path(root).read_bytes(),
    )


def env_for(root: Path) -> dict:
    return {
        **os.environ,
        profile_paths.ENV_VAR: str(root),
        "PYTHONDONTWRITEBYTECODE": "1",
    }


class Phase14ApprovalWithoutAnswerTests(unittest.TestCase):
    def test_unapproved_global_suggestion_cannot_be_approved_without_answer(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            add_opportunity(root, "key-1")
            question = "Are you willing to relocate to Austin for work?"
            banks.add_question(question, "Yes", root=root)

            review = wf.review_question(root, "key-1", question)
            self.assertNotEqual(review["status"], "approved")
            self.assertFalse(review["auto_reusable"])
            self.assertTrue(review["requires_user_confirmation"])
            entry = wf.load_workflow_state(root)["opportunities"]["key-1"]
            record = wf._question_record(entry, question)
            self.assertIsNotNone(record)
            self.assertTrue(wf._record_is_pure_answer_bank_suggestion(record))
            self.assertFalse(wf._record_has_application_answer(record))
            self.assertTrue(review["suggestion"]["read_only"])
            before = state_bytes(root)

            service = wf.approve_question_answer(root, "key-1", question)
            self.assertFalse(service["ok"])
            self.assertEqual(service["code"], "answer_required")
            self.assertEqual(state_bytes(root), before)
            entry = wf.load_workflow_state(root)["opportunities"]["key-1"]
            record = wf._question_record(entry, question)
            self.assertNotIn("approval", record)
            self.assertFalse(record.get("confirmed_for_job"))
            self.assertFalse(wf.question_confirmation_valid(entry, record))

            status, api = ui.dispatch(
                "POST", "/api/opportunities/key-1/questions/approve",
                {"question": question, "approve": True}, root=root,
            )
            self.assertEqual(status, 400, api)
            self.assertFalse(api.get("ok"))
            self.assertEqual(api.get("code"), "answer_required")
            self.assertEqual(state_bytes(root), before)

            cli = run_cli(
                "workflow.py", "approve-answer", "key-1", question,
                env=env_for(root),
            )
            self.assertNotEqual(cli.returncode, 0, cli.stdout)
            self.assertEqual(json.loads(cli.stdout)["code"], "answer_required")
            self.assertEqual(state_bytes(root), before)

            unified_result = unified.approve_answer(
                source_type=unified.SOURCE_APPLICATION, question=question,
                application_key="key-1", root=root,
            )
            self.assertFalse(unified_result["ok"])
            self.assertEqual(unified_result["code"], "answer_required")
            self.assertEqual(state_bytes(root), before)
            self.assertEqual(banks.list_answers(root=root)[0]["status"], "needs_review")
            self.assertIsNotNone(wf._question_record(
                wf.load_workflow_state(root)["opportunities"]["key-1"], question
            ))

    def test_restricted_suggestion_cannot_be_approved_without_answer(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            add_opportunity(root, "key-1")
            question = "Do you require visa sponsorship?"
            banks.add_question(question, "No", root=root)

            review = wf.review_question(root, "key-1", question)
            self.assertEqual(review["status"], "restricted")
            self.assertFalse(review["auto_reusable"])
            entry = wf.load_workflow_state(root)["opportunities"]["key-1"]
            record = wf._question_record(entry, question)
            self.assertTrue(wf._record_is_pure_answer_bank_suggestion(record))
            self.assertFalse(wf._record_has_application_answer(record))
            before = state_bytes(root)

            service = wf.approve_question_answer(root, "key-1", question)
            self.assertFalse(service["ok"])
            self.assertEqual(service["code"], "answer_required")
            self.assertEqual(state_bytes(root), before)
            status, api = ui.dispatch(
                "POST", "/api/opportunities/key-1/questions/approve",
                {"question": question, "approve": True}, root=root,
            )
            self.assertEqual(status, 400, api)
            self.assertEqual(api["code"], "answer_required")
            self.assertEqual(state_bytes(root), before)
            cli = run_cli(
                "workflow.py", "approve-answer", "key-1", question,
                env=env_for(root),
            )
            self.assertNotEqual(cli.returncode, 0, cli.stdout)
            self.assertEqual(json.loads(cli.stdout)["code"], "answer_required")
            self.assertEqual(state_bytes(root), before)
            entry = wf.load_workflow_state(root)["opportunities"]["key-1"]
            record = wf._question_record(entry, question)
            self.assertNotIn("approval", record)
            self.assertFalse(record.get("confirmed_for_job"))
            self.assertFalse(wf.question_confirmation_valid(entry, record))
            self.assertEqual(banks.list_answers(root=root)[0]["status"], "restricted")

    def test_lexically_similar_suggestion_cannot_be_approved_without_answer(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            add_opportunity(root, "key-1")
            banks.add_question("Are you willing to relocate?", "Yes", root=root)
            self.assertTrue(banks.approve_answer(
                "Are you willing to relocate?", root=root
            )["ok"])
            asked = "Are you willing to relocate to Detroit for work?"

            review = wf.review_question(root, "key-1", asked)
            self.assertEqual(review["status"], "needs_confirmation")
            self.assertFalse(review["auto_reusable"])
            self.assertTrue(review["requires_user_confirmation"])
            self.assertTrue(review["suggestion"]["read_only"])
            entry = wf.load_workflow_state(root)["opportunities"]["key-1"]
            record = wf._question_record(entry, asked)
            self.assertTrue(wf._record_is_pure_answer_bank_suggestion(record))
            self.assertFalse(wf._record_has_application_answer(record))
            before = state_bytes(root)

            service = wf.approve_question_answer(root, "key-1", asked)
            self.assertFalse(service["ok"])
            self.assertEqual(service["code"], "answer_required")
            self.assertEqual(state_bytes(root), before)
            status, api = ui.dispatch(
                "POST", "/api/opportunities/key-1/questions/approve",
                {"question": asked, "approve": True}, root=root,
            )
            self.assertEqual(status, 400, api)
            self.assertEqual(api["code"], "answer_required")
            self.assertEqual(state_bytes(root), before)
            cli = run_cli(
                "workflow.py", "approve-answer", "key-1", asked,
                env=env_for(root),
            )
            self.assertNotEqual(cli.returncode, 0, cli.stdout)
            self.assertEqual(json.loads(cli.stdout)["code"], "answer_required")
            self.assertEqual(state_bytes(root), before)
            entry = wf.load_workflow_state(root)["opportunities"]["key-1"]
            record = wf._question_record(entry, asked)
            self.assertNotIn("approval", record)
            self.assertFalse(record.get("confirmed_for_job"))
            self.assertFalse(wf.question_confirmation_valid(entry, record))

    def test_approved_global_suggestion_still_cannot_become_application_answer(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            add_opportunity(root, "key-1")
            question = "Are you willing to relocate?"
            banks.add_question(question, "Yes", root=root)
            self.assertTrue(banks.approve_answer(question, root=root)["ok"])
            review = wf.review_question(root, "key-1", question)
            self.assertEqual(review["status"], "approved")
            self.assertTrue(review["auto_reusable"])
            self.assertFalse(review["application_answer_present"])
            entry = wf.load_workflow_state(root)["opportunities"]["key-1"]
            record = wf._question_record(entry, question)
            self.assertTrue(wf._record_is_pure_answer_bank_suggestion(record))
            self.assertFalse(wf._record_has_application_answer(record))
            before = state_bytes(root)
            saved_entry = copy.deepcopy(entry)
            result = wf.approve_question_answer(root, "key-1", question)
            self.assertFalse(result["ok"])
            self.assertEqual(result["code"], "answer_required")
            self.assertEqual(state_bytes(root), before)
            self.assertEqual(
                wf.load_workflow_state(root)["opportunities"]["key-1"], saved_entry
            )
            record = wf._question_record(
                wf.load_workflow_state(root)["opportunities"]["key-1"], question
            )
            self.assertNotIn("approval", record)
            self.assertFalse(record.get("confirmed_for_job"))
            self.assertFalse(wf.question_confirmation_valid(saved_entry, record))

    def test_legacy_global_answer_route_rejects_application_scope(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            add_opportunity(root, "key-1")
            question = "Are you willing to relocate?"
            banks.add_question(question, "Yes", root=root)
            review = wf.review_question(root, "key-1", question)
            self.assertNotEqual(review["status"], "approved")
            before = state_bytes(root)
            for path in ("/api/answers/approve", "/api/answers/revoke"):
                with self.subTest(path=path):
                    status, response = ui.dispatch(
                        "POST", path,
                        {"question": question,
                         "source_type": unified.SOURCE_APPLICATION},
                        root=root,
                    )
                    self.assertEqual(status, 400, response)
                    self.assertEqual(response.get("code"), "invalid_source")
                    self.assertEqual(state_bytes(root), before)
            self.assertEqual(banks.list_answers(root=root)[0]["status"], "needs_review")
            entry = wf.load_workflow_state(root)["opportunities"]["key-1"]
            record = wf._question_record(entry, question)
            self.assertIsNotNone(record)
            self.assertNotIn("approval", record)

    def test_saved_application_answer_can_be_approved_only_for_that_application(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            add_opportunity(root, "key-1", job_id="J1")
            add_opportunity(root, "key-2", job_id="J2")
            question = "Are you willing to travel for work?"
            banks.add_question(question, "Sometimes", root=root)
            bank_before = profile_paths.answers_path(root).read_bytes()
            global_before = copy.deepcopy(banks.list_answers(root=root))

            saved = wf.save_question_answer(root, "key-1", question, "Yes")
            self.assertTrue(saved["ok"])
            self.assertEqual(saved["status"], "needs_review")
            self.assertEqual(saved["scope"], "application")
            entry = wf.load_workflow_state(root)["opportunities"]["key-1"]
            record = wf._question_record(entry, question)
            self.assertTrue(wf._record_has_application_answer(record))
            self.assertFalse(wf._record_is_pure_answer_bank_suggestion(record))

            status, approved = ui.dispatch(
                "POST", "/api/opportunities/key-1/questions/approve",
                {"question": question, "approve": True}, root=root,
            )
            self.assertEqual(status, 200, approved)
            self.assertEqual(approved["status"], "approved")
            self.assertEqual(approved["scope"], "application")
            self.assertFalse(approved["record"]["auto_reusable"])
            self.assertTrue(approved["record"]["approval"]["approval_fingerprint"])
            self.assertEqual(profile_paths.answers_path(root).read_bytes(), bank_before)
            self.assertEqual(banks.list_answers(root=root), global_before)
            self.assertFalse(banks.list_answers(root=root)[0]["approved"])
            self.assertEqual(unified.retrieve_answers(question, root=root), [])
            self.assertEqual(banks.retrieve_approved_answers(question, root=root), [])

            entry1 = wf.load_workflow_state(root)["opportunities"]["key-1"]
            record1 = wf._question_record(entry1, question)
            self.assertTrue(wf.question_confirmation_valid(entry1, record1))
            app_items = unified.list_answers(
                root=root, include_application=True, application_key="key-1"
            )["answers"]
            app_record = next(item for item in app_items
                              if item["source_type"] == unified.SOURCE_APPLICATION)
            self.assertTrue(app_record["approval_valid"])
            self.assertTrue(app_record["scope_reuse_authorized"])
            self.assertFalse(app_record["reuse_authorized"])
            self.assertFalse(app_record["auto_reusable"])

            other_review = wf.review_question(root, "key-2", question)
            self.assertNotEqual(other_review["status"], "approved")
            self.assertFalse(other_review["auto_reusable"])
            entry2 = wf.load_workflow_state(root)["opportunities"]["key-2"]
            record2 = wf._question_record(entry2, question)
            self.assertFalse(wf._record_has_application_answer(record2))

    def test_confirmed_application_answer_can_be_approved_and_failed_path_preserves_state(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            add_opportunity(root, "key-1")
            question = "Do you require visa sponsorship?"
            bank_before = profile_paths.answers_path(root).read_bytes()
            confirmed = wf.confirm_question_for_job(
                root, "key-1", question, approve=True, answer="No"
            )
            self.assertTrue(confirmed["ok"])
            self.assertEqual(confirmed["status"], "confirmed_for_job")
            approved = wf.approve_question_answer(root, "key-1", question, approve=True)
            self.assertTrue(approved["ok"], approved)
            self.assertEqual(approved["status"], "approved")
            self.assertEqual(approved["scope"], "application")
            self.assertFalse(approved["record"]["auto_reusable"])
            self.assertTrue(approved["record"]["sensitive"])
            self.assertEqual(profile_paths.answers_path(root).read_bytes(), bank_before)
            self.assertEqual(banks.count(root=root), 0)

            # A read-only suggestion with no saved answer stays untouched on failure.
            asked = "Do you require visa sponsorship now?"
            review = wf.review_question(root, "key-1", asked)
            self.assertNotEqual(review["status"], "approved")
            entry = wf.load_workflow_state(root)["opportunities"]["key-1"]
            record_before = copy.deepcopy(wf._question_record(entry, asked))
            before = state_bytes(root)
            failed = wf.approve_question_answer(root, "key-1", asked, approve=True)
            self.assertFalse(failed["ok"])
            self.assertEqual(failed["code"], "answer_required")
            self.assertEqual(state_bytes(root), before)
            self.assertEqual(
                wf._question_record(
                    wf.load_workflow_state(root)["opportunities"]["key-1"], asked
                ),
                record_before,
            )


class Phase14ExactMatchingTests(unittest.TestCase):
    def test_meaningful_symbols_do_not_authorize_different_questions(self):
        pairs = (
            ("Do you have C++ experience?", "Do you have C experience?"),
            ("Do you have C# experience?", "Do you have C experience?"),
            ("Do you have C++ experience?", "Do you have C# experience?"),
            ("Do you have C experience?", "Do you have C++ experience?"),
            (
                "Do you have 2+ years of Python experience?",
                "Do you have 2 years of Python experience?",
            ),
            (
                "Do you have 5+ years of Python experience?",
                "Do you have 5 years of Python experience?",
            ),
            ("Do you have .NET experience?", "Do you have NET experience?"),
            ("Do you have Node.js experience?", "Do you have Nodejs experience?"),
            (
                "Do you have 3.5 years of experience?",
                "Do you have 35 years of experience?",
            ),
            (
                "Do you have 5-7 years of experience?",
                "Do you have 5 7 years of experience?",
            ),
            ("Can you travel 50% of the time?", "Can you travel 50 of the time?"),
        )
        for stored, asked in pairs:
            with self.subTest(stored=stored, asked=asked):
                self.assertNotEqual(
                    matching.normalize_exact_question_text(stored),
                    matching.normalize_exact_question_text(asked),
                )
                with tempfile.TemporaryDirectory() as temp_dir:
                    root = make_root(temp_dir)
                    add_opportunity(root, "key-1")
                    banks.add_question(stored, "Yes", root=root)
                    self.assertTrue(banks.approve_answer(stored, root=root)["ok"])

                    review = wf.review_question(root, "key-1", asked)
                    self.assertNotEqual(review["status"], "approved")
                    self.assertFalse(review["auto_reusable"])
                    self.assertTrue(review["requires_user_confirmation"])
                    self.assertEqual(unified.retrieve_answers(asked, root=root), [])
                    self.assertEqual(
                        unified.retrieve_authorized_answers(asked, root=root), []
                    )
                    self.assertEqual(
                        banks.retrieve_approved_answers(asked, root=root), []
                    )
                    self.assertEqual(
                        banks.find_similar(asked, root=root, approved_only=True), []
                    )
                    candidates = banks.find_similar(asked, root=root)
                    for candidate in candidates:
                        self.assertFalse(candidate["exact_match"])
                        self.assertFalse(candidate["reuse_authorized"])
                        self.assertFalse(candidate["auto_reusable"])
                    lookup = banks.answer_for_application(asked, root=root)
                    self.assertFalse(lookup["approved"])
                    self.assertIsNone(lookup["answer"])

    def test_case_and_whitespace_differences_remain_exact_across_entry_points(self):
        cases = (
            (
                "Do you have 2+ years of Python experience?",
                "  DO   you have 2+ years of python EXPERIENCE?  ",
            ),
            (
                "Do you have C++ experience?",
                "do you have   c++ experience?",
            ),
            (
                "Do you have C# experience?",
                "DO YOU HAVE C# EXPERIENCE?",
            ),
        )
        for stored, asked in cases:
            with self.subTest(stored=stored, asked=asked):
                self.assertEqual(
                    matching.normalize_exact_question_text(stored),
                    matching.normalize_exact_question_text(asked),
                )
                with tempfile.TemporaryDirectory() as temp_dir:
                    root = make_root(temp_dir)
                    add_opportunity(root, "key-1")
                    banks.add_question(stored, "Yes", root=root)
                    self.assertTrue(banks.approve_answer(stored, root=root)["ok"])

                    review = wf.review_question(root, "key-1", asked)
                    self.assertEqual(review["status"], "approved")
                    self.assertTrue(review["auto_reusable"])
                    self.assertEqual(review["proposed_answer"], "Yes")
                    unified_matches = unified.retrieve_answers(asked, root=root)
                    self.assertEqual(len(unified_matches), 1)
                    self.assertTrue(unified_matches[0]["reuse_authorized"])
                    self.assertEqual(unified_matches[0]["answer"], "Yes")
                    self.assertEqual(
                        unified.retrieve_authorized_answers(asked, root=root),
                        unified_matches,
                    )
                    legacy = banks.retrieve_approved_answers(asked, root=root)
                    self.assertEqual(len(legacy), 1)
                    self.assertTrue(legacy[0]["reuse_authorized"])
                    self.assertEqual(legacy[0]["answer"], "Yes")
                    lookup = banks.answer_for_application(asked, root=root)
                    self.assertTrue(lookup["approved"])
                    self.assertEqual(lookup["answer"], "Yes")


if __name__ == "__main__":
    unittest.main()
