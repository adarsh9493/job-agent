"""Regression tests for the independent Phase 2 audit remediation."""
from __future__ import annotations

import copy
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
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
    question_catalog_service as catalog,
    questionnaire_service as q,
    storage,
    ui_api_service as ui,
)


def synthetic_profile(preferences=None) -> dict:
    return {
        "schema_version": 1,
        "identity": {
            "legal_name": "Fixture User",
            "email": "fixture@example.test",
            "phone": "555-010-0100",
            "location": "Detroit, MI",
        },
        "work_authorization": {"status": "US citizen"},
        "preferences": copy.deepcopy(preferences or {}),
        "education": ["B.S. Mechanical Engineering"],
        "experience": [{
            "title": "Validation Engineer",
            "employer": "Fixture Motors",
            "dates": "2020 - Present",
            "details": ["Validated ADAS features"],
        }],
        "skills": ["Python", "CANoe"],
        "projects": ["Fixture Test Rig"],
        "certifications": ["Fixture Safety Certificate"],
    }


def make_root(base: str, *, preferences=None) -> Path:
    root = Path(base) / "profile"
    profile_service.initialize_profile(root)
    saved = profile_service.save_profile(
        synthetic_profile(preferences), root=root
    )
    assert saved["ok"], saved
    banks.initialize(root=root)
    prefs.initialize_preferences(root=root)
    return root


class CompensationRemediationTests(unittest.TestCase):
    def test_compensation_never_auto_populated_or_mutating_preferences(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir, preferences={
                "salary_floor": 90000,
                "salary_expectations": 100000,
                "work_modes": ["remote"],
            })
            before_prefs = copy.deepcopy(prefs.load_preferences(root))
            for qid in ("compensation.desired_salary",
                        "compensation.minimum_salary",
                        "compensation.salary_range"):
                state = q.get_question_state(qid, root=root)
                self.assertEqual(state["status"], q.STATE_NOT_ANSWERED, qid)
                self.assertFalse(state["from_source_of_truth"], qid)
                self.assertFalse(state["answered"], qid)
                self.assertEqual(state["display_value"], "", qid)
            snapshot = q.questionnaire_snapshot(root=root)
            self.assertNotIn(
                "compensation.minimum_salary",
                [item["question_id"] for item in snapshot["progress"]["questions"]
                 if item["status"] == q.STATE_FROM_PROFILE],
            )

            rejected = q.save_answer("compensation.minimum_salary", 95000, root=root)
            self.assertFalse(rejected["ok"])
            self.assertEqual(rejected["code"], "explicit_confirmation_required")
            self.assertEqual(prefs.load_preferences(root), before_prefs)
            self.assertEqual(banks.count(root=root), 0)

            saved = q.save_answer(
                "compensation.minimum_salary", 95000, root=root, confirm=True
            )
            self.assertTrue(saved["ok"], saved)
            self.assertEqual(saved["status"], "restricted")
            self.assertEqual(saved["state"]["status"], q.STATE_REQUIRES_CONFIRMATION)
            self.assertEqual(saved["entry"]["question_id"], "compensation.minimum_salary")
            self.assertEqual(saved["entry"]["sensitivity"], "compensation")
            self.assertEqual(saved["entry"]["reuse_policy"], "per_application_confirmation")
            self.assertTrue(saved["entry"]["explicit_confirmation_required"])
            self.assertTrue(saved["entry"].get("confirmed_at"))
            self.assertEqual(prefs.load_preferences(root), before_prefs)

            update_rejected = q.update_answer("compensation.minimum_salary", 100000, root=root)
            self.assertFalse(update_rejected["ok"])
            self.assertEqual(update_rejected["code"], "explicit_confirmation_required")
            self.assertEqual(prefs.load_preferences(root), before_prefs)

            updated = q.update_answer(
                "compensation.minimum_salary", 100000, root=root, confirm=True
            )
            self.assertTrue(updated["ok"], updated)
            self.assertEqual(updated["status"], "restricted")
            self.assertEqual(prefs.load_preferences(root), before_prefs)

            cleared = q.clear_answer("compensation.minimum_salary", root=root)
            self.assertTrue(cleared["ok"], cleared)
            self.assertEqual(prefs.load_preferences(root), before_prefs)
            self.assertEqual(banks.count(root=root), 0)

            status, api_rejected = ui.dispatch(
                "POST", "/api/questionnaire/answers",
                {"question_id": "compensation.hourly_rate", "value": 55},
                root=root,
            )
            self.assertEqual(status, 400)
            self.assertEqual(api_rejected["code"], "explicit_confirmation_required")
            self.assertEqual(banks.count(root=root), 0)
            status, api_saved = ui.dispatch(
                "POST", "/api/questionnaire/answers",
                {"question_id": "compensation.hourly_rate", "value": 55, "confirm": True},
                root=root,
            )
            self.assertEqual(status, 200, api_saved)
            self.assertEqual(api_saved["status"], "restricted")
            self.assertEqual(prefs.load_preferences(root), before_prefs)

    def test_catalog_and_validator_forbid_compensation_profile_sources(self):
        loaded = catalog.load_catalog()
        for item in loaded["questions"]:
            if item.get("category_id") == "compensation":
                self.assertIsNone(item.get("profile_source"), item["id"])
        modified = copy.deepcopy(loaded)
        target = next(item for item in modified["questions"]
                      if item["id"] == "compensation.hourly_rate")
        target["profile_source"] = "identity.legal_name"
        with self.assertRaises(catalog.QuestionCatalogError) as context:
            catalog.validate_catalog(modified)
        self.assertIn("profile_source", str(context.exception))


