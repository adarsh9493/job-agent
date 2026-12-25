"""Phase 1.6 regression tests for unified approval scope routing (finding A-1).

Explicit source claims must route to exactly one storage scope or fail closed with
``invalid_target``; application-scoped requests must never fall through to global or
profile approval. All tests use temporary synthetic profiles only.
"""
from __future__ import annotations

import copy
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

GLOBAL_Q = "Fixture routing question?"
APP_Q = "Are you willing to travel for work?"
EMAIL_QID = "personal.email"
EMAIL_QUESTION = "What is your email address?"


def make_root(temp_dir: str) -> Path:
    root = Path(temp_dir) / "profile"
    profile_service.initialize_profile(root)
    saved = profile_service.save_profile(copy.deepcopy(SYNTHETIC_PROFILE), root=root)
    assert saved["ok"], saved
    assert banks.initialize(root=root)["ok"]
    assert prefs.initialize_preferences(root)["ok"]
    state = wf._default_state()
    job = {
        "title": "ADAS Validation Engineer",
        "company": "Fixture Motors",
        "location": "Detroit, MI",
        "url": "https://example.test/job/J1",
        "job_id": "J1",
        "source": "fixture",
    }
    state["opportunities"]["key-1"] = {
        "key": "key-1",
        "job": job,
        "jd_text": "Fixture job description for ADAS validation work.",
        "jd_meta": {"fingerprint": "fixture-fp-J1"},
        "state": wf.STAGE_DISCOVERED,
        "match": {"job": job, "tier": "A", "match_score": 80,
                  "preference_mismatches": []},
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
    state["order"] = ["key-1"]
    wf.save_workflow_state(state, root)
    return root


def _read_or_none(path: Path):
    return path.read_bytes() if path.is_file() else None


def storage_snapshot(root: Path) -> dict:
    return {
        "answers": _read_or_none(profile_paths.answers_path(root)),
        "workflow": _read_or_none(profile_paths.workflow_path(root)),
        "profile_approvals": _read_or_none(
            profile_paths.profile_fact_approvals_path(root)
        ),
        "profile": _read_or_none(profile_paths.profile_json(root)),
    }


def setup_global(root: Path, *, approved: bool) -> None:
    banks.add_question(GLOBAL_Q, "Fixture answer", root=root)
    if approved:
        assert banks.approve_answer(GLOBAL_Q, root=root)["ok"]


def setup_application(root: Path, *, approved: bool) -> None:
    assert wf.save_question_answer(root, "key-1", APP_Q, "Yes")["ok"]
    if approved:
        assert wf.approve_question_answer(root, "key-1", APP_Q)["ok"]


def setup_profile(root: Path, *, approved: bool) -> None:
    if approved:
        assert unified.approve_profile_fact(EMAIL_QID, root=root)["ok"]


def setup_all_approved(root: Path) -> None:
    setup_global(root, approved=True)
    setup_application(root, approved=True)
    setup_profile(root, approved=True)


def global_status(root: Path) -> str:
    return banks.list_answers(root=root)[0]["status"]


def app_record(root: Path):
    entry = wf.load_workflow_state(root)["opportunities"]["key-1"]
    return entry, wf._question_record(entry, APP_Q)


def assert_all_approved_unchanged(case: unittest.TestCase, root: Path) -> None:
    case.assertEqual(global_status(root), "approved")
    case.assertEqual(len(banks.retrieve_approved_answers(GLOBAL_Q, root=root)), 1)
    entry, record = app_record(root)
    case.assertEqual(record["status"], "approved")
    case.assertIn("approval", record)
    case.assertTrue(wf.question_confirmation_valid(entry, record))
    case.assertEqual(len(unified.retrieve_answers(EMAIL_QUESTION, root=root)), 1)


def call_op(op: str, root: Path, **kwargs) -> dict:
    func = unified.approve_answer if op == "approve" else unified.revoke_answer
    return func(root=root, **kwargs)


class Phase16RoutingFailureTests(unittest.TestCase):
    def assert_routing_fails_closed(self, **kwargs) -> None:
        for op in ("approve", "revoke"):
            with self.subTest(op=op, kwargs=kwargs):
                with tempfile.TemporaryDirectory() as temp_dir:
                    root = make_root(temp_dir)
                    setup_all_approved(root)
                    before = storage_snapshot(root)
                    result = call_op(op, root, **kwargs)
                    self.assertFalse(result["ok"], result)
                    self.assertEqual(result["code"], "invalid_target")
                    self.assertEqual(storage_snapshot(root), before)
                    assert_all_approved_unchanged(self, root)

    def test_application_without_application_key_fails_closed(self):
        self.assert_routing_fails_closed(
            source_type=unified.SOURCE_APPLICATION, question=APP_Q
        )

    def test_application_without_question_identity_fails_closed(self):
        self.assert_routing_fails_closed(
            source_type=unified.SOURCE_APPLICATION, application_key="key-1"
        )

    def test_application_with_question_id_only_fails_closed(self):
        self.assert_routing_fails_closed(
            source_type=unified.SOURCE_APPLICATION, application_key="key-1",
            question_id=EMAIL_QID,
        )

    def test_application_with_question_id_but_no_key_fails_closed(self):
        self.assert_routing_fails_closed(
            source_type=unified.SOURCE_APPLICATION, question=APP_Q,
            question_id=EMAIL_QID,
        )

    def test_application_dict_target_without_key_fails_closed(self):
        self.assert_routing_fails_closed(
            target={"source_type": unified.SOURCE_APPLICATION, "question": APP_Q}
        )

    def test_application_conflicting_with_global_kwarg_fails_closed(self):
        self.assert_routing_fails_closed(
            target={"source_type": unified.SOURCE_GLOBAL, "question": APP_Q},
            source_type=unified.SOURCE_APPLICATION,
        )
        self.assert_routing_fails_closed(
            target={"source_type": unified.SOURCE_APPLICATION, "question": APP_Q,
                    "application_key": "key-1"},
            source_type=unified.SOURCE_GLOBAL,
        )

    def test_application_conflicting_with_global_prefix_fails_closed(self):
        self.assert_routing_fails_closed(
            target=f"global:{APP_Q}",
            source_type=unified.SOURCE_APPLICATION, application_key="key-1",
        )

    def test_profile_conflicting_with_application_key_fails_closed(self):
        self.assert_routing_fails_closed(
            source_type=unified.SOURCE_PROFILE, question_id=EMAIL_QID,
            application_key="key-1",
        )

    def test_global_with_application_key_fails_closed(self):
        self.assert_routing_fails_closed(
            source_type=unified.SOURCE_GLOBAL, question=GLOBAL_Q,
            application_key="key-1",
        )

    def test_profile_without_question_id_fails_closed(self):
        self.assert_routing_fails_closed(
            source_type=unified.SOURCE_PROFILE, question=EMAIL_QUESTION
        )

    def test_unknown_source_fails_closed(self):
        self.assert_routing_fails_closed(
            source_type="bogus_source", question=GLOBAL_Q
        )

    def test_no_source_question_and_question_id_is_ambiguous(self):
        self.assert_routing_fails_closed(
            question=GLOBAL_Q, question_id=EMAIL_QID
        )

    def test_application_with_invalid_key_fails_closed(self):
        self.assert_routing_fails_closed(
            source_type=unified.SOURCE_APPLICATION, question=APP_Q,
            application_key="bad key with spaces",
        )

    def test_dict_and_kwarg_question_conflict_fails_closed(self):
        self.assert_routing_fails_closed(
            target={"source_type": unified.SOURCE_APPLICATION, "question": APP_Q,
                    "application_key": "key-1"},
            question="A different fixture question?",
        )


class Phase16RoutingValidTests(unittest.TestCase):
    def test_application_valid_kwargs_approve_and_revoke(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            setup_global(root, approved=False)
            setup_application(root, approved=False)
            bank_before = profile_paths.answers_path(root).read_bytes()
            approved = unified.approve_answer(
                source_type=unified.SOURCE_APPLICATION, question=APP_Q,
                application_key="key-1", root=root,
            )
            self.assertTrue(approved["ok"], approved)
            self.assertEqual(approved["status"], "approved")
            self.assertEqual(approved["scope"], "application")
            self.assertFalse(approved["record"]["auto_reusable"])
            self.assertEqual(profile_paths.answers_path(root).read_bytes(), bank_before)
            self.assertEqual(global_status(root), "needs_review")
            entry, record = app_record(root)
            self.assertTrue(wf.question_confirmation_valid(entry, record))

            revoked = unified.revoke_answer(
                source_type=unified.SOURCE_APPLICATION, question=APP_Q,
                application_key="key-1", root=root,
            )
            self.assertTrue(revoked["ok"], revoked)
            self.assertEqual(revoked["status"], "needs_review")
            entry, record = app_record(root)
            self.assertNotIn("approval", record)
            self.assertFalse(wf.question_confirmation_valid(entry, record))
            self.assertEqual(profile_paths.answers_path(root).read_bytes(), bank_before)

    def test_application_dict_target_valid(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            setup_application(root, approved=False)
            result = unified.approve_answer(
                {"source_type": unified.SOURCE_APPLICATION, "question": APP_Q,
                 "application_key": "key-1", "question_id": "fixture.question"},
                root=root,
            )
            self.assertTrue(result["ok"], result)
            self.assertEqual(result["scope"], "application")
            revoked = unified.revoke_answer(
                {"source_type": unified.SOURCE_APPLICATION, "question": APP_Q,
                 "application_key": "key-1"},
                root=root,
            )
            self.assertTrue(revoked["ok"], revoked)
            self.assertEqual(revoked["status"], "needs_review")

    def test_application_implied_by_key_valid(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            setup_application(root, approved=False)
            result = unified.approve_answer(
                question=APP_Q, application_key="key-1", root=root
            )
            self.assertTrue(result["ok"], result)
            self.assertEqual(result["scope"], "application")

    def test_profile_valid_explicit_approve_and_revoke(self):
        for op in ("approve", "revoke"):
            with self.subTest(op=op):
                with tempfile.TemporaryDirectory() as temp_dir:
                    root = make_root(temp_dir)
                    setup_global(root, approved=False)
                    setup_profile(root, approved=(op == "revoke"))
                    bank_before = profile_paths.answers_path(root).read_bytes()
                    result = call_op(
                        op, root, source_type=unified.SOURCE_PROFILE,
                        question_id=EMAIL_QID,
                    )
                    self.assertTrue(result["ok"], result)
                    self.assertEqual(profile_paths.answers_path(root).read_bytes(),
                                     bank_before)
                    self.assertEqual(global_status(root), "needs_review")
                    retrieved = unified.retrieve_answers(EMAIL_QUESTION, root=root)
                    self.assertEqual(len(retrieved), 1 if op == "approve" else 0)
                    self.assertNotIn(
                        EMAIL_QUESTION,
                        {item["question"] for item in banks.list_answers(root=root)},
                    )

    def test_profile_bare_question_id_and_prefix_compat(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            result = unified.approve_answer(question_id=EMAIL_QID, root=root)
            self.assertTrue(result["ok"], result)
            self.assertEqual(len(unified.retrieve_answers(EMAIL_QUESTION, root=root)), 1)
            revoked = unified.revoke_answer(
                f"profile:{EMAIL_QID}", root=root
            )
            self.assertTrue(revoked["ok"], revoked)
            self.assertEqual(len(unified.retrieve_answers(EMAIL_QUESTION, root=root)), 0)

    def test_global_valid_explicit_approve_and_revoke(self):
        for op in ("approve", "revoke"):
            with self.subTest(op=op):
                with tempfile.TemporaryDirectory() as temp_dir:
                    root = make_root(temp_dir)
                    setup_global(root, approved=(op == "revoke"))
                    result = call_op(
                        op, root, source_type=unified.SOURCE_GLOBAL,
                        question=GLOBAL_Q,
                    )
                    self.assertTrue(result["ok"], result)
                    retrieved = banks.retrieve_approved_answers(GLOBAL_Q, root=root)
                    self.assertEqual(len(retrieved), 1 if op == "approve" else 0)
                    self.assertEqual(
                        global_status(root),
                        "approved" if op == "approve" else "needs_review",
                    )

    def test_global_compat_defaults_plain_string_and_prefix(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            setup_global(root, approved=False)
            result = unified.approve_answer(GLOBAL_Q, root=root)
            self.assertTrue(result["ok"], result)
            self.assertEqual(global_status(root), "approved")
            revoked = unified.revoke_answer(f"global:{GLOBAL_Q}", root=root)
            self.assertTrue(revoked["ok"], revoked)
            self.assertEqual(global_status(root), "needs_review")
            self.assertEqual(banks.retrieve_approved_answers(GLOBAL_Q, root=root), [])


class Phase16LegacyApiRoutingTests(unittest.TestCase):
    def test_legacy_api_conflicting_targeting_fails_closed(self):
        payloads = (
            {"question": GLOBAL_Q, "question_id": EMAIL_QID,
             "source_type": unified.SOURCE_GLOBAL},
            {"question": GLOBAL_Q, "question_id": EMAIL_QID},
            {"source_type": unified.SOURCE_GLOBAL, "question_id": EMAIL_QID},
        )
        for payload in payloads:
            for path in ("/api/answers/approve", "/api/answers/revoke"):
                with self.subTest(path=path, payload=payload):
                    with tempfile.TemporaryDirectory() as temp_dir:
                        root = make_root(temp_dir)
                        setup_all_approved(root)
                        before = storage_snapshot(root)
                        status, response = ui.dispatch(
                            "POST", path, payload, root=root
                        )
                        self.assertEqual(status, 400, response)
                        self.assertEqual(response.get("code"), "invalid_source")
                        self.assertEqual(storage_snapshot(root), before)
                        assert_all_approved_unchanged(self, root)

    def test_legacy_api_valid_global_and_profile_targeting_preserved(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            setup_global(root, approved=False)
            status, response = ui.dispatch(
                "POST", "/api/answers/approve",
                {"question": GLOBAL_Q, "source_type": unified.SOURCE_GLOBAL},
                root=root,
            )
            self.assertEqual(status, 200, response)
            self.assertEqual(global_status(root), "approved")
            status, response = ui.dispatch(
                "POST", "/api/answers/profile/approve",
                {"question_id": EMAIL_QID}, root=root,
            )
            self.assertEqual(status, 200, response)
            self.assertEqual(
                len(unified.retrieve_answers(EMAIL_QUESTION, root=root)), 1
            )
            status, response = ui.dispatch(
                "POST", "/api/answers/revoke", {"question": GLOBAL_Q}, root=root
            )
            self.assertEqual(status, 200, response)
            self.assertEqual(global_status(root), "needs_review")


if __name__ == "__main__":
    unittest.main()
