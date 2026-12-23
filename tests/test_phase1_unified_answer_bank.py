"""Phase 1 tests for the unified Answer Bank and explicit approval lifecycle.

All tests use synthetic profiles in temporary directories. They never read or write the
user's real ``my_profile/`` data.
"""
from __future__ import annotations

import copy
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for sub in ("scripts", "scripts/runtime", "scripts/services"):
    path = str(ROOT / sub)
    if path not in sys.path:
        sys.path.insert(0, path)

import profile_paths  # noqa: E402
from services import (  # noqa: E402
    answer_approval_service as approval,
    answer_bank_service as banks,
    preferences_service as prefs,
    profile_service,
    question_catalog_service as catalog_service,
    questionnaire_service as q,
    storage,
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


def find_unified(root: Path, *, answer_id: str | None = None,
                 question: str | None = None, include_application: bool = False,
                 application_key: str | None = None) -> dict | None:
    result = unified.list_answers(
        root=root, include_global=True, include_profile=True,
        include_application=include_application, application_key=application_key,
        include_missing_profile=True,
    )
    for item in result["answers"]:
        if answer_id is not None and item["answer_id"] == answer_id:
            return item
        if question is not None and item["question"] == question:
            return item
    return None


def read_bank(root: Path) -> dict:
    return json.loads(profile_paths.answers_path(root).read_text(encoding="utf-8"))


def write_bank(root: Path, payload: dict) -> None:
    profile_paths.answers_path(root).write_text(json.dumps(payload), encoding="utf-8")


def add_fixture_opportunity(root: Path, key: str, *, job_id: str = "J1") -> None:
    state = wf._default_state()
    job = {
        "title": "ADAS Validation Engineer",
        "company": "Fixture Motors",
        "location": "Detroit, MI",
        "url": f"https://example.test/job/{job_id}",
        "job_id": job_id,
        "source": "fixture-scanner",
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
    state["order"] = [key]
    wf.save_workflow_state(state, root)


class ApprovalFingerprintTests(unittest.TestCase):
    def _bind(self, **overrides):
        metadata = {
            "question_id": "fixture.question",
            "original_question": "Do you enjoy fixture validation?",
            "category": "other",
            "answer_type": "boolean",
            "sensitivity": "none",
            "reuse_policy": "reusable_after_approval",
            "explicit_confirmation_required": False,
            "source": "manual",
            "scope": "global",
            "catalog_version": "1.0.0",
        }
        metadata.update(overrides.pop("metadata", {}))
        catalog_question = {
            "id": "fixture.question",
            "question": "Do you enjoy fixture validation?",
            "category_id": "other",
            "answer_type": "boolean",
            "sensitivity": "none",
            "reuse_policy": "reusable_after_approval",
            "explicit_confirmation_required": False,
        }
        values = {
            "answer": "Yes",
            "answer_type": "boolean",
            "question_text": "Do you enjoy fixture validation?",
            "metadata": metadata,
            "catalog_question": catalog_question,
            "catalog_version": "1.0.0",
            "conditional_dependency": None,
            "source_identity": {
                "source_type": "global_answer_bank",
                "source_id": "Do you enjoy fixture validation?",
                "source": "manual",
                "question_id": "fixture.question",
            },
            "scope": "global",
            "application_key": None,
            "policy_restriction_reason": "",
        }
        values.update(overrides)
        return values

    def _build(self, **overrides):
        values = self._bind(**overrides)
        return approval.build_approval(
            **values,
            approved_at="2026-12-23",
            approved_at_iso="2026-12-23T12:00:00+00:00",
            question_id=values["metadata"]["question_id"],
            sensitivity=values["metadata"]["sensitivity"],
            reuse_policy=values["metadata"]["reuse_policy"],
        )

    def test_fingerprint_components_are_deterministic_and_content_bound(self):
        base = self._build()
        again = self._build()
        self.assertEqual(base["approval_fingerprint"], again["approval_fingerprint"])
        self.assertEqual(base["approval_version"], 1)
        self.assertEqual(len(base["approval_fingerprint"]), 64)
        self.assertEqual(len(base["answer_fingerprint"]), 64)
        self.assertEqual(len(base["question_fingerprint"]), 64)
        self.assertEqual(len(base["policy_fingerprint"]), 64)
        self.assertEqual(len(base["source_fingerprint"]), 64)
        self.assertEqual(len(base["scope_fingerprint"]), 64)

        self.assertNotEqual(base["answer_fingerprint"],
                            self._build(answer="No")["answer_fingerprint"])
        self.assertNotEqual(base["answer_fingerprint"],
                            self._build(structured_value=True)["answer_fingerprint"])
        self.assertNotEqual(base["question_fingerprint"],
                            self._build(question_text="Do you like fixture validation?")[
                                "question_fingerprint"])
        self.assertNotEqual(base["source_fingerprint"],
                            self._build(source_identity={
                                "source_type": "global_answer_bank",
                                "source_id": "other",
                                "source": "manual",
                                "question_id": "fixture.question",
                            })["source_fingerprint"])
        self.assertNotEqual(base["scope_fingerprint"],
                            self._build(scope="application", application_key="app-1")[
                                "scope_fingerprint"])
        self.assertNotEqual(base["policy_fingerprint"],
                            self._build(metadata={"sensitivity": "legal"},
                                        policy_restriction_reason="restricted: legal")[
                                "policy_fingerprint"])

    def test_validation_detects_every_binding_change_and_fails_closed(self):
        record = self._build()
        base = self._bind()
        valid = approval.validate_approval(record, **base)
        self.assertTrue(valid["valid"], valid)
        self.assertEqual(valid["code"], "approved")
        self.assertEqual(valid["approval_fingerprint"], record["approval_fingerprint"])

        self.assertEqual(approval.validate_approval(None, **base)["code"],
                         "approval_missing")
        self.assertEqual(approval.validate_approval(
            {key: value for key, value in record.items() if key != "approval_fingerprint"},
            **base
        )["code"], "approval_invalid")
        wrong_version = copy.deepcopy(record)
        wrong_version["approval_version"] = 2
        self.assertEqual(approval.validate_approval(wrong_version, **base)["code"],
                         "approval_version_unsupported")
        corrupted = copy.deepcopy(record)
        corrupted["approval_fingerprint"] = "0" * 64
        self.assertEqual(approval.validate_approval(corrupted, **base)["code"],
                         "approval_integrity_failed")
        revoked = copy.deepcopy(record)
        revoked["revoked_at"] = "2026-12-24"
        self.assertEqual(approval.validate_approval(revoked, **base)["code"],
                         "approval_revoked")
        self.assertEqual(approval.validate_approval(
            record, **self._bind(answer="No")
        )["code"], "content_changed")
        self.assertEqual(approval.validate_approval(
            record, **self._bind(source_identity={
                "source_type": "global_answer_bank",
                "source_id": "Do you enjoy fixture validation?",
                "source": "onboarding",
                "question_id": "fixture.question",
            })
        )["code"], "source_changed")
        self.assertEqual(approval.validate_approval(
            record, **self._bind(scope="application", application_key="app-1")
        )["code"], "scope_changed")
        self.assertEqual(approval.validate_approval(
            record, **self._bind(question_text="Do you like fixture validation?")
        )["code"], "question_changed")
        self.assertEqual(approval.validate_approval(
            record, **self._bind(policy_restriction_reason="restricted: changed policy")
        )["code"], "policy_changed")


class GlobalAnswerBankPhase1Tests(unittest.TestCase):
    QUESTION = "Do you enjoy fixture validation?"
    SENSITIVE = "Do you require visa sponsorship?"

    def test_add_approve_edit_revoke_tamper_and_sensitive_lifecycle(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            added = banks.add_question(self.QUESTION, "Yes", root=root)
            self.assertTrue(added["ok"], added)
            entry = banks.list_answers(root=root)[0]
            self.assertEqual(entry["status"], "needs_review")
            self.assertFalse(entry["approved"])
            self.assertFalse(entry["approval_valid"])
            self.assertEqual(entry["approval_status"], "not_approved")
            self.assertEqual(banks.retrieve_approved_answers(self.QUESTION, root=root), [])
            self.assertFalse(banks.answer_for_application(self.QUESTION, root=root)["approved"])
            self.assertEqual(unified.retrieve_answers(self.QUESTION, root=root), [])
            self.assertFalse(unified.answer_for_application(
                self.QUESTION, root=root
            )["approved"])

            approved = banks.approve_answer(self.QUESTION, root=root)
            self.assertTrue(approved["ok"], approved)
            self.assertEqual(approved["status"], "approved")
            self.assertEqual(approved["approval_version"], 1)
            self.assertEqual(len(approved["approval_fingerprint"]), 64)
            entry = banks.list_answers(root=root)[0]
            self.assertEqual(entry["status"], "approved")
            self.assertTrue(entry["approved"])
            self.assertTrue(entry["approval_valid"])
            self.assertEqual(entry["approval_status"], "approved")
            self.assertEqual(entry["approval_fingerprint"],
                             approved["approval_fingerprint"])
            self.assertEqual(entry["approval_id"], approved["approval_id"])
            record = find_unified(root, question=self.QUESTION)
            self.assertIsNotNone(record)
            self.assertEqual(record["source_type"], unified.SOURCE_GLOBAL)
            self.assertEqual(record["source_id"], self.QUESTION)
            self.assertEqual(record["scope"], "global")
            self.assertEqual(record["status"], "approved")
            self.assertEqual(record["approval_status"], "approved")
            self.assertTrue(record["approval_valid"])
            self.assertTrue(record["reuse_authorized"])
            self.assertEqual(record["approval_fingerprint"],
                             approved["approval_fingerprint"])
            self.assertEqual(record["approval"]["approval_version"], 1)
            self.assertEqual(record["source_provenance"]["storage"],
                             "career/answers/answers-bank.json")
            retrieved = unified.retrieve_authorized_answers(self.QUESTION, root=root)
            self.assertEqual(len(retrieved), 1)
            self.assertEqual(retrieved[0]["answer"], "Yes")
            self.assertTrue(retrieved[0]["reuse_authorized"])
            lookup = unified.answer_for_application(self.QUESTION, root=root)
            self.assertTrue(lookup["approved"])
            self.assertEqual(lookup["answer"], "Yes")
            self.assertFalse(lookup["requires_confirmation"])

            # Direct out-of-band tampering of the stored answer must fail closed.
            raw = read_bank(root)
            raw["answers"][self.QUESTION] = "No"
            write_bank(root, raw)
            tampered = banks.list_answers(root=root)[0]
            self.assertNotEqual(tampered["status"], "approved")
            self.assertFalse(tampered["approved"])
            self.assertEqual(tampered["approval_status"], "invalidated")
            self.assertEqual(tampered["approval_code"], "content_changed")
            self.assertEqual(banks.retrieve_approved_answers(self.QUESTION, root=root), [])
            self.assertFalse(banks.answer_for_application(self.QUESTION, root=root)["approved"])
            self.assertEqual(unified.retrieve_answers(self.QUESTION, root=root), [])
            self.assertFalse(find_unified(root, question=self.QUESTION)["approval_valid"])

    def test_edit_and_revoke_invalidate_immediately(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            banks.add_question(self.QUESTION, "Yes", root=root)
            self.assertTrue(banks.approve_answer(self.QUESTION, root=root)["ok"])
            edited = banks.update_answer(self.QUESTION, "Maybe", root=root)
            self.assertTrue(edited["ok"], edited)
            self.assertNotEqual(edited["status"], "approved")
            entry = banks.list_answers(root=root)[0]
            self.assertFalse(entry["approved"])
            self.assertEqual(banks.retrieve_approved_answers(self.QUESTION, root=root), [])
            self.assertEqual(unified.retrieve_answers(self.QUESTION, root=root), [])
            self.assertIsNone(entry["approval"])
            self.assertTrue(banks.approve_answer(self.QUESTION, root=root)["ok"])
            revoked = banks.revoke_approval(self.QUESTION, root=root)
            self.assertTrue(revoked["ok"], revoked)
            entry = banks.list_answers(root=root)[0]
            self.assertFalse(entry["approved"])
            self.assertFalse(entry["approval_valid"])
            self.assertEqual(banks.retrieve_approved_answers(self.QUESTION, root=root), [])
            self.assertEqual(unified.retrieve_answers(self.QUESTION, root=root), [])
            self.assertTrue(find_unified(root, question=self.QUESTION)["reuse_denied_reason"])

    def test_sensitive_answer_explicit_approval_and_edit_invalidation(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            added = banks.add_question(self.SENSITIVE, "No", root=root)
            self.assertEqual(added["status"], "restricted")
            entry = banks.list_answers(root=root)[0]
            self.assertEqual(entry["status"], "restricted")
            self.assertFalse(entry["approved"])
            self.assertTrue(entry["explicit_confirmation_required"])
            self.assertEqual(banks.retrieve_approved_answers(self.SENSITIVE, root=root), [])
            approved = banks.approve_answer(self.SENSITIVE, root=root)
            self.assertTrue(approved["ok"], approved)
            self.assertTrue(approved["approval_fingerprint"])
            entry = banks.list_answers(root=root)[0]
            self.assertEqual(entry["status"], "approved")
            self.assertEqual(entry.get("reuse_policy"), "per_application_confirmation")
            self.assertTrue(entry.get("explicit_confirmation_required"))
            retrieved = unified.retrieve_answers(self.SENSITIVE, root=root)
            self.assertEqual(len(retrieved), 1)
            self.assertEqual(retrieved[0]["answer"], "No")
            self.assertEqual(retrieved[0]["reuse_policy"],
                             "per_application_confirmation")
            self.assertTrue(retrieved[0]["explicit_confirmation_required"])
            self.assertTrue(retrieved[0]["reuse_authorized"])

            edited = banks.update_answer(self.SENSITIVE, "Yes", root=root)
            self.assertTrue(edited["ok"], edited)
            entry = banks.list_answers(root=root)[0]
            self.assertEqual(entry["status"], "restricted")
            self.assertFalse(entry["approved"])
            self.assertEqual(banks.retrieve_approved_answers(self.SENSITIVE, root=root), [])
            self.assertEqual(unified.retrieve_answers(self.SENSITIVE, root=root), [])
            self.assertTrue(banks.approve_answer(self.SENSITIVE, root=root)["ok"])
            self.assertEqual(len(banks.retrieve_approved_answers(self.SENSITIVE, root=root)), 1)

    def test_question_source_scope_and_policy_metadata_changes_invalidate(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            banks.add_question(self.QUESTION, "Yes", root=root)
            self.assertTrue(banks.approve_answer(self.QUESTION, root=root)["ok"])
            original_bytes = profile_paths.answers_path(root).read_bytes()
            original = json.loads(original_bytes.decode("utf-8"))

            mutations = {
                "question_changed": lambda meta: meta.__setitem__(
                    "original_question", "Different original fixture question?"
                ),
                "question_or_source_changed": lambda meta: meta.__setitem__(
                    "question_id", "other.question"
                ),
                "source_changed": lambda meta: meta.__setitem__("source", "onboarding"),
                "scope_changed": lambda meta: meta.__setitem__("scope", "application"),
                "policy_or_question_changed": lambda meta: meta.update({
                    "sensitivity": "legal",
                    "reuse_policy": "per_application_confirmation",
                    "explicit_confirmation_required": True,
                }),
            }
            for expected, mutate in mutations.items():
                with self.subTest(expected=expected):
                    profile_paths.answers_path(root).write_bytes(original_bytes)
                    raw = copy.deepcopy(original)
                    mutate(raw["metadata"][self.QUESTION])
                    write_bank(root, raw)
                    entry = banks.list_answers(root=root)[0]
                    self.assertFalse(entry["approved"])
                    self.assertFalse(entry["approval_valid"])
                    self.assertEqual(entry["approval_status"], "invalidated")
                    if expected == "policy_or_question_changed":
                        self.assertIn(entry["approval_code"],
                                      ("question_changed", "policy_changed"))
                    elif expected == "question_or_source_changed":
                        self.assertIn(entry["approval_code"],
                                      ("question_changed", "source_changed"))
                    else:
                        self.assertEqual(entry["approval_code"], expected)
                    self.assertEqual(
                        banks.retrieve_approved_answers(self.QUESTION, root=root), []
                    )
                    self.assertEqual(unified.retrieve_answers(self.QUESTION, root=root), [])
            profile_paths.answers_path(root).write_bytes(original_bytes)
            self.assertTrue(banks.list_answers(root=root)[0]["approved"])

    def test_legacy_and_unlinked_entries_are_preserved_and_unbound_legacy_never_authorizes(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            path = profile_paths.answers_path(root)
            legacy = {
                "version": 1,
                "updated_at": "2025-01-01",
                "answers": {
                    "Willing to relocate?": "Yes",
                    "Do you know Python?": "Yes",
                    "What hourly rate would you expect for this role?": "55",
                    "Fixture custom unlinked question?": "Fixture answer",
                },
                "metadata": {
                    "Do you know Python?": {"status": "approved"},
                    "What hourly rate would you expect for this role?": {"status": "approved"},
                },
            }
            path.write_text(json.dumps(legacy), encoding="utf-8")
            before = path.read_bytes()
            entries = {item["question"]: item for item in banks.list_answers(root=root)}
            self.assertEqual(set(entries), set(legacy["answers"]))
            self.assertEqual(entries["Willing to relocate?"]["status"], "needs_review")
            self.assertEqual(entries["Fixture custom unlinked question?"]["status"],
                             "needs_review")
            self.assertEqual(entries["Do you know Python?"]["status"], "needs_review")
            self.assertFalse(entries["Do you know Python?"]["approved"])
            self.assertEqual(entries["Do you know Python?"]["approval_code"],
                             "legacy_approval_unbound")
            self.assertFalse(entries["What hourly rate would you expect for this role?"]["approved"])
            self.assertEqual(banks.retrieve_approved_answers("Do you know Python?", root=root), [])
            self.assertEqual(banks.retrieve_approved_answers(
                "What hourly rate would you expect for this role?", root=root), [])
            self.assertFalse(banks.answer_for_application("Do you know Python?", root=root)[
                "approved"
            ])
            self.assertEqual(path.read_bytes(), before)
            self.assertEqual(unified.retrieve_answers("Do you know Python?", root=root), [])

            unified_records = [
                item for item in unified.list_answers(root=root)["answers"]
                if item["source_type"] == unified.SOURCE_GLOBAL
            ]
            self.assertEqual(len(unified_records), 4)
            self.assertTrue(any(item["legacy_unlinked"] for item in unified_records
                                if item["question"] == "Fixture custom unlinked question?"))
            self.assertTrue(all(not item["reuse_authorized"] for item in unified_records))

            approved = banks.approve_answer("Fixture custom unlinked question?", root=root)
            self.assertTrue(approved["ok"], approved)
            stored = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(stored["version"], 1)
            self.assertEqual(stored["answers"], legacy["answers"])
            self.assertEqual(stored["metadata"]["Fixture custom unlinked question?"]["status"],
                             "approved")
            self.assertEqual(stored["metadata"]["Do you know Python?"], {"status": "approved"})
            self.assertEqual(len(banks.retrieve_approved_answers(
                "Fixture custom unlinked question?", root=root
            )), 1)


class ProfileBackedFactPhase1Tests(unittest.TestCase):
    EMAIL_QID = "personal.email"
    EMAIL_QUESTION = "What is your email address?"

    def test_profile_presence_is_not_authorization_and_fact_is_not_copied_to_global_bank(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            self.assertEqual(banks.count(root=root), 0)
            fact = unified.get_profile_fact(self.EMAIL_QID, root=root)
            self.assertTrue(fact["present"])
            self.assertTrue(fact["profile_backed"])
            self.assertEqual(fact["source_type"], unified.SOURCE_PROFILE)
            self.assertEqual(fact["source_id"], "identity.email")
            self.assertEqual(fact["source_provenance"]["storage"], "profile.json")
            self.assertEqual(fact["answer"], "fixture@example.test")
            self.assertFalse(fact["approved"])
            self.assertFalse(fact["approval_valid"])
            self.assertEqual(fact["approval_status"], "not_approved")
            self.assertFalse(fact["reuse_authorized"])
            self.assertEqual(fact["status"], "needs_review")
            listed = unified.list_profile_facts(root=root)["answers"]
            self.assertTrue(any(item["answer_id"] == f"profile:{self.EMAIL_QID}"
                                for item in listed))
            self.assertEqual(unified.retrieve_answers(self.EMAIL_QUESTION, root=root), [])
            lookup = unified.answer_for_application(self.EMAIL_QUESTION, root=root)
            self.assertFalse(lookup["approved"])
            self.assertTrue(lookup["requires_confirmation"])
            self.assertEqual(banks.count(root=root), 0)
            self.assertFalse(profile_paths.answers_path(root).read_text(
                encoding="utf-8"
            ).find("fixture@example.test") >= 0)
            self.assertFalse(profile_paths.profile_fact_approvals_path(root).exists())

    def test_profile_fact_approval_edit_direct_tamper_revoke_and_source_change(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            approved = unified.approve_profile_fact(self.EMAIL_QID, root=root)
            self.assertTrue(approved["ok"], approved)
            record = approved["approval"]
            self.assertEqual(record["approval_version"], 1)
            self.assertEqual(record["source_identity"]["source_id"], "identity.email")
            self.assertEqual(record["scope"], "global")
            self.assertEqual(approved["entry"]["answer"], "fixture@example.test")
            fact = unified.get_profile_fact(self.EMAIL_QID, root=root)
            self.assertTrue(fact["approved"])
            self.assertEqual(fact["approval_status"], "approved")
            self.assertTrue(fact["reuse_authorized"])
            self.assertEqual(fact["approval_fingerprint"],
                             approved["approval_fingerprint"])
            retrieved = unified.retrieve_answers(self.EMAIL_QUESTION, root=root)
            self.assertEqual(len(retrieved), 1)
            self.assertEqual(retrieved[0]["source_type"], unified.SOURCE_PROFILE)
            self.assertEqual(retrieved[0]["answer"], "fixture@example.test")
            self.assertEqual(retrieved[0]["approval_id"], approved["approval_id"])
            lookup = unified.answer_for_application(self.EMAIL_QUESTION, root=root)
            self.assertTrue(lookup["approved"])
            self.assertEqual(lookup["source_type"], unified.SOURCE_PROFILE)
            self.assertEqual(banks.count(root=root), 0)
            approvals_path = profile_paths.profile_fact_approvals_path(root)
            self.assertTrue(approvals_path.is_file())
            self.assertNotIn("fixture@example.test",
                             approvals_path.read_text(encoding="utf-8"))

            edited = q.update_answer(self.EMAIL_QID, "changed@example.test", root=root)
            self.assertTrue(edited["ok"], edited)
            fact = unified.get_profile_fact(self.EMAIL_QID, root=root)
            self.assertFalse(fact["approved"])
            self.assertFalse(fact["approval_valid"])
            self.assertEqual(fact["approval_status"], "invalidated")
            self.assertEqual(fact["answer"], "changed@example.test")
            self.assertTrue(fact["approval_invalid_reason"])
            stored_approvals = json.loads(approvals_path.read_text(encoding="utf-8"))
            stored_record = stored_approvals["approvals"][self.EMAIL_QID]
            self.assertTrue(stored_record.get("revoked_at"))
            self.assertEqual(stored_record.get("invalidation_code"), "content_changed")
            self.assertEqual(unified.retrieve_answers(self.EMAIL_QUESTION, root=root), [])
            self.assertEqual(banks.count(root=root), 0)

            reapproved = unified.approve_profile_fact(self.EMAIL_QID, root=root)
            self.assertTrue(reapproved["ok"], reapproved)
            self.assertNotEqual(reapproved["approval_fingerprint"],
                                approved["approval_fingerprint"])
            self.assertEqual(len(unified.retrieve_answers(self.EMAIL_QUESTION, root=root)), 1)

            revoked = unified.revoke_profile_fact(self.EMAIL_QID, root=root)
            self.assertTrue(revoked["ok"], revoked)
            self.assertTrue(revoked["revoked"])
            fact = unified.get_profile_fact(self.EMAIL_QID, root=root)
            self.assertFalse(fact["approved"])
            self.assertFalse(fact["reuse_authorized"])
            self.assertEqual(unified.retrieve_answers(self.EMAIL_QUESTION, root=root), [])

            # Re-approve, then edit profile.json out-of-band without any service reconciliation.
            self.assertTrue(unified.approve_profile_fact(self.EMAIL_QID, root=root)["ok"])
            profile_path = profile_paths.profile_json(root)
            raw_profile = json.loads(profile_path.read_text(encoding="utf-8"))
            raw_profile["identity"]["email"] = "direct-edit@example.test"
            storage.write_json(profile_path, raw_profile)
            fact = unified.get_profile_fact(self.EMAIL_QID, root=root)
            self.assertFalse(fact["approved"])
            self.assertEqual(fact["approval_status"], "invalidated")
            self.assertEqual(fact["approval_code"], "content_changed")
            self.assertEqual(unified.retrieve_answers(self.EMAIL_QUESTION, root=root), [])

    def test_profile_source_change_invalidates_approval(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            approved = unified.approve_profile_fact(self.EMAIL_QID, root=root)
            self.assertTrue(approved["ok"], approved)
            state = q.get_question(self.EMAIL_QID, root=root, include_state=True)
            loaded = catalog_service.load_catalog()
            modified = copy.deepcopy(loaded)
            for item in modified["questions"]:
                if item["id"] == self.EMAIL_QID:
                    item["profile_source"] = "identity.phone"
            modified_question = next(item for item in modified["questions"]
                                     if item["id"] == self.EMAIL_QID)
            changed = unified.profile_approval_state(
                modified_question, state, root=root, catalog=modified
            )
            self.assertFalse(changed["approved"])
            self.assertFalse(changed["approval_valid"])
            self.assertEqual(changed["approval_status"], "invalidated")
            self.assertEqual(changed["approval_code"], "source_changed")

    def test_preferences_and_profile_service_edits_invalidate_approvals(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            updated_prefs = prefs.update_preferences({"relocation": True}, root=root)
            self.assertTrue(updated_prefs["ok"], updated_prefs)
            approved = unified.approve_profile_fact(
                "availability.relocation_willingness", root=root
            )
            self.assertTrue(approved["ok"], approved)
            self.assertEqual(len(unified.retrieve_answers(
                "Are you willing to relocate for this role?", root=root
            )), 1)
            changed_prefs = prefs.update_preferences({"relocation": False}, root=root)
            self.assertTrue(changed_prefs["ok"], changed_prefs)
            relocation = unified.get_profile_fact(
                "availability.relocation_willingness", root=root
            )
            self.assertFalse(relocation["approved"])
            self.assertEqual(relocation["approval_status"], "invalidated")
            self.assertEqual(unified.retrieve_answers(
                "Are you willing to relocate for this role?", root=root
            ), [])

            self.assertTrue(unified.approve_profile_fact("personal.phone", root=root)["ok"])
            self.assertEqual(len(unified.retrieve_answers(
                "What is your phone number?", root=root
            )), 1)
            def update_phone(data):
                data["identity"]["phone"] = "555-010-0199"
                return data

            changed_profile = profile_service.update_profile(update_phone, root=root)
            self.assertTrue(changed_profile["ok"], changed_profile)
            phone = unified.get_profile_fact("personal.phone", root=root)
            self.assertFalse(phone["approved"])
            self.assertEqual(phone["approval_status"], "invalidated")
            self.assertEqual(unified.retrieve_answers(
                "What is your phone number?", root=root
            ), [])
            self.assertEqual(banks.count(root=root), 0)


class ApplicationScopePhase1Tests(unittest.TestCase):
    QUESTION = "Do you require visa sponsorship?"

    def test_application_answers_stay_isolated_and_have_content_bound_approval(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            add_fixture_opportunity(root, "fixture-key-1", job_id="J1")
            # Add a second opportunity to verify application isolation.
            state = wf.load_workflow_state(root)
            second = copy.deepcopy(state["opportunities"]["fixture-key-1"])
            second["key"] = "fixture-key-2"
            second["job"]["job_id"] = "J2"
            second["job"]["url"] = "https://example.test/job/J2"
            second["jd_meta"]["fingerprint"] = "fixture-fp-J2"
            state["opportunities"]["fixture-key-2"] = second
            state["order"] = ["fixture-key-1", "fixture-key-2"]
            wf.save_workflow_state(state, root)
            bank_before = profile_paths.answers_path(root).read_bytes()

            saved = wf.save_question_answer(root, "fixture-key-1", self.QUESTION, "No")
            self.assertTrue(saved["ok"], saved)
            self.assertEqual(saved["status"], "restricted")
            self.assertFalse(saved["stored_in_answer_bank"])
            self.assertEqual(profile_paths.answers_path(root).read_bytes(), bank_before)
            self.assertEqual(banks.count(root=root), 0)

            listed = unified.list_answers(
                root=root, include_application=True, application_key="fixture-key-1"
            )["answers"]
            app_records = [item for item in listed
                           if item["source_type"] == unified.SOURCE_APPLICATION]
            self.assertEqual(len(app_records), 1)
            app_record = app_records[0]
            self.assertEqual(app_record["scope"], "application")
            self.assertEqual(app_record["application_key"], "fixture-key-1")
            self.assertEqual(app_record["status"], "restricted")
            self.assertFalse(app_record["approval_valid"])
            self.assertFalse(app_record["reuse_authorized"])
            self.assertFalse(app_record["auto_reusable"])
            self.assertTrue(app_record["legacy"])
            self.assertFalse(any(
                item["source_type"] == unified.SOURCE_APPLICATION
                for item in unified.list_answers(
                    root=root, include_application=True,
                    application_key="fixture-key-2",
                )["answers"]
            ))
            self.assertFalse(any(
                item["source_type"] == unified.SOURCE_APPLICATION
                for item in unified.list_answers(root=root)["answers"]
            ))
            self.assertEqual(unified.retrieve_answers(self.QUESTION, root=root), [])

            approved = unified.approve_answer(
                source_type=unified.SOURCE_APPLICATION, question=self.QUESTION,
                application_key="fixture-key-1", root=root,
            )
            self.assertTrue(approved["ok"], approved)
            self.assertEqual(approved["status"], "approved")
            self.assertFalse(approved["record"]["auto_reusable"])
            self.assertTrue(approved["record"]["sensitive"])
            self.assertTrue(approved["approval_fingerprint"])
            self.assertEqual(profile_paths.answers_path(root).read_bytes(), bank_before)
            entry = wf.load_workflow_state(root)["opportunities"]["fixture-key-1"]
            record = wf._question_record(entry, self.QUESTION)
            self.assertTrue(wf.question_confirmation_valid(entry, record))
            app_record = next(
                item for item in unified.list_answers(
                    root=root, include_application=True,
                    application_key="fixture-key-1",
                )["answers"] if item["source_type"] == unified.SOURCE_APPLICATION
            )
            self.assertTrue(app_record["approval_valid"])
            self.assertEqual(app_record["approval_status"], "approved")
            self.assertFalse(app_record["reuse_authorized"])
            self.assertTrue(app_record["scope_reuse_authorized"])
            self.assertFalse(app_record["auto_reusable"])
            self.assertEqual(app_record["approval_fingerprint"],
                             approved["approval_fingerprint"])
            self.assertEqual(unified.retrieve_answers(self.QUESTION, root=root), [])
            app_candidate = unified.retrieve_answers(
                self.QUESTION, root=root, include_application=True,
                application_key="fixture-key-1", include_unapproved=True,
            )
            self.assertEqual(len(app_candidate), 1)
            self.assertEqual(app_candidate[0]["source_type"],
                             unified.SOURCE_APPLICATION)
            self.assertFalse(app_candidate[0]["reuse_authorized"])

            edited = wf.edit_question_answer(
                root, "fixture-key-1", self.QUESTION, "Yes"
            )
            self.assertTrue(edited["ok"], edited)
            self.assertEqual(edited["status"], "restricted")
            entry = wf.load_workflow_state(root)["opportunities"]["fixture-key-1"]
            record = wf._question_record(entry, self.QUESTION)
            self.assertNotIn("approval", record)
            self.assertFalse(wf.question_confirmation_valid(entry, record))
            app_record = next(
                item for item in unified.list_answers(
                    root=root, include_application=True,
                    application_key="fixture-key-1",
                )["answers"] if item["source_type"] == unified.SOURCE_APPLICATION
            )
            self.assertFalse(app_record["approval_valid"])
            self.assertFalse(app_record["approved"])
            self.assertFalse(any(
                item["source_type"] == unified.SOURCE_APPLICATION
                for item in unified.list_answers(
                    root=root, include_application=True,
                    application_key="fixture-key-2",
                )["answers"]
            ))

            confirmed = wf.confirm_question_for_job(
                root, "fixture-key-1", self.QUESTION, approve=True, answer="Yes"
            )
            self.assertTrue(confirmed["ok"], confirmed)
            self.assertEqual(confirmed["status"], "confirmed_for_job")
            self.assertTrue(confirmed["approval_fingerprint"])
            entry = wf.load_workflow_state(root)["opportunities"]["fixture-key-1"]
            record = wf._question_record(entry, self.QUESTION)
            self.assertTrue(wf.question_confirmation_valid(entry, record))

            revoked = unified.revoke_answer(
                source_type=unified.SOURCE_APPLICATION, question=self.QUESTION,
                application_key="fixture-key-1", root=root,
            )
            self.assertTrue(revoked["ok"], revoked)
            self.assertEqual(revoked["status"], "restricted")
            self.assertNotIn("approval", wf._question_record(
                wf.load_workflow_state(root)["opportunities"]["fixture-key-1"],
                self.QUESTION,
            ))

            # JD change invalidates application approval/confirmation.
            self.assertTrue(wf.confirm_question_for_job(
                root, "fixture-key-1", self.QUESTION, approve=True, answer="Yes"
            )["ok"])
            state = wf.load_workflow_state(root)
            entry = state["opportunities"]["fixture-key-1"]
            self.assertTrue(wf._invalidate_after_jd_change(entry, "fixture JD changed"))
            state["opportunities"]["fixture-key-1"] = entry
            wf.save_workflow_state(state, root)
            record = wf._question_record(entry, self.QUESTION)
            self.assertFalse(record.get("confirmed_for_job"))
            self.assertNotIn("approval", record)
            self.assertFalse(wf.question_confirmation_valid(entry, record))
            self.assertEqual(profile_paths.answers_path(root).read_bytes(), bank_before)


class UnifiedApiCliAndConcurrencyTests(unittest.TestCase):
    def test_unified_api_profile_approval_legacy_adapters_and_application_scope(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            status, body = ui.dispatch(
                "GET", "/api/answers/unified", root=root
            )
            self.assertEqual(status, 200, body)
            self.assertTrue(body["ok"])
            email = next(item for item in body["answers"]
                         if item["answer_id"] == "profile:personal.email")
            self.assertEqual(email["source_type"], unified.SOURCE_PROFILE)
            self.assertFalse(email["approval_valid"])

            status, body = ui.dispatch(
                "POST", "/api/answers/profile/approve",
                {"question_id": "personal.email"}, root=root,
            )
            self.assertEqual(status, 200, body)
            self.assertEqual(body["status"], "approved")
            self.assertEqual(body["entry"]["status"], "approved")
            self.assertTrue(body["entry"]["approval_fingerprint"])
            status, question = ui.dispatch(
                "GET", "/api/questionnaire/questions/personal.email", root=root
            )
            self.assertEqual(status, 200, question)
            self.assertTrue(question["question"]["approved"])
            self.assertTrue(question["question"]["approval_valid"])
            status, filtered = ui.dispatch(
                "GET", "/api/answers/unified?status=approved&include_profile=true",
                root=root,
            )
            self.assertEqual(status, 200, filtered)
            self.assertTrue(any(item["answer_id"] == "profile:personal.email"
                                for item in filtered["answers"]))

            status, revoked = ui.dispatch(
                "POST", "/api/answers/profile/revoke",
                {"question_id": "personal.email"}, root=root,
            )
            self.assertEqual(status, 200, revoked)
            self.assertEqual(revoked["status"], "needs_review")
            self.assertTrue(revoked["revoked"])
            self.assertEqual(unified.retrieve_answers(
                "What is your email address?", root=root
            ), [])

            status, via_legacy_route = ui.dispatch(
                "POST", "/api/answers/approve",
                {"question_id": "personal.email", "source_type": "profile_backed"},
                root=root,
            )
            self.assertEqual(status, 200, via_legacy_route)
            self.assertEqual(via_legacy_route["answer"]["status"], "approved")
            status, question_approved = ui.dispatch(
                "POST", "/api/questionnaire/answers/approve",
                {"question_id": "personal.email"}, root=root,
            )
            self.assertEqual(status, 200, question_approved)
            self.assertTrue(question_approved["approval_fingerprint"])
            status, question_revoked = ui.dispatch(
                "POST", "/api/questionnaire/answers/revoke",
                {"question_id": "personal.email"}, root=root,
            )
            self.assertEqual(status, 200, question_revoked)
            self.assertEqual(question_revoked["status"], "needs_review")

            # Legacy global route payload remains compatible.
            banks.add_question("Fixture legacy adapter question?", "Fixture answer", root=root)
            status, legacy = ui.dispatch(
                "POST", "/api/answers/approve",
                {"question": "Fixture legacy adapter question?"}, root=root,
            )
            self.assertEqual(status, 200, legacy)
            self.assertEqual(legacy["answer"]["status"], "approved")
            self.assertTrue(legacy["answer"]["approval_fingerprint"])
            status, legacy_list = ui.dispatch("GET", "/api/answers", root=root)
            self.assertEqual(status, 200, legacy_list)
            self.assertTrue(any(item["question"] == "Fixture legacy adapter question?"
                                for item in legacy_list["answers"]))

            add_fixture_opportunity(root, "api-app-key", job_id="API1")
            self.assertTrue(wf.save_question_answer(
                root, "api-app-key", "Do you require visa sponsorship?", "No"
            )["ok"])
            status, viewed = ui.dispatch(
                "GET",
                "/api/answers/unified?include_application=true"
                "&application_key=api-app-key",
                root=root,
            )
            self.assertEqual(status, 200, viewed)
            self.assertTrue(any(item["source_type"] == unified.SOURCE_APPLICATION
                                and item["application_key"] == "api-app-key"
                                for item in viewed["answers"]))

    def test_unified_cli_commands_manage_profile_facts_and_global_answers(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            env = {
                **os.environ,
                profile_paths.ENV_VAR: str(root),
                "PYTHONDONTWRITEBYTECODE": "1",
            }

            def run(*args):
                return subprocess.run(
                    [sys.executable, str(ROOT / "scripts" / "runtime" / "answers.py"),
                     *args],
                    cwd=ROOT, env=env, capture_output=True, text=True, check=False,
                )

            listed = run("profile-list")
            self.assertEqual(listed.returncode, 0, listed.stderr)
            profile_list = json.loads(listed.stdout)
            self.assertTrue(profile_list["ok"])
            self.assertTrue(any(item["answer_id"] == "profile:personal.email"
                                for item in profile_list["answers"]))

            approved = run("profile-approve", "personal.email")
            self.assertEqual(approved.returncode, 0, approved.stderr)
            approved_payload = json.loads(approved.stdout)
            self.assertEqual(approved_payload["status"], "approved")
            self.assertTrue(approved_payload["approval_fingerprint"])

            unified_review = run("review", "--unified")
            self.assertEqual(unified_review.returncode, 0, unified_review.stderr)
            review_payload = json.loads(unified_review.stdout)
            self.assertTrue(any(item["answer_id"] == "profile:personal.email"
                                and item["approval_status"] == "approved"
                                for item in review_payload["answers"]))

            revoked = run("profile-revoke", "personal.email")
            self.assertEqual(revoked.returncode, 0, revoked.stderr)
            self.assertTrue(json.loads(revoked.stdout)["revoked"])
            after = json.loads(run("profile-list").stdout)
            email = next(item for item in after["answers"]
                         if item["answer_id"] == "profile:personal.email")
            self.assertFalse(email["approved"])

            added = run("add", "Fixture CLI custom question?", "Fixture CLI answer")
            self.assertEqual(added.returncode, 0, added.stderr)
            approved_global = run("approve", "Fixture CLI custom question?")
            self.assertEqual(approved_global.returncode, 0, approved_global.stderr)
            self.assertEqual(json.loads(approved_global.stdout)["status"], "approved")

    def test_concurrent_global_writes_and_approvals_remain_consistent(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)

            outcomes = {}

            def add_and_approve(index: int) -> None:
                question = f"Fixture concurrent question {index}?"
                added = banks.add_question(question, f"Answer {index}", root=root)
                if not added.get("ok"):
                    outcomes[index] = False
                    return
                approved = banks.approve_answer(question, root=root)
                outcomes[index] = bool(
                    approved.get("ok") and approved.get("approval_fingerprint")
                )

            threads = [
                threading.Thread(target=add_and_approve, args=(index,))
                for index in range(4)
            ]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=20)
                self.assertFalse(thread.is_alive())
            self.assertEqual([outcomes.get(index) for index in range(4)],
                             [True, True, True, True])
            entries = banks.list_answers(root=root)
            self.assertEqual(len(entries), 4)
            self.assertTrue(all(item["status"] == "approved" and item["approved"]
                                for item in entries))
            stored = json.loads(profile_paths.answers_path(root).read_text(encoding="utf-8"))
            self.assertEqual(stored["version"], 1)
            self.assertEqual(len(stored["answers"]), 4)


if __name__ == "__main__":
    unittest.main()