class CatalogSensitivityEnforcementTests(unittest.TestCase):
    BYPASS_VECTORS = (
        "demographics.other_self_identification",
        "compensation.hourly_rate",
        "employment.non_compete_restrictions",
        "employment.non_compete_details",
        "employment.relatives_at_employer",
        "other.minimum_age_confirmation",
        "other.drug_screening_willingness",
    )

    def test_canonical_text_and_alias_bypasses_are_restricted_everywhere(self):
        loaded = catalog.load_catalog()
        by_id = {item["id"]: item for item in loaded["questions"]}
        for qid in self.BYPASS_VECTORS:
            item = by_id[qid]
            for reference in (item["question"], item["aliases"][0]):
                with self.subTest(question_id=qid, reference=reference):
                    matched = catalog.match_question_reference(reference)
                    self.assertIsNotNone(matched)
                    self.assertEqual(matched["id"], qid)
                    policy = catalog.resolve_answer_policy(reference)
                    self.assertTrue(policy["requires_restriction"])
                    self.assertTrue(catalog.question_requires_restriction(matched))
                    with tempfile.TemporaryDirectory() as temp_dir:
                        root = make_root(temp_dir)
                        added = banks.add_question(reference, "Fixture answer", root=root)
                        self.assertTrue(added["ok"], added)
                        self.assertEqual(added["status"], "restricted")
                        # Restricted answers are not reusable before explicit approval.
                        self.assertEqual(banks.retrieve_approved_answers(reference, root=root), [])
                        lookup = banks.answer_for_application(reference, root=root)
                        self.assertFalse(lookup["approved"])
                        self.assertIsNone(lookup["answer"])
                        if qid == "employment.non_compete_details":
                            # Conditional restricted detail still requires its condition before approval.
                            conditional = banks.approve_answer(reference, root=root)
                            self.assertFalse(conditional["ok"])
                            self.assertEqual(conditional["code"], "conditional_not_satisfied")
                        else:
                            approved = banks.approve_answer(reference, root=root)
                            self.assertTrue(approved["ok"], approved)
                            self.assertEqual(approved["status"], "approved")
                            self.assertTrue(approved["approval_fingerprint"])
                            retrieved = banks.retrieve_approved_answers(reference, root=root)
                            self.assertEqual(len(retrieved), 1)
                            self.assertEqual(retrieved[0]["answer"], "Fixture answer")
                            lookup = banks.answer_for_application(reference, root=root)
                            self.assertTrue(lookup["approved"])
                            updated = banks.update_answer(reference, "Updated answer", root=root)
                            self.assertTrue(updated["ok"], updated)
                            self.assertEqual(updated["status"], "restricted")
                            updated_entry = banks.list_answers(root=root)[0]
                            self.assertFalse(updated_entry["approved"])
                            self.assertEqual(banks.retrieve_approved_answers(reference, root=root), [])
                            reapproved = banks.approve_answer(reference, root=root)
                            self.assertTrue(reapproved["ok"], reapproved)

    def test_all_catalog_restricted_questions_classify_and_require_explicit_approval(self):
        loaded = catalog.load_catalog()
        restricted = [item for item in loaded["questions"]
                      if catalog.question_requires_restriction(item)]
        self.assertGreaterEqual(len(restricted), 20)
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            for item in restricted:
                for reference in (item["question"], item["id"], item["aliases"][0]):
                    matched = catalog.match_question_reference(reference)
                    self.assertEqual(matched["id"], item["id"], reference)
                added = banks.add_question(item["question"], "Fixture answer", root=root)
                self.assertTrue(added["ok"], (item["id"], added))
                self.assertEqual(added["status"], "restricted", item["id"])
                pending_entry = next(
                    entry for entry in banks.list_answers(root=root)
                    if entry["question"] == item["question"]
                )
                self.assertFalse(pending_entry["approved"], item["id"])
                approved = banks.approve_answer(item["question"], root=root)
                if item.get("conditional_on"):
                    self.assertFalse(approved["ok"], item["id"])
                    self.assertEqual(approved["code"], "conditional_not_satisfied", item["id"])
                else:
                    self.assertTrue(approved["ok"], (item["id"], approved))
                    self.assertEqual(approved["status"], "approved", item["id"])
                    self.assertTrue(approved["approval_fingerprint"], item["id"])
            summary = banks.summary(root=root)
            conditional_count = sum(1 for item in restricted if item.get("conditional_on"))
            self.assertEqual(summary["approved_count"], len(restricted) - conditional_count)
            self.assertEqual(summary["restricted_count"], conditional_count)

    def test_legacy_api_and_manual_crud_enforce_catalog_policy(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            for question in (
                "Is there any other voluntary self-identification information you would like "
                "to provide?",
                "Expected hourly rate",
                "Non-compete agreement",
            ):
                status, added = ui.dispatch(
                    "POST", "/api/answers",
                    {"question": question, "answer": "Fixture answer"}, root=root,
                )
                self.assertEqual(status, 200, added)
                self.assertEqual(added["answer"]["status"], "restricted")
                self.assertFalse(banks.answer_for_application(question, root=root)["approved"])
                status, approved = ui.dispatch(
                    "POST", "/api/answers/approve", {"question": question}, root=root
                )
                self.assertEqual(status, 200, approved)
                self.assertEqual(approved["answer"]["status"], "approved")
                self.assertTrue(approved["answer"]["approval_fingerprint"])
                status, updated = ui.dispatch(
                    "PUT", "/api/answers",
                    {"question": question, "answer": "Changed fixture answer"}, root=root,
                )
                self.assertEqual(status, 200, updated)
                self.assertEqual(updated["answer"]["status"], "restricted")
                self.assertFalse(updated["answer"]["approved"])
                self.assertFalse(banks.answer_for_application(question, root=root)["approved"])
                status, reapproved = ui.dispatch(
                    "POST", "/api/answers/approve", {"question": question}, root=root
                )
                self.assertEqual(status, 200, reapproved)
                self.assertEqual(reapproved["answer"]["status"], "approved")

            # Non-sensitive manual questions retain normal approval/reuse behavior.
            status, added = ui.dispatch(
                "POST", "/api/answers",
                {"question": "Do you enjoy fixture testing?", "answer": "Yes"}, root=root,
            )
            self.assertEqual(status, 200, added)
            self.assertEqual(added["answer"]["status"], "needs_review")
            status, approved = ui.dispatch(
                "POST", "/api/answers/approve",
                {"question": "Do you enjoy fixture testing?"}, root=root,
            )
            self.assertEqual(status, 200, approved)
            self.assertEqual(approved["answer"]["status"], "approved")
            lookup = banks.answer_for_application("Do you enjoy fixture testing?", root=root)
            self.assertTrue(lookup["approved"])
            self.assertEqual(lookup["answer"], "Yes")

    def test_legacy_schema_answers_are_never_auto_approved(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            bank_path = profile_paths.answers_path(root)
            legacy = {
                "version": 1,
                "updated_at": "2025-01-01",
                "answers": {
                    "What hourly rate would you expect for this role?": "55",
                    "Non-compete agreement": "Yes",
                    "Do you know Python?": "Yes",
                },
                "metadata": {
                    "Do you know Python?": {"status": "approved"},
                    "What hourly rate would you expect for this role?": {"status": "approved"},
                },
            }
            bank_path.write_text(json.dumps(legacy), encoding="utf-8")
            before = bank_path.read_bytes()
            entries = {item["question"]: item for item in banks.list_answers(root=root)}
            self.assertEqual(entries["What hourly rate would you expect for this role?"]["status"],
                             "restricted")
            self.assertEqual(entries["Non-compete agreement"]["status"], "restricted")
            # Legacy approved metadata without content-bound fingerprints fails closed.
            self.assertEqual(entries["Do you know Python?"]["status"], "needs_review")
            self.assertFalse(entries["Do you know Python?"]["approved"])
            self.assertEqual(entries["Do you know Python?"]["approval_code"],
                             "legacy_approval_unbound")
            self.assertEqual(bank_path.read_bytes(), before)
            self.assertTrue(banks.approve_answer(
                "What hourly rate would you expect for this role?", root=root
            )["ok"])
            self.assertTrue(banks.answer_for_application(
                "What hourly rate would you expect for this role?", root=root
            )["approved"])


class MetadataDowngradeRemediationTests(unittest.TestCase):
    def test_restricted_metadata_cannot_be_downgraded_and_reused(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            saved = q.save_answer("compensation.hourly_rate", 55, root=root, confirm=True)
            self.assertTrue(saved["ok"], saved)
            question_key = saved["entry"]["question"]
            weaker = {
                "question_id": "compensation.hourly_rate",
                "category": "compensation",
                "answer_type": "numeric",
                "sensitivity": "none",
                "reuse_policy": "reusable_after_approval",
                "explicit_confirmation_required": False,
                "source": "onboarding",
                "scope": "global",
                "catalog_version": "1.0.0",
                "structured_value": 60,
            }
            updated = banks.update_answer(question_key, "60", root=root, metadata=weaker)
            self.assertTrue(updated["ok"], updated)
            self.assertEqual(updated["status"], "restricted")
            self.assertEqual(updated["metadata"]["sensitivity"], "compensation")
            self.assertEqual(updated["metadata"]["reuse_policy"],
                             "per_application_confirmation")
            self.assertTrue(updated["metadata"]["explicit_confirmation_required"])
            denied = banks.approve_answer(question_key, root=root)
            self.assertTrue(denied["ok"], denied)
            self.assertEqual(denied["status"], "approved")
            self.assertTrue(denied["approval_fingerprint"])
            approved_entry = banks.list_answers(root=root)[0]
            self.assertEqual(approved_entry["sensitivity"], "compensation")
            self.assertEqual(approved_entry["reuse_policy"],
                             "per_application_confirmation")
            self.assertTrue(banks.answer_for_application(question_key, root=root)["approved"])

            attached = banks.attach_answer_metadata(question_key, weaker, root=root)
            self.assertTrue(attached["ok"], attached)
            self.assertEqual(attached["metadata"]["sensitivity"], "compensation")
            self.assertEqual(attached["metadata"]["reuse_policy"],
                             "per_application_confirmation")
            # Editing the answer invalidates the prior explicit approval.
            edited = banks.update_answer(question_key, "61", root=root)
            self.assertTrue(edited["ok"], edited)
            self.assertEqual(edited["status"], "restricted")
            self.assertFalse(banks.answer_for_application(question_key, root=root)["approved"])

    def test_existing_metadata_restriction_is_preserved_on_weaker_update(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            metadata = {
                "sensitivity": "legal",
                "reuse_policy": "per_application_confirmation",
                "explicit_confirmation_required": True,
                "source": "manual",
                "scope": "global",
            }
            added = banks.add_question(
                "Fixture custom legal question?", "Yes", root=root, metadata=metadata
            )
            self.assertTrue(added["ok"], added)
            self.assertEqual(added["status"], "restricted")
            updated = banks.update_answer(
                "Fixture custom legal question?", "No", root=root,
                metadata={
                    "sensitivity": "none",
                    "reuse_policy": "reusable_after_approval",
                    "explicit_confirmation_required": False,
                },
            )
            self.assertTrue(updated["ok"], updated)
            self.assertEqual(updated["status"], "restricted")
            self.assertEqual(updated["metadata"]["sensitivity"], "legal")
            approved = banks.approve_answer(
                "Fixture custom legal question?", root=root
            )
            self.assertTrue(approved["ok"], approved)
            self.assertEqual(approved["status"], "approved")
            self.assertEqual(banks.list_answers(root=root)[0]["sensitivity"], "legal")

    def test_legitimate_non_sensitive_metadata_update_still_works(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            metadata = {
                "question_id": "personal.preferred_name",
                "category": "personal_contact",
                "answer_type": "text",
                "sensitivity": "personal_contact",
                "reuse_policy": "reusable_after_approval",
                "explicit_confirmation_required": False,
                "source": "onboarding",
                "scope": "global",
                "catalog_version": "1.0.0",
                "explanation": "kept",
            }
            added = banks.add_question(
                "Fixture non-sensitive question", "Sam", root=root, metadata=metadata
            )
            self.assertTrue(added["ok"], added)
            self.assertEqual(added["status"], "needs_review")
            self.assertTrue(banks.approve_answer("Fixture non-sensitive question", root=root)["ok"])
            updated = banks.update_answer(
                "Fixture non-sensitive question", "Samuel", root=root,
                metadata={"sensitivity": "none",
                          "reuse_policy": "reusable_after_approval",
                          "explicit_confirmation_required": False},
            )
            self.assertTrue(updated["ok"], updated)
            self.assertEqual(updated["status"], "needs_review")
            self.assertEqual(updated["metadata"].get("explanation"), "kept")
            self.assertTrue(banks.approve_answer("Fixture non-sensitive question", root=root)["ok"])


class ConditionalLifecycleRemediationTests(unittest.TestCase):
    def test_dependent_answer_is_invalidated_and_requires_reapproval(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir, preferences={"relocation": False})
            self.assertFalse(q.question_is_available("availability.relocation_locations", root=root))
            blocked = q.save_answer(
                "availability.relocation_locations", "Detroit, MI", root=root
            )
            self.assertFalse(blocked["ok"])
            self.assertEqual(blocked["code"], "conditional_not_satisfied")

            prefs.update_preferences({"relocation": True}, root=root)
            self.assertTrue(q.question_is_available("availability.relocation_locations", root=root))
            saved = q.save_answer(
                "availability.relocation_locations", "Detroit, MI", root=root
            )
            self.assertTrue(saved["ok"], saved)
            approved = q.approve_answer("availability.relocation_locations", root=root)
            self.assertTrue(approved["ok"], approved)
            self.assertTrue(banks.answer_for_application(
                "Which locations would you prefer to relocate to?", root=root
            )["approved"])

            prefs.update_preferences({"relocation": False}, root=root)
            entry = banks.list_answers(root=root)[0]
            self.assertEqual(entry["status"], "needs_review")
            self.assertFalse(entry["approved"])
            self.assertEqual(banks.retrieve_approved_answers(
                "Which locations would you prefer to relocate to?", root=root
            ), [])
            lookup = banks.answer_for_application(
                "Which locations would you prefer to relocate to?", root=root
            )
            self.assertFalse(lookup["approved"])
            self.assertIsNone(lookup["answer"])

            state = q.get_question_state("availability.relocation_locations", root=root)
            self.assertEqual(state["status"], q.STATE_CONDITIONALLY_UNAVAILABLE)
            self.assertFalse(state["available"])
            self.assertFalse(state["approved"])
            self.assertFalse(state["reusable"])
            self.assertTrue(state["conditional_invalid"])
            self.assertFalse(state["catalog_aligned"])
            self.assertIn("conditional_prerequisite_not_satisfied", state["stale_reasons"])
            review = q.review_answers(root=root)
            reviewed = next(item for item in review["answers"]
                            if item["id"] == "availability.relocation_locations")
            self.assertEqual(reviewed["status"], q.STATE_CONDITIONALLY_UNAVAILABLE)
            stale = q.stale_answers(root=root)
            stale_item = next(item for item in stale["answers"]
                              if item["question_id"] == "availability.relocation_locations")
            self.assertIn("conditional_prerequisite_not_satisfied", stale_item["reasons"])
            progress_default = q.progress(root=root)
            self.assertEqual(progress_default["conditional_unavailable"], 0)
            self.assertNotIn(
                "availability.relocation_locations",
                [item["question_id"] for item in progress_default["questions"]],
            )
            progress_all = q.progress(root=root, apply_conditions=False)
            self.assertEqual(progress_all["conditional_unavailable"], 1)
            conditional = next(item for item in progress_all["questions"]
                               if item["question_id"] == "availability.relocation_locations")
            self.assertEqual(conditional["status"], q.STATE_CONDITIONALLY_UNAVAILABLE)
            self.assertEqual(banks.count(root=root), 1)

            prefs.update_preferences({"relocation": True}, root=root)
            restored = q.get_question_state("availability.relocation_locations", root=root)
            self.assertEqual(restored["status"], q.STATE_NEEDS_REVIEW)
            self.assertFalse(restored["approved"])
            self.assertFalse(restored["reusable"])
            self.assertFalse(banks.answer_for_application(
                "Which locations would you prefer to relocate to?", root=root
            )["approved"])
            reapproved = q.approve_answer("availability.relocation_locations", root=root)
            self.assertTrue(reapproved["ok"], reapproved)
            self.assertTrue(banks.answer_for_application(
                "Which locations would you prefer to relocate to?", root=root
            )["approved"])

    def test_restricted_conditional_detail_stays_unavailable_and_unapproved(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            parent = q.save_answer(
                "work_authorization.other_restrictions", True, root=root, confirm=True
            )
            self.assertTrue(parent["ok"], parent)
            detail = q.save_answer(
                "work_authorization.other_restrictions_details",
                "Fixture restriction detail", root=root, confirm=True,
            )
            self.assertTrue(detail["ok"], detail)
            self.assertEqual(detail["status"], "restricted")
            approved_detail = q.approve_answer(
                "work_authorization.other_restrictions_details", root=root
            )
            self.assertTrue(approved_detail["ok"], approved_detail)
            q.save_answer(
                "work_authorization.other_restrictions", False, root=root, confirm=True
            )
            state = q.get_question_state(
                "work_authorization.other_restrictions_details", root=root
            )
            self.assertEqual(state["status"], q.STATE_CONDITIONALLY_UNAVAILABLE)
            self.assertFalse(state["approved"])
            self.assertFalse(state["reusable"])
            q.save_answer(
                "work_authorization.other_restrictions", True, root=root, confirm=True
            )
            restored = q.get_question_state(
                "work_authorization.other_restrictions_details", root=root
            )
            self.assertEqual(restored["status"], q.STATE_REQUIRES_CONFIRMATION)
            self.assertFalse(restored["approved"])
            reapproved = q.approve_answer(
                "work_authorization.other_restrictions_details", root=root
            )
            self.assertTrue(reapproved["ok"], reapproved)


class ExplicitConfirmationAndApiTests(unittest.TestCase):
    def test_restricted_saves_require_explicit_confirmation_and_non_sensitive_do_not(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            for qid, value in (
                ("demographics.gender", "prefer_not_to_answer"),
                ("work_authorization.legally_authorized", True),
                ("compensation.hourly_rate", 55),
            ):
                self.assertFalse(banks.count(root=root))
                rejected = q.save_answer(qid, value, root=root)
                self.assertFalse(rejected["ok"], qid)
                self.assertEqual(rejected["code"], "explicit_confirmation_required")
                self.assertEqual(banks.count(root=root), 0)
                saved = q.save_answer(qid, value, root=root, confirmed=True)
                self.assertTrue(saved["ok"], (qid, saved))
                self.assertEqual(saved["status"], "restricted")
                self.assertFalse(saved["state"]["approved"])
                self.assertFalse(banks.answer_for_application(
                    q.get_catalog_question(qid)["question"], root=root
                )["approved"])
                approved = q.approve_answer(qid, root=root)
                self.assertTrue(approved["ok"], approved)
                self.assertEqual(approved["status"], "approved")
                self.assertTrue(approved["approval_fingerprint"])
                self.assertTrue(banks.answer_for_application(
                    q.get_catalog_question(qid)["question"], root=root
                )["approved"])
                q.clear_answer(qid, root=root)

            rejected_update = q.update_answer(
                "demographics.gender", "woman", root=root
            )
            self.assertFalse(rejected_update["ok"])
            self.assertEqual(rejected_update["code"], "explicit_confirmation_required")
            plain = q.save_answer("personal.preferred_name", "Sam", root=root)
            self.assertTrue(plain["ok"], plain)
            self.assertEqual(plain["status"], "needs_review")

            conflicting = q.save_answer(
                "demographics.gender", "prefer_not_to_answer",
                root=root, confirm=True, confirmed=False,
            )
            self.assertFalse(conflicting["ok"])
            self.assertEqual(conflicting["code"], "invalid_confirmation")
            invalid_type = q.save_answer(
                "demographics.gender", "prefer_not_to_answer",
                root=root, confirm="yes",
            )
            self.assertFalse(invalid_type["ok"])
            self.assertEqual(invalid_type["code"], "invalid_confirmation")

    def test_api_rejects_unconfirmed_unsupported_and_application_scoped_payloads(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            status, rejected = ui.dispatch(
                "POST", "/api/questionnaire/answers",
                {"question_id": "work_authorization.legally_authorized", "value": True},
                root=root,
            )
            self.assertEqual(status, 400)
            self.assertEqual(rejected["code"], "explicit_confirmation_required")
            status, saved = ui.dispatch(
                "POST", "/api/questionnaire/answers",
                {"question_id": "work_authorization.legally_authorized", "value": True,
                 "explicit_confirmation": True},
                root=root,
            )
            self.assertEqual(status, 200, saved)
            self.assertEqual(saved["status"], "restricted")
            status, rejected_update = ui.dispatch(
                "PUT", "/api/questionnaire/answers",
                {"question_id": "work_authorization.legally_authorized", "value": False},
                root=root,
            )
            self.assertEqual(status, 400)
            self.assertEqual(rejected_update["code"], "explicit_confirmation_required")

            for method, path, payload in (
                ("POST", "/api/questionnaire/answers",
                 {"question_id": "personal.preferred_name", "value": "Sam", "extra": 1}),
                ("POST", "/api/questionnaire/answers/approve",
                 {"question_id": "personal.preferred_name", "extra": 1}),
                ("POST", "/api/answers",
                 {"question": "Fixture question?", "answer": "Fixture", "extra": 1}),
                ("PUT", "/api/answers",
                 {"question": "Fixture question?", "answer": "Fixture", "extra": 1}),
            ):
                status, response = ui.dispatch(method, path, payload, root=root)
                self.assertEqual(status, 400, (path, response))
                self.assertEqual(response["code"], "unsupported_fields")

            for payload in (
                {"question": "Fixture app question?", "answer": "Yes", "scope": "application"},
                {"question": "Fixture app question?", "answer": "Yes",
                 "metadata": {"scope": "application"}},
            ):
                status, response = ui.dispatch("POST", "/api/answers", payload, root=root)
                self.assertEqual(status, 400, response)
                self.assertEqual(response["code"], "application_specific_not_global")
            self.assertEqual(banks.count(root=root), 1)

            status, bad_flag = ui.dispatch(
                "POST", "/api/questionnaire/answers",
                {"question_id": "demographics.gender", "value": "prefer_not_to_answer",
                 "confirm": "yes"},
                root=root,
            )
            self.assertEqual(status, 400)
            self.assertEqual(bad_flag["code"], "invalid_confirmation")

    def test_malformed_progress_warning_is_returned_by_save(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            progress_path = profile_paths.questionnaire_progress_path(root)
            progress_path.write_text("{bad", encoding="utf-8")
            before = progress_path.read_bytes()
            saved = q.save_answer("personal.preferred_name", "Sam", root=root)
            self.assertTrue(saved["ok"], saved)
            self.assertTrue(saved["warnings"])
            self.assertIn("progress", saved["warnings"][0])
            self.assertEqual(progress_path.read_bytes(), before)


class StructuredSourceMappingTests(unittest.TestCase):
    def test_structured_profile_lists_do_not_masquerade_as_typed_answers(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            for qid, expected_type in (
                ("education.highest_level", "single_choice"),
                ("experience.total_professional_experience", "numeric"),
                ("experience.leadership_experience", "boolean"),
            ):
                state = q.get_question_state(qid, root=root)
                self.assertEqual(state["status"], q.STATE_NOT_ANSWERED, qid)
                self.assertFalse(state["source_mapping_supported"], qid)
                self.assertIn("structured list data", state["source_mapping_error"], qid)
                self.assertIn(expected_type, state["source_mapping_error"], qid)
                self.assertEqual(state["display_value"], "", qid)
            degree = q.get_question_state("education.degree", root=root)
            self.assertEqual(degree["status"], q.STATE_FROM_PROFILE)
            self.assertIn("B.S. Mechanical Engineering", degree["display_value"])
            snapshot = q.questionnaire_snapshot(root=root)
            self.assertTrue(any("structured list data" in warning
                                for warning in snapshot["warnings"]))
            self.assertEqual(banks.count(root=root), 0)


class ConcurrencyRemediationTests(unittest.TestCase):
    def test_concurrent_answer_bank_writes_do_not_lose_updates(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            total = 20
            barrier = threading.Barrier(total)
            results = [None] * total

            def add_one(index):
                barrier.wait()
                results[index] = banks.add_question(
                    f"Fixture concurrent question {index}?",
                    f"Fixture answer {index}",
                    root=root,
                )

            threads = [threading.Thread(target=add_one, args=(index,))
                       for index in range(total)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=30)
                self.assertFalse(thread.is_alive())
            self.assertTrue(all(item and item["ok"] for item in results), results)
            self.assertEqual(banks.count(root=root), total)

            same_total = 12
            same_barrier = threading.Barrier(same_total)
            updates = [None] * same_total

            def update_same(index):
                same_barrier.wait()
                updates[index] = banks.update_answer(
                    "Fixture concurrent question 0?", f"Updated {index}", root=root
                )

            threads = [threading.Thread(target=update_same, args=(index,))
                       for index in range(same_total)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=30)
                self.assertFalse(thread.is_alive())
            self.assertTrue(all(item and item["ok"] for item in updates), updates)
            stored = json.loads(profile_paths.answers_path(root).read_text(encoding="utf-8"))
            self.assertEqual(stored["version"], 1)
            self.assertTrue(stored["answers"]["Fixture concurrent question 0?"]
                            .startswith("Updated "))
            self.assertEqual(len(stored["answers"]), total)

    def test_concurrent_catalog_saves_preferences_and_profile_updates(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            saves = {
                "personal.preferred_name": "Sam",
                "availability.shift_work_willingness": "yes",
                "other.references_available": True,
                "other.driver_license": True,
                "preferences.work_schedule": ["standard_business_hours"],
                "preferences.travel_willingness": "limited",
            }
            items = list(saves.items())
            barrier = threading.Barrier(len(items))
            results = {}

            def save_item(item):
                qid, value = item
                barrier.wait()
                results[qid] = q.save_answer(qid, value, root=root)

            threads = [threading.Thread(target=save_item, args=(item,))
                       for item in items]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=30)
                self.assertFalse(thread.is_alive())
            for qid, result in results.items():
                self.assertTrue(result["ok"], (qid, result))
            self.assertEqual(banks.count(root=root), len(saves))

            patches = [
                {"relocation": True},
                {"salary_floor": 90000},
                {"target_titles": ["Fixture Engineer"]},
                {"locations": ["Detroit, MI"]},
                {"work_modes": ["remote"]},
                {"notice_period": "2 weeks"},
            ]
            patch_barrier = threading.Barrier(len(patches))
            pref_results = [None] * len(patches)

            def apply_patch(index):
                patch_barrier.wait()
                pref_results[index] = prefs.update_preferences(patches[index], root=root)

            threads = [threading.Thread(target=apply_patch, args=(index,))
                       for index in range(len(patches))]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=30)
                self.assertFalse(thread.is_alive())
            self.assertTrue(all(item and item["ok"] for item in pref_results), pref_results)
            final_prefs = prefs.load_preferences(root)
            self.assertTrue(final_prefs["relocation"])
            self.assertEqual(final_prefs["salary_floor"], 90000)
            self.assertEqual(final_prefs["target_titles"], ["Fixture Engineer"])
            self.assertEqual(final_prefs["locations"], ["Detroit, MI"])
            self.assertEqual(final_prefs["work_modes"], ["remote"])
            self.assertEqual(final_prefs["notice_period"], "2 weeks")

            fields = [
                ("legal_name", "Fixture Legal Name"),
                ("email", "fixture2@example.test"),
                ("phone", "555-010-0101"),
                ("location", "Chicago, IL"),
                ("linkedin", "fixture-linkedin"),
            ]
            profile_barrier = threading.Barrier(len(fields))
            profile_results = [None] * len(fields)

            def update_identity(index):
                field, value = fields[index]
                profile_barrier.wait()

                def mutate(profile):
                    profile.setdefault("identity", {})[field] = value
                    return profile

                profile_results[index] = profile_service.update_profile(mutate, root=root)

            threads = [threading.Thread(target=update_identity, args=(index,))
                       for index in range(len(fields))]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=30)
                self.assertFalse(thread.is_alive())
            self.assertTrue(all(item and item["ok"] for item in profile_results),
                            profile_results)
            identity = profile_service.read_profile(root)["profile"]["identity"]
            for field, value in fields:
                self.assertEqual(identity[field], value, field)

    def test_file_lock_timeout_is_bounded(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            target = Path(temp_dir) / "runtime" / "fixture.locktarget"
            acquired = threading.Event()
            release = threading.Event()

            def hold():
                with storage.file_lock(target):
                    acquired.set()
                    release.wait(timeout=2)

            holder = threading.Thread(target=hold)
            holder.start()
            self.assertTrue(acquired.wait(timeout=2))
            try:
                with self.assertRaises(storage.LockTimeoutError):
                    with storage.file_lock(target, timeout=0.05):
                        pass
            finally:
                release.set()
                holder.join(timeout=3)

    def test_cross_process_answer_bank_writes_preserve_all_entries(self):
        script = (
            "import sys, time\n"
            "from pathlib import Path\n"
            "sys.path[:0] = sys.argv[1:4]\n"
            "from services import answer_bank_service as banks\n"
            "root = sys.argv[4]\n"
            "index = sys.argv[5]\n"
            "marker = Path(sys.argv[6])\n"
            "while not marker.exists():\n"
            "    time.sleep(0.01)\n"
            "result = banks.add_question(f'Fixture process question {index}?', "
            "f'Fixture process answer {index}', root=root)\n"
            "if not result.get('ok'):\n"
            "    raise SystemExit(result)\n"
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            marker = Path(temp_dir) / "go.marker"
            env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
            processes = [
                subprocess.Popen(
                    [
                        sys.executable, "-B", "-c", script,
                        str(ROOT / "scripts"), str(ROOT / "scripts" / "runtime"),
                        str(ROOT / "scripts" / "services"), str(root),
                        str(index), str(marker),
                    ],
                    env=env,
                )
                for index in range(3)
            ]
            try:
                time.sleep(0.1)
                marker.write_text("go", encoding="utf-8")
                for process in processes:
                    self.assertEqual(process.wait(timeout=20), 0)
            finally:
                for process in processes:
                    if process.poll() is None:
                        process.kill()
                        process.wait(timeout=10)
            self.assertEqual(banks.count(root=root), 3)


class ExplicitFailureSafetyTests(unittest.TestCase):
    def test_full_commit_sequence_end_to_end(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir, preferences={"salary_floor": 90000})
            saved = q.save_answer("compensation.hourly_rate", 55, root=root, confirm=True)
            self.assertTrue(saved["ok"], saved)
            key = saved["entry"]["question"]
            updated = banks.update_answer(
                key, "60", root=root,
                metadata={
                    "question_id": "compensation.hourly_rate",
                    "category": "compensation",
                    "answer_type": "numeric",
                    "sensitivity": "none",
                    "reuse_policy": "reusable_after_approval",
                    "explicit_confirmation_required": False,
                    "source": "onboarding",
                    "scope": "global",
                    "catalog_version": "1.0.0",
                    "structured_value": 60,
                },
            )
            self.assertTrue(updated["ok"], updated)
            self.assertEqual(updated["status"], "restricted")
            approved = banks.approve_answer(key, root=root)
            self.assertTrue(approved["ok"], approved)
            self.assertEqual(approved["status"], "approved")
            self.assertEqual(banks.list_answers(root=root)[0]["sensitivity"],
                             "compensation")
            self.assertEqual(prefs.load_preferences(root)["salary_floor"], 90000)


if __name__ == "__main__":
    unittest.main()
