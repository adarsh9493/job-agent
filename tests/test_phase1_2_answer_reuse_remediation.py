"""Phase 1.2 remediation tests for answer reuse and approval bypasses.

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
    preferences_service as prefs,
    privacy,
    profile_service,
    question_catalog_service as catalog_service,
    questionnaire_service as q,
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


class Phase12ReuseRemediationTests(unittest.TestCase):
    def test_confirm_without_answer_cannot_consume_unapproved_global_answer(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            add_opportunity(root, "key-1")
            banks.add_question("Are you willing to relocate?", "Maybe", root=root)
            before = profile_paths.workflow_path(root).read_bytes()

            result = wf.confirm_question_for_job(
                root, "key-1", "Are you willing to relocate?", approve=True, answer=None
            )
            self.assertFalse(result["ok"])
            self.assertEqual(result["code"], "answer_required")
            self.assertTrue(result["requires_user_confirmation"])
            self.assertFalse(result["auto_reusable"])
            self.assertEqual(profile_paths.workflow_path(root).read_bytes(), before)
            self.assertEqual(banks.list_answers(root=root)[0]["status"], "needs_review")
            entry = wf.load_workflow_state(root)["opportunities"]["key-1"]
            self.assertEqual(entry["questions"], [])

    def test_confirm_without_answer_cannot_consume_restricted_or_arbitrary_candidate(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            add_opportunity(root, "key-1")
            banks.add_question("Do you require visa sponsorship?", "No", root=root)
            banks.add_question("Are you willing to relocate to Austin for work?", "Yes", root=root)
            banks.approve_answer("Are you willing to relocate to Austin for work?", root=root)

            # Restricted, unapproved entry must not become a confirmed application answer,
            # even after review has stored it as a read-only suggestion.
            restricted_review = wf.review_question(
                root, "key-1", "Do you require visa sponsorship?"
            )
            self.assertEqual(restricted_review["status"], "restricted")
            self.assertFalse(restricted_review["auto_reusable"])
            restricted = wf.confirm_question_for_job(
                root, "key-1", "Do you require visa sponsorship?", approve=True, answer=None
            )
            self.assertFalse(restricted["ok"])
            self.assertEqual(restricted["code"], "answer_required")
            restricted_record = wf._question_record(
                wf.load_workflow_state(root)["opportunities"]["key-1"],
                "Do you require visa sponsorship?",
            )
            self.assertIsNotNone(restricted_record)
            self.assertFalse(restricted_record.get("confirmed_for_job"))
            self.assertNotIn("approval", restricted_record)

            # Even an approved lexical neighbor must not become an application answer
            # without an explicit user-supplied answer.
            review = wf.review_question(
                root, "key-1", "Are you willing to relocate to Detroit for work?"
            )
            self.assertEqual(review["status"], "needs_confirmation")
            self.assertFalse(review["auto_reusable"])
            self.assertTrue(review["requires_user_confirmation"])
            arbitrary = wf.confirm_question_for_job(
                root, "key-1", "Are you willing to relocate to Detroit for work?",
                approve=True, answer=None,
            )
            self.assertFalse(arbitrary["ok"])
            self.assertEqual(arbitrary["code"], "answer_required")
            entry = wf.load_workflow_state(root)["opportunities"]["key-1"]
            record = wf._question_record(
                entry, "Are you willing to relocate to Detroit for work?"
            )
            self.assertIsNotNone(record)
            self.assertFalse(record.get("confirmed_for_job"))
            self.assertNotIn("approval", record)
            self.assertFalse(wf.question_confirmation_valid(entry, record))
            self.assertEqual(profile_paths.answers_path(root).exists(), True)
            self.assertFalse(banks.answer_for_application(
                "Are you willing to relocate to Detroit for work?", root=root
            )["approved"])

    def test_exact_approved_global_answer_is_retrieved_by_production_workflow_api_and_cli(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            add_opportunity(root, "key-1")
            add_opportunity(root, "key-cli", job_id="J2")
            question = "Do you have a valid driver's license?"
            banks.add_question(question, "Yes", root=root)
            self.assertTrue(banks.approve_answer(question, root=root)["ok"])

            review = wf.review_question(root, "key-1", question)
            self.assertEqual(review["status"], "approved")
            self.assertTrue(review["auto_reusable"])
            self.assertFalse(review["requires_user_confirmation"])
            self.assertEqual(review["proposed_answer"], "Yes")
            self.assertTrue(review["source"]["exact_match"])
            self.assertEqual(review["source"]["match_classification"], "exact")
            self.assertEqual(review["source"]["source_type"],
                             unified.SOURCE_GLOBAL)

            status, api_review = ui.dispatch(
                "POST", "/api/opportunities/key-1/questions/review",
                {"question": question}, root=root,
            )
            self.assertEqual(status, 200, api_review)
            self.assertEqual(api_review["status"], "approved")
            self.assertTrue(api_review["auto_reusable"])

            # Confirmation without an answer still fails closed, API included.
            status, rejected = ui.dispatch(
                "POST", "/api/opportunities/key-1/questions/confirm",
                {"question": question, "approve": True}, root=root,
            )
            self.assertEqual(status, 400, rejected)
            self.assertEqual(rejected["code"], "answer_required")
            status, confirmed = ui.dispatch(
                "POST", "/api/opportunities/key-1/questions/confirm",
                {"question": question, "approve": True, "answer": "Yes"}, root=root,
            )
            self.assertEqual(status, 200, confirmed)
            self.assertEqual(confirmed["status"], "confirmed_for_job")
            self.assertTrue(confirmed["record"]["approval"]["approval_fingerprint"])

            env = {
                **os.environ,
                profile_paths.ENV_VAR: str(root),
                "PYTHONDONTWRITEBYTECODE": "1",
            }
            cli_review = run_cli(
                "workflow.py", "review-question", "key-cli", question, env=env
            )
            self.assertEqual(cli_review.returncode, 0, cli_review.stderr)
            self.assertEqual(json.loads(cli_review.stdout)["status"], "approved")
            cli_confirm = run_cli(
                "workflow.py", "confirm-question", "key-cli", question, "--approve", env=env
            )
            self.assertNotEqual(cli_confirm.returncode, 0)
            self.assertEqual(json.loads(cli_confirm.stdout)["code"], "answer_required")
            cli_find = run_cli(
                "answers.py", "find", "Do you have a forklift license?",
                "--approved-only", env=env,
            )
            self.assertEqual(cli_find.returncode, 0, cli_find.stderr)
            self.assertEqual(json.loads(cli_find.stdout)["matches"], [])

    def test_approved_profile_fact_is_retrieved_but_unapproved_profile_fact_is_not_reused(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            add_opportunity(root, "key-1")

            unapproved = wf.review_question(root, "key-1", "What is your phone number?")
            self.assertNotEqual(unapproved["status"], "approved")
            self.assertFalse(unapproved["auto_reusable"])
            self.assertTrue(unapproved["requires_user_confirmation"])
            self.assertEqual(unified.retrieve_answers(
                "What is your phone number?", root=root
            ), [])

            self.assertTrue(unified.approve_profile_fact("personal.email", root=root)["ok"])
            approved = wf.review_question(root, "key-1", "What is your email address?")
            self.assertEqual(approved["status"], "approved")
            self.assertTrue(approved["auto_reusable"])
            self.assertEqual(approved["proposed_answer"], "fixture@example.test")
            self.assertEqual(approved["source"]["source_type"],
                             unified.SOURCE_PROFILE)
            self.assertEqual(approved["source"]["match_classification"], "exact")
            self.assertEqual(banks.count(root=root), 0)

            # Profile value must still not be copied into the global bank by workflow review.
            self.assertEqual(banks.list_answers(root=root), [])

    def test_materially_different_questions_are_not_automatically_reused(self):
        cases = (
            (
                "Are you willing to relocate to Austin for work?",
                "Are you willing to relocate to Detroit for work?",
            ),
            (
                "Do you have a valid driver's license?",
                "Do you have a forklift license?",
            ),
            (
                "Do you have a valid driver's license?",
                "Do you not have a valid driver's license?",
            ),
            (
                "Do you have a valid driver's license?",
                "Do you have a valid driver's license in Michigan?",
            ),
            (
                "Are you licensed to practice engineering in Michigan?",
                "Are you licensed to practice engineering in Ohio?",
            ),
            (
                "Do you now require employer visa sponsorship to work in the country "
                "where this job is located?",
                "Will you require employer visa sponsorship in the future?",
            ),
        )
        for stored_question, asked_question in cases:
            with self.subTest(stored=stored_question, asked=asked_question):
                with tempfile.TemporaryDirectory() as temp_dir:
                    root = make_root(temp_dir)
                    add_opportunity(root, "key-1")
                    banks.add_question(stored_question, "Yes", root=root)
                    self.assertTrue(banks.approve_answer(stored_question, root=root)["ok"])

                    review = wf.review_question(root, "key-1", asked_question)
                    self.assertNotEqual(review["status"], "approved")
                    self.assertFalse(review["auto_reusable"])
                    self.assertTrue(review["requires_user_confirmation"])
                    self.assertEqual(unified.retrieve_answers(
                        asked_question, root=root
                    ), [])
                    self.assertEqual(banks.retrieve_approved_answers(
                        asked_question, root=root
                    ), [])
                    self.assertFalse(banks.answer_for_application(
                        asked_question, root=root
                    )["approved"])

    def test_legacy_application_confirmation_without_approval_fails_closed(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            add_opportunity(root, "key-1")
            question = "Are you willing to relocate?"
            state = wf.load_workflow_state(root)
            entry = state["opportunities"]["key-1"]
            legacy = {
                "question": question,
                "proposed_answer": "No",
                "source": {"type": "user", "status": "confirmed_for_job", "question": question},
                "status": "confirmed_for_job",
                "requires_user_confirmation": False,
                "auto_reusable": False,
                "sensitive": False,
                "confirmed_for_job": True,
                "confirmed_at": "2026-12-19T00:00:00",
                "jd_fingerprint": wf._entry_jd_fingerprint(entry),
            }
            entry["questions"] = [copy.deepcopy(legacy)]
            state["opportunities"]["key-1"] = entry
            wf.save_workflow_state(state, root)

            loaded = wf.load_workflow_state(root)["opportunities"]["key-1"]
            self.assertFalse(wf.question_confirmation_valid(loaded, loaded["questions"][0]))
            records = unified.list_answers(
                root=root, include_application=True, application_key="key-1"
            )["answers"]
            app_record = next(r for r in records
                              if r["source_type"] == unified.SOURCE_APPLICATION)
            self.assertFalse(app_record["approval_valid"])
            self.assertTrue(app_record["legacy"])
            self.assertNotEqual(app_record["status"], "approved")

            reviewed = wf.review_question(root, "key-1", question)
            self.assertTrue(reviewed["application_answer_present"])
            self.assertEqual(reviewed["proposed_answer"], "No")
            self.assertNotEqual(reviewed["status"], "approved")
            self.assertTrue(reviewed["requires_user_confirmation"])
            self.assertFalse(reviewed["auto_reusable"])
            self.assertFalse(reviewed["record"]["confirmed_for_job"])
            self.assertFalse(wf.mark_questions_reviewed(
                root, "key-1", confirm=True
            )["ok"])

            reconfirmed = wf.confirm_question_for_job(
                root, "key-1", question, approve=True, answer="No"
            )
            self.assertTrue(reconfirmed["ok"], reconfirmed)
            self.assertEqual(reconfirmed["status"], "confirmed_for_job")
            self.assertTrue(reconfirmed["approval_fingerprint"])
            loaded = wf.load_workflow_state(root)["opportunities"]["key-1"]
            record = wf._question_record(loaded, question)
            self.assertTrue(wf.question_confirmation_valid(loaded, record))
            self.assertEqual(record["proposed_answer"], "No")

    def test_application_answers_cannot_cross_application_or_global_scope(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            add_opportunity(root, "key-1", job_id="J1")
            state = wf.load_workflow_state(root)
            second = copy.deepcopy(state["opportunities"]["key-1"])
            second["key"] = "key-2"
            second["job"]["job_id"] = "J2"
            second["job"]["url"] = "https://example.test/job/J2"
            second["jd_meta"]["fingerprint"] = "fixture-fp-J2"
            state["opportunities"]["key-2"] = second
            state["order"] = ["key-1", "key-2"]
            wf.save_workflow_state(state, root)
            bank_before = profile_paths.answers_path(root).read_bytes()

            question = "Do you require visa sponsorship?"
            self.assertTrue(wf.save_question_answer(
                root, "key-1", question, "No"
            )["ok"])
            self.assertTrue(unified.approve_answer(
                source_type=unified.SOURCE_APPLICATION, question=question,
                application_key="key-1", root=root,
            )["ok"])

            # Another application cannot see/reuse key-1's application answer.
            self.assertEqual(wf.review_question(root, "key-2", question)["status"],
                             "restricted")
            self.assertFalse(wf.confirm_question_for_job(
                root, "key-2", question, approve=True, answer=None
            )["ok"])
            key2_records = wf.load_workflow_state(root)["opportunities"]["key-2"]["questions"]
            self.assertTrue(all(
                not wf._record_has_application_answer(record)
                and not record.get("confirmed_for_job")
                and "approval" not in record
                for record in key2_records
            ))
            self.assertEqual(profile_paths.answers_path(root).read_bytes(), bank_before)
            self.assertEqual(unified.retrieve_authorized_answers(
                question, root=root, include_application=True, application_key="key-1"
            ), [])
            self.assertEqual(unified.retrieve_answers(
                question, root=root
            ), [])

            # Reconciling a legacy application record without approval still fails closed.
            entry = wf.load_workflow_state(root)["opportunities"]["key-1"]
            record = wf._question_record(entry, question)
            record.pop("approval", None)
            state = wf.load_workflow_state(root)
            state["opportunities"]["key-1"] = entry
            wf.save_workflow_state(state, root)
            self.assertFalse(wf.question_confirmation_valid(entry, record))

    def test_legacy_retrieval_apis_distinguish_candidates_from_authorized_answers(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            banks.add_question("Do you have a valid driver's license?", "Yes", root=root)
            self.assertTrue(banks.approve_answer(
                "Do you have a valid driver's license?", root=root
            )["ok"])
            unrelated = "Do you have a forklift license?"
            candidates = banks.find_similar(unrelated, root=root)
            self.assertEqual(len(candidates), 1)
            self.assertFalse(candidates[0]["exact_match"])
            self.assertFalse(candidates[0]["reuse_authorized"])
            self.assertFalse(candidates[0]["auto_reusable"])
            self.assertTrue(candidates[0]["authorization_reason"])
            self.assertTrue(candidates[0]["reuse_denied_reason"])
            self.assertEqual(banks.find_similar(
                unrelated, root=root, approved_only=True
            ), [])
            self.assertEqual(banks.retrieve_approved_answers(unrelated, root=root), [])
            lookup = banks.answer_for_application(unrelated, root=root)
            self.assertFalse(lookup["approved"])
            self.assertIsNone(lookup["answer"])
            self.assertTrue(all(not item["reuse_authorized"]
                                for item in lookup["pending_candidates"]))

            exact = "Do you have a valid driver's license?"
            exact_matches = banks.retrieve_approved_answers(exact, root=root)
            self.assertEqual(len(exact_matches), 1)
            self.assertTrue(exact_matches[0]["reuse_authorized"])
            self.assertTrue(exact_matches[0]["auto_reusable"])
            self.assertTrue(exact_matches[0]["exact_match"])
            self.assertTrue(banks.answer_for_application(exact, root=root)["approved"])

    def test_api_cli_service_paths_all_reject_no_answer_confirmation(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            add_opportunity(root, "key-1")
            question = "Are you willing to travel for work?"
            banks.add_question("Are you willing to relocate?", "Yes", root=root)
            banks.approve_answer("Are you willing to relocate?", root=root)

            service = wf.confirm_question_for_job(
                root, "key-1", question, approve=True, answer=None
            )
            self.assertEqual(service["code"], "answer_required")
            status, api = ui.dispatch(
                "POST", "/api/opportunities/key-1/questions/confirm",
                {"question": question, "approve": True}, root=root,
            )
            self.assertEqual(status, 400)
            self.assertEqual(api["code"], "answer_required")
            env = {
                **os.environ,
                profile_paths.ENV_VAR: str(root),
                "PYTHONDONTWRITEBYTECODE": "1",
            }
            cli = run_cli(
                "workflow.py", "confirm-question", "key-1", question, "--approve", env=env
            )
            self.assertNotEqual(cli.returncode, 0)
            self.assertEqual(json.loads(cli.stdout)["code"], "answer_required")
            self.assertEqual(
                wf.load_workflow_state(root)["opportunities"]["key-1"]["questions"], []
            )


class Phase12PrivacyCacheTests(unittest.TestCase):
    def test_root_pattern_cache_uses_resolved_absolute_paths_across_cwd(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            base = Path(temp_dir)
            cwd1 = base / "cwd1"
            cwd2 = base / "cwd2"
            (cwd1 / "relroot").mkdir(parents=True)
            (cwd2 / "relroot").mkdir(parents=True)
            privacy._compile_root_pattern_resolved.cache_clear()
            privacy._resolve_root_cache_key.cache_clear()
            old_cwd = os.getcwd()
            try:
                os.chdir(cwd1)
                pattern1 = privacy._compile_root_pattern("relroot").pattern
                key1 = privacy._root_cache_key("relroot")
                os.chdir(cwd2)
                pattern2 = privacy._compile_root_pattern("relroot").pattern
                key2 = privacy._root_cache_key("relroot")
                same_string = privacy._compile_root_pattern(str(Path("relroot"))).pattern
                absolute = privacy._compile_root_pattern(str((cwd2 / "relroot").resolve())).pattern
                redacted = privacy.redact_text(
                    "failed at relroot/runtime/workflow.json permission denied",
                    root="relroot",
                )
            finally:
                os.chdir(old_cwd)
            self.assertEqual(key1, str((cwd1 / "relroot").resolve()))
            self.assertEqual(key2, str((cwd2 / "relroot").resolve()))
            self.assertNotEqual(pattern1, pattern2)
            import re
            self.assertIn(re.escape(key1), pattern1)
            self.assertIn(re.escape(key2), pattern2)
            self.assertEqual(same_string, pattern2)
            self.assertIn(re.escape(key2), absolute)
            self.assertEqual(redacted, "failed at [local path] permission denied")


if __name__ == "__main__":
    unittest.main()
