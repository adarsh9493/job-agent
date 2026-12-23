"""Synthetic tests for Phase 2 guided questionnaire and Answer Bank services."""
from __future__ import annotations

import copy
import json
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
    question_catalog_service as catalog,
    questionnaire_service as q,
    ui_api_service as ui,
)


def synthetic_profile() -> dict:
    return {
        "schema_version": 1,
        "identity": {
            "legal_name": "Fixture User",
            "email": "fixture@example.test",
            "phone": "555-010-0100",
            "location": "Detroit, MI",
        },
        "work_authorization": {"status": "US citizen", "sponsorship_now": False},
        "preferences": {},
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


def make_root(temp_dir: str, *, profile: dict | None = None,
              preferences: dict | None = None) -> Path:
    root = Path(temp_dir) / "profile"
    profile_service.initialize_profile(root)
    data = synthetic_profile() if profile is None else copy.deepcopy(profile)
    if preferences is not None:
        data["preferences"] = copy.deepcopy(preferences)
    saved = profile_service.save_profile(data, root=root)
    assert saved["ok"], saved
    banks.initialize(root=root)
    prefs.initialize_preferences(root=root)
    return root


class QuestionnaireRetrievalTests(unittest.TestCase):
    def test_categories_grouped_onboarding_and_deterministic_order(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            categories = q.list_categories()
            self.assertEqual(len(categories), 9)
            self.assertEqual([item["id"] for item in categories], [
                "personal_contact",
                "employment_preferences",
                "work_authorization",
                "education_professional",
                "compensation",
                "availability_relocation",
                "employment_conflicts",
                "voluntary_demographics",
                "other_common",
            ])
            self.assertTrue(all(item["question_count"] > 0 for item in categories))

            grouped = q.grouped_questions(root, onboarding_only=True)
            self.assertEqual(len(grouped), 9)
            ids = [item["id"] for item in grouped]
            self.assertEqual(ids, [item["id"] for item in categories])
            all_questions = [question for group in grouped for question in group["questions"]]
            self.assertGreater(len(all_questions), 35)
            self.assertTrue(all(question["onboarding_suitable"] is True for question in all_questions))
            self.assertNotIn(
                "employment.previous_employment_with_employer",
                [question["id"] for question in all_questions],
            )
            self.assertNotIn(
                "other.how_heard",
                [question["id"] for question in all_questions],
            )
            self.assertTrue(all("state" in question for question in all_questions))

            onboarding = q.onboarding_questions(root)
            self.assertEqual(
                [question["id"] for group in onboarding for question in group["questions"]],
                [question["id"] for group in q.grouped_questions(
                    root, onboarding_only=True, apply_conditions=True) for question in group["questions"]],
            )
            self.assertLessEqual(len(onboarding), len(grouped))
            personal = q.category_questions("personal_contact", root=root)
            self.assertEqual(
                [item["id"] for item in personal],
                ["personal.legal_name", "personal.preferred_name", "personal.email",
                 "personal.phone", "personal.current_location",
                 "personal.preferred_contact_method"],
            )
            self.assertEqual(
                [item["id"] for item in q.category_questions("personal_contact", root=root)],
                [item["id"] for item in personal],
            )
            with self.assertRaises(q.QuestionnaireError):
                q.category_questions("not_a_category", root=root)

            question = q.get_question("personal.preferred_name", root=root)
            self.assertEqual(question["id"], "personal.preferred_name")
            self.assertEqual(question["state"]["status"], q.STATE_NOT_ANSWERED)
            raw_question = q.get_question("personal.preferred_name", root=root,
                                          include_state=False)
            self.assertNotIn("state", raw_question)
            self.assertEqual(
                q.get_catalog_question("personal.preferred_name")["question"],
                "What name would you prefer to be called?",
            )
            self.assertIsNone(q.get_question("does.not.exist", root=root))
            self.assertIsNone(q.get_question_state("does.not.exist", root=root))

    def test_conditional_questions_only_appear_when_conditions_are_satisfied(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir, preferences={"relocation": True})
            # Relocation locations are conditional on relocation willingness=True from preferences.
            grouped = q.onboarding_questions(root)
            question_ids = [item["id"] for group in grouped for item in group["questions"]]
            self.assertIn("availability.relocation_locations", question_ids)
            state = q.get_question_state("availability.relocation_locations", root=root)
            self.assertTrue(state["available"])

            # Changing the authoritative preference immediately hides the conditional question.
            prefs.update_preferences({"relocation": False}, root=root)
            question_ids = [
                item["id"] for group in q.onboarding_questions(root)
                for item in group["questions"]
            ]
            self.assertNotIn("availability.relocation_locations", question_ids)
            self.assertFalse(
                q.get_question_state("availability.relocation_locations", root=root)["available"]
            )

            # Conditional question cannot be saved before its prerequisite is satisfied.
            blocked = q.save_answer("other.how_heard_details", "Fixture source", root=root)
            self.assertFalse(blocked["ok"])
            self.assertEqual(blocked["code"], "conditional_not_satisfied")
            self.assertEqual(banks.count(root=root), 0)
            saved = q.save_answer("other.how_heard", "other", root=root, confirm=True)
            self.assertTrue(saved["ok"], saved)
            details = q.get_question_state("other.how_heard_details", root=root)
            self.assertTrue(details["available"])
            all_grouped = q.grouped_questions(root, apply_conditions=True)
            all_ids = [item["id"] for group in all_grouped for item in group["questions"]]
            self.assertIn("other.how_heard_details", all_ids)

            # Legal conditional detail requires explicit restriction and appears after prerequisite.
            saved_restriction = q.save_answer(
                "work_authorization.other_restrictions", True, root=root, confirm=True
            )
            self.assertTrue(saved_restriction["ok"], saved_restriction)
            self.assertEqual(saved_restriction["status"], "restricted")
            restriction_detail = q.get_question_state(
                "work_authorization.other_restrictions_details", root=root
            )
            self.assertTrue(restriction_detail["available"])
            self.assertEqual(restriction_detail["sensitivity"], "work_authorization")

    def test_validate_answer_types_and_choices(self):
        self.assertTrue(q.validate_answer_value("personal.email", "person@example.test")["valid"])
        self.assertFalse(q.validate_answer_value("personal.email", "")["valid"])
        self.assertEqual(
            q.validate_answer_value("work_authorization.legally_authorized", "yes"),
            {"valid": True, "errors": [], "answer": "Yes", "value": True},
        )
        self.assertEqual(
            q.validate_answer_value("work_authorization.legally_authorized", False)["answer"],
            "No",
        )
        self.assertFalse(
            q.validate_answer_value("work_authorization.legally_authorized", "maybe")["valid"]
        )
        self.assertEqual(
            q.validate_answer_value("personal.preferred_contact_method", "email"),
            {"valid": True, "errors": [], "answer": "Email", "value": "email"},
        )
        self.assertEqual(
            q.validate_answer_value("personal.preferred_contact_method", "Email")["value"],
            "email",
        )
        self.assertFalse(
            q.validate_answer_value("personal.preferred_contact_method", "pigeon")["valid"]
        )
        multi = q.validate_answer_value("demographics.race", ["white", "asian"])
        self.assertTrue(multi["valid"], multi)
        self.assertEqual(multi["value"], ["asian", "white"])
        self.assertEqual(multi["answer"], "Asian, White")
        self.assertFalse(q.validate_answer_value("demographics.race", ["not_a_race"])["valid"])
        self.assertFalse(q.validate_answer_value("demographics.race", [])["valid"])
        self.assertEqual(
            q.validate_answer_value("compensation.hourly_rate", 55.5)["answer"], "55.5"
        )
        self.assertFalse(q.validate_answer_value("compensation.hourly_rate", "abc")["valid"])
        self.assertEqual(
            q.validate_answer_value("availability.start_date", "2026-01-15")["value"],
            "2026-01-15",
        )
        self.assertFalse(q.validate_answer_value("availability.start_date", "01/15/2026")["valid"])
        salary_range = q.validate_answer_value("compensation.salary_range", {"min": 100000, "max": 120000})
        self.assertTrue(salary_range["valid"], salary_range)
        self.assertEqual(salary_range["value"], {"min": 100000, "max": 120000})
        self.assertEqual(salary_range["answer"], "100000 - 120000")
        self.assertTrue(q.validate_answer_value("compensation.salary_range",
                                                "100000 to 120000")["valid"])
        self.assertFalse(q.validate_answer_value("compensation.salary_range",
                                                 {"min": 120000, "max": 100000})["valid"])
        self.assertFalse(q.validate_answer_value("does.not.exist", "x")["valid"])


class QuestionnaireAnswerPersistenceTests(unittest.TestCase):
    def test_save_update_clear_and_metadata_roundtrip(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            saved = q.save_answer("personal.preferred_name", "Sam", root=root)
            self.assertTrue(saved["ok"], saved)
            self.assertEqual(saved["status"], "needs_review")
            self.assertEqual(saved["state"]["status"], q.STATE_NEEDS_REVIEW)
            self.assertEqual(saved["entry"]["question_id"], "personal.preferred_name")
            self.assertEqual(saved["entry"]["source"], "onboarding")
            self.assertEqual(saved["entry"]["structured_value"], "Sam")
            self.assertEqual(banks.count(root=root), 1)

            # Updating an existing answer uses update_answer semantics and resets approval.
            approved = q.approve_answer("personal.preferred_name", root=root)
            self.assertTrue(approved["ok"], approved)
            self.assertEqual(approved["state"]["status"], q.STATE_APPROVED)
            updated = q.update_answer("personal.preferred_name", "Samuel", root=root)
            self.assertTrue(updated["ok"], updated)
            self.assertEqual(updated["status"], "needs_review")
            self.assertFalse(updated["state"]["approved"])
            self.assertEqual(updated["entry"]["answer"], "Samuel")
            self.assertEqual(updated["entry"]["question_id"], "personal.preferred_name")
            self.assertEqual(banks.count(root=root), 1)

            # Invalid updates fail without changing the stored answer.
            before = profile_paths.answers_path(root).read_bytes()
            invalid = q.update_answer("personal.preferred_name", "", root=root)
            self.assertFalse(invalid["ok"])
            self.assertEqual(invalid["code"], "invalid_value")
            self.assertEqual(profile_paths.answers_path(root).read_bytes(), before)

            cleared = q.clear_answer("personal.preferred_name", root=root)
            self.assertTrue(cleared["ok"], cleared)
            self.assertTrue(cleared["cleared"])
            self.assertEqual(cleared["state"]["status"], q.STATE_NOT_ANSWERED)
            self.assertEqual(banks.count(root=root), 0)
            again = q.clear_answer("personal.preferred_name", root=root)
            self.assertTrue(again["ok"])
            self.assertFalse(again["cleared"])

    def test_typed_catalog_answers_are_validated_and_stored(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            legal = q.save_answer(
                "work_authorization.legally_authorized", True, root=root, confirm=True
            )
            self.assertTrue(legal["ok"], legal)
            self.assertEqual(legal["status"], "restricted")
            self.assertEqual(legal["state"]["status"], q.STATE_REQUIRES_CONFIRMATION)
            self.assertEqual(legal["entry"]["structured_value"], True)
            self.assertEqual(legal["entry"]["answer"], "Yes")
            self.assertTrue(legal["entry"].get("confirmed_at"))

            demographics = q.save_answer(
                "demographics.race", ["asian", "white"], root=root, confirm=True
            )
            self.assertTrue(demographics["ok"], demographics)
            self.assertEqual(demographics["status"], "restricted")
            self.assertEqual(demographics["entry"]["structured_value"], ["asian", "white"])
            self.assertEqual(demographics["entry"]["answer"], "Asian, White")

            numeric = q.save_answer("compensation.hourly_rate", 60, root=root, confirm=True)
            self.assertTrue(numeric["ok"], numeric)
            self.assertEqual(numeric["entry"]["structured_value"], 60)
            self.assertEqual(numeric["entry"]["answer"], "60")
            self.assertEqual(numeric["status"], "restricted")

            invalid = q.save_answer("financial.nonexistent", 1, root=root)
            self.assertFalse(invalid["ok"])
            self.assertEqual(invalid["code"], "unknown_question")
            invalid_choice = q.save_answer(
                "availability.shift_work_willingness", "always", root=root
            )
            self.assertFalse(invalid_choice["ok"])
            self.assertEqual(invalid_choice["code"], "invalid_value")

    def test_skip_partial_progress_persistence_and_returning_to_skipped(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            saved = q.save_answer("personal.preferred_name", "Sam", root=root)
            self.assertTrue(saved["ok"])
            skipped = q.skip_question("availability.shift_work_willingness", root=root)
            self.assertTrue(skipped["ok"], skipped)
            self.assertEqual(skipped["state"]["status"], q.STATE_SKIPPED)
            self.assertTrue(skipped["state"]["skipped"])
            self.assertFalse(skipped["state"]["answered"])
            # Skipping does not fabricate an Answer Bank answer.
            self.assertEqual(banks.count(root=root), 1)
            self.assertTrue(profile_paths.questionnaire_progress_path(root).is_file())

            progress = q.progress(root=root)
            self.assertEqual(progress["skipped"], 1)
            self.assertEqual(progress["answered_needs_review"], 1)
            self.assertEqual(progress["total"], 45)
            skipped_state = q.get_question_state(
                "availability.shift_work_willingness", root=root
            )
            self.assertEqual(skipped_state["status"], q.STATE_SKIPPED)
            # Every call reloads persisted JSON, exercising restart-style restoration.
            again = q.progress(root=root)
            self.assertEqual(again["counts"][q.STATE_SKIPPED], 1)
            self.assertEqual(again["counts"][q.STATE_NEEDS_REVIEW], 1)

            # Returning via unskip leaves it unanswered; returning via save answers it.
            unskipped = q.unskip_question("availability.shift_work_willingness", root=root)
            self.assertTrue(unskipped["ok"])
            self.assertEqual(unskipped["state"]["status"], q.STATE_NOT_ANSWERED)
            self.assertEqual(q.progress(root=root)["skipped"], 0)
            q.skip_question("availability.shift_work_willingness", root=root)
            answered = q.save_answer("availability.shift_work_willingness", "yes", root=root)
            self.assertTrue(answered["ok"], answered)
            self.assertEqual(answered["state"]["status"], q.STATE_NEEDS_REVIEW)
            self.assertFalse(answered["state"]["skipped"])
            self.assertEqual(q.progress(root=root)["skipped"], 0)

            # Skipping an already-answered question is rejected rather than losing data.
            refused = q.skip_question("availability.shift_work_willingness", root=root)
            self.assertFalse(refused["ok"])
            self.assertEqual(refused["code"], "already_answered")

    def test_duplicate_canonical_question_entries_are_prevented_and_aliases_linked(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(Path(temp_dir) / "canonical")
            first = q.save_answer("personal.preferred_name", "Sam", root=root)
            self.assertTrue(first["ok"])
            second = q.save_answer("personal.preferred_name", "Sam", root=root)
            self.assertTrue(second["ok"])
            self.assertTrue(second["unchanged"])
            self.assertEqual(banks.count(root=root), 1)
            self.assertEqual(second["entry"]["question"], "What name would you prefer to be called?")

        with tempfile.TemporaryDirectory() as temp_dir:
            # Existing manual Answer Bank entry using a catalog alias is linked, not duplicated.
            root = make_root(Path(temp_dir) / "alias")
            banks.add_question("Preferred name", "Alex", root=root)
            self.assertEqual(banks.count(root=root), 1)
            linked = q.save_answer("personal.preferred_name", "Alex", root=root)
            self.assertTrue(linked["ok"], linked)
            self.assertEqual(banks.count(root=root), 1)
            entry = banks.list_answers(root=root)[0]
            self.assertEqual(entry["question"], "Preferred name")
            self.assertEqual(entry["question_id"], "personal.preferred_name")
            self.assertEqual(entry["source"], "onboarding")
            self.assertEqual(entry["answer"], "Alex")

        with tempfile.TemporaryDirectory() as temp_dir:
            # Manual entry using the canonical question text is linked in place too.
            root = make_root(Path(temp_dir) / "canonical-text")
            banks.add_question("What name would you prefer to be called?", "Jordan", root=root)
            self.assertEqual(banks.count(root=root), 1)
            linked2 = q.save_answer("personal.preferred_name", "Jordan", root=root)
            self.assertTrue(linked2["ok"])
            self.assertEqual(banks.count(root=root), 1)
            stored = banks.list_answers(root=root)[0]
            self.assertEqual(stored["question_id"], "personal.preferred_name")

    def test_profile_and_preferences_source_of_truth_boundaries(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir, preferences={
                "work_modes": ["remote", "hybrid"],
                "locations": ["Detroit, MI"],
                "relocation": True,
                "notice_period": "2 weeks",
                "start_date": "2026-02-01",
                "salary_floor": 90000,
            })
            email = q.get_question_state("personal.email", root=root)
            self.assertEqual(email["status"], q.STATE_FROM_PROFILE)
            self.assertTrue(email["from_source_of_truth"])
            self.assertEqual(email["origin"], "profile")
            self.assertEqual(email["source"], "profile")
            self.assertEqual(email["authoritative_source"], "identity.email")
            self.assertEqual(email["display_value"], "fixture@example.test")

            work_mode = q.get_question_state("preferences.work_mode", root=root)
            self.assertEqual(work_mode["status"], q.STATE_FROM_PROFILE)
            self.assertEqual(work_mode["origin"], "preferences")
            self.assertEqual(work_mode["source"], "preferences")
            self.assertEqual(work_mode["value"], ["remote", "hybrid"])
            self.assertEqual(work_mode["authoritative_source"], "preferences.work_modes")

            education = q.get_question_state("education.highest_level", root=root)
            self.assertEqual(education["status"], q.STATE_NOT_ANSWERED)
            self.assertFalse(education["source_mapping_supported"])
            self.assertIn("cannot populate single_choice", education["source_mapping_error"])
            self.assertEqual(education["display_value"], "")
            degree = q.get_question_state("education.degree", root=root)
            self.assertEqual(degree["status"], q.STATE_FROM_PROFILE)
            self.assertEqual(degree["origin"], "profile")
            self.assertEqual(degree["authoritative_source"], "education")
            self.assertIn("B.S. Mechanical Engineering", degree["display_value"])

            # Profile presence does not auto-populate legal/immigration/demographic answers.
            self.assertEqual(banks.count(root=root), 0)
            for restricted_id in (
                "work_authorization.legally_authorized",
                "work_authorization.sponsorship_required_now",
                "demographics.race",
                "demographics.gender",
            ):
                state = q.get_question_state(restricted_id, root=root)
                self.assertEqual(state["status"], q.STATE_NOT_ANSWERED, restricted_id)
                self.assertFalse(state["from_source_of_truth"], restricted_id)
            self.assertEqual(banks.count(root=root), 0)

            # Editing a profile-backed identity question updates profile.json, no bank duplicate.
            saved = q.save_answer("personal.email", "updated@example.test", root=root)
            self.assertTrue(saved["ok"], saved)
            self.assertEqual(saved["origin"], "profile")
            self.assertEqual(banks.count(root=root), 0)
            profile = profile_service.read_profile(root)["profile"]
            self.assertEqual(profile["identity"]["email"], "updated@example.test")
            self.assertEqual(profile["identity"]["phone"], "555-010-0100")

            # Editing preference-backed questions updates preferences, not Answer Bank.
            saved_mode = q.save_answer("preferences.work_mode", ["onsite"], root=root)
            self.assertTrue(saved_mode["ok"], saved_mode)
            self.assertEqual(saved_mode["origin"], "preferences")
            self.assertEqual(banks.count(root=root), 0)
            stored_prefs = prefs.load_preferences(root)
            self.assertEqual(stored_prefs["work_modes"], ["onsite"])
            self.assertEqual(stored_prefs["locations"], ["Detroit, MI"])

            saved_relocation = q.save_answer(
                "availability.relocation_willingness", False, root=root
            )
            self.assertTrue(saved_relocation["ok"], saved_relocation)
            self.assertFalse(prefs.load_preferences(root)["relocation"])
            self.assertEqual(banks.count(root=root), 0)

            # Structured profile sections remain authoritative and are not overwritten.
            before_education = profile_service.read_profile(root)["profile"]["education"]
            rejected = q.save_answer("education.highest_level", "master", root=root)
            self.assertFalse(rejected["ok"])
            self.assertEqual(rejected["code"], "source_of_truth_requires_profile_edit")
            self.assertEqual(profile_service.read_profile(root)["profile"]["education"],
                             before_education)
            self.assertEqual(banks.count(root=root), 0)

            # Explicit clear on a simple profile-backed field updates authoritative source.
            cleared = q.clear_answer("personal.current_location", root=root)
            self.assertTrue(cleared["ok"], cleared)
            self.assertEqual(profile_service.read_profile(root)["profile"]["identity"]["location"], "")
            self.assertEqual(cleared["state"]["status"], q.STATE_NOT_ANSWERED)

    def test_sensitive_demographic_legal_and_application_scope_enforcement(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            for question_id in ("demographics.race", "demographics.gender",
                                "demographics.disability_status",
                                "demographics.veteran_status"):
                state = q.get_question_state(question_id, root=root)
                self.assertEqual(state["status"], q.STATE_NOT_ANSWERED)
                self.assertFalse(state["approved"])
                self.assertFalse(state["from_source_of_truth"])

            gender = q.save_answer(
                "demographics.gender", "prefer_not_to_answer", root=root, confirm=True
            )
            self.assertTrue(gender["ok"], gender)
            self.assertEqual(gender["status"], "restricted")
            self.assertEqual(gender["state"]["status"], q.STATE_REQUIRES_CONFIRMATION)
            self.assertTrue(gender["state"]["requires_confirmation"])
            pending = q.answers_requiring_confirmation(root=root)
            self.assertTrue(pending["ok"])
            pending_ids = [item["id"] for item in pending["answers"]]
            self.assertIn("demographics.gender", pending_ids)
            approved_gender = q.approve_answer("demographics.gender", root=root)
            self.assertTrue(approved_gender["ok"], approved_gender)
            self.assertEqual(approved_gender["status"], "approved")
            self.assertTrue(approved_gender["state"]["approved"])
            self.assertTrue(approved_gender["state"]["reusable"])
            self.assertTrue(approved_gender["approval_fingerprint"])
            self.assertTrue(banks.list_answers(root=root, status="approved"))

            legal = q.save_answer(
                "work_authorization.sponsorship_required_now", False, root=root, confirm=True
            )
            self.assertEqual(legal["status"], "restricted")
            approved_legal = q.approve_answer(
                "work_authorization.sponsorship_required_now", root=root
            )
            self.assertTrue(approved_legal["ok"], approved_legal)
            self.assertEqual(approved_legal["status"], "approved")
            self.assertEqual(legal["entry"]["structured_value"], False)

            compensation = q.save_answer("compensation.hourly_rate", 55, root=root, confirm=True)
            self.assertEqual(compensation["status"], "restricted")
            approved_comp = q.approve_answer("compensation.hourly_rate", root=root)
            self.assertTrue(approved_comp["ok"], approved_comp)
            self.assertEqual(approved_comp["status"], "approved")

            # Application-specific scope must never enter the global Answer Bank.
            before = banks.count(root=root)
            app_specific = q.save_answer(
                "other.previous_application", True, root=root, scope="application"
            )
            self.assertFalse(app_specific["ok"])
            self.assertEqual(app_specific["code"], "application_specific_not_global")
            self.assertEqual(banks.count(root=root), before)
            # Source must be onboarding for this service.
            invalid_source = q.save_answer(
                "personal.preferred_name", "Sam", root=root, source="application"
            )
            self.assertFalse(invalid_source["ok"])
            self.assertEqual(invalid_source["code"], "invalid_source")

            pending = q.answers_requiring_confirmation(root=root)
            self.assertTrue(pending["ok"])
            pending_ids = [item["id"] for item in pending["answers"]]
            self.assertNotIn("demographics.gender", pending_ids)
            self.assertNotIn("work_authorization.sponsorship_required_now", pending_ids)
            self.assertNotIn("compensation.hourly_rate", pending_ids)
            skipped_gender = q.skip_question("demographics.disability_status", root=root)
            self.assertTrue(skipped_gender["ok"])
            self.assertEqual(q.get_question_state("demographics.disability_status", root=root)
                             ["status"], q.STATE_SKIPPED)

    def test_review_approval_revocation_and_catalog_alignment(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            q.save_answer("personal.preferred_name", "Sam", root=root)
            q.save_answer("availability.shift_work_willingness", "yes", root=root)
            reviewed = q.review_answers(root=root)
            self.assertTrue(reviewed["ok"])
            self.assertEqual(reviewed["count"], 2)
            personal = next(item for item in reviewed["categories"]
                            if item["id"] == "personal_contact")
            self.assertEqual([item["id"] for item in personal["questions"]],
                             ["personal.preferred_name"])
            filtered = q.review_answers(root=root, category_id="availability_relocation")
            self.assertEqual([item["id"] for item in filtered["answers"]],
                             ["availability.shift_work_willingness"])

            approved = q.approve_answer("personal.preferred_name", root=root)
            self.assertTrue(approved["ok"])
            self.assertEqual(approved["state"]["status"], q.STATE_APPROVED)
            self.assertTrue(q.get_question_state("personal.preferred_name", root=root)["approved"])
            revoked = q.revoke_approval("personal.preferred_name", root=root)
            self.assertTrue(revoked["ok"])
            self.assertEqual(revoked["state"]["status"], q.STATE_NEEDS_REVIEW)
            self.assertFalse(q.get_question_state("personal.preferred_name", root=root)["approved"])

            # Catalog changes make linked answers observable and progress recalculates.
            modified = copy.deepcopy(catalog.load_catalog())
            modified["catalog_version"] = "1.1.0"
            target = next(item for item in modified["questions"]
                          if item["id"] == "personal.preferred_name")
            target["answer_type"] = "boolean"
            stale = q.stale_answers(root=root, catalog=modified)
            self.assertTrue(stale["ok"])
            self.assertEqual(stale["count"], 2)
            stale_item = next(item for item in stale["answers"]
                              if item["question_id"] == "personal.preferred_name")
            self.assertEqual(stale_item["question_id"], "personal.preferred_name")
            self.assertIn("catalog_version_changed", stale_item["reasons"])
            self.assertIn("answer_type_changed", stale_item["reasons"])
            self.assertIn("answer_value_not_valid_for_current_catalog", stale_item["reasons"])
            recalculated = q.progress(root=root, catalog=modified)
            self.assertIsInstance(recalculated["warnings"], list)
            self.assertEqual(recalculated["total"], 45)
            state = q.get_question_state("personal.preferred_name", root=root, catalog=modified)
            self.assertFalse(state["catalog_aligned"])
            removed = copy.deepcopy(catalog.load_catalog())
            removed["questions"] = [
                item for item in removed["questions"]
                if item["id"] != "personal.preferred_name"
            ]
            removed_progress = q.progress(root=root, catalog=removed)
            self.assertEqual(removed_progress["total"], 44)
            removed_stale = q.find_stale_answers(root=root, catalog=removed)
            self.assertEqual(removed_stale["count"], 1)
            removed_preferred = removed_stale["answers"][0]
            self.assertEqual(removed_preferred["question_id"], "personal.preferred_name")
            self.assertIn("question_id_not_in_catalog", removed_preferred["reasons"])

    def test_employment_preference_question_saves_are_independent(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir, preferences={
                "target_titles": ["ADAS Validation Engineer"],
                "employment_types": ["full-time"],
            })
            saved_single = q.save_answer(
                "preferences.full_time_or_contract", "Contract", root=root
            )
            self.assertTrue(saved_single["ok"], saved_single)
            self.assertEqual(saved_single["origin"], "preferences")
            self.assertEqual(saved_single["source_of_truth"],
                             "preferences.employment_type_preference")
            stored = prefs.load_preferences(root)
            self.assertEqual(stored["employment_type_preference"], "contract")
            self.assertEqual(stored["employment_types"], ["full-time"])
            self.assertEqual(stored["target_titles"], ["ADAS Validation Engineer"])
            self.assertEqual(banks.count(root=root), 0)

            single_state = q.get_question_state("preferences.full_time_or_contract", root=root)
            self.assertEqual(single_state["status"], q.STATE_FROM_PROFILE)
            self.assertEqual(single_state["value"], "contract")
            self.assertEqual(single_state["display_value"], "Contract")
            self.assertEqual(single_state["authoritative_source"],
                             "preferences.employment_type_preference")
            list_state = q.get_question_state(
                "preferences.preferred_employment_types", root=root
            )
            self.assertEqual(list_state["value"], ["full_time"])
            self.assertEqual(list_state["display_value"], "Full-time")
            self.assertEqual(list_state["authoritative_source"],
                             "preferences.employment_types")
            # Read normalization never rewrites the stored legacy list.
            self.assertEqual(prefs.load_preferences(root)["employment_types"],
                             ["full-time"])

            saved_list = q.save_answer(
                "preferences.preferred_employment_types",
                ["part_time", "contract"], root=root,
            )
            self.assertTrue(saved_list["ok"], saved_list)
            stored = prefs.load_preferences(root)
            self.assertEqual(stored["employment_types"], ["part_time", "contract"])
            self.assertEqual(stored["employment_type_preference"], "contract")
            self.assertEqual(banks.count(root=root), 0)

            legacy_variant = q.save_answer(
                "preferences.full_time_or_contract", "full time", root=root
            )
            self.assertTrue(legacy_variant["ok"], legacy_variant)
            stored = prefs.load_preferences(root)
            self.assertEqual(stored["employment_type_preference"], "full_time")
            self.assertEqual(stored["employment_types"], ["part_time", "contract"])

            cleared_single = q.clear_answer(
                "preferences.full_time_or_contract", root=root
            )
            self.assertTrue(cleared_single["ok"], cleared_single)
            self.assertTrue(cleared_single["cleared"])
            stored = prefs.load_preferences(root)
            self.assertIsNone(stored.get("employment_type_preference"))
            self.assertEqual(stored["employment_types"], ["part_time", "contract"])
            self.assertEqual(
                q.get_question_state("preferences.full_time_or_contract", root=root)["status"],
                q.STATE_NOT_ANSWERED,
            )

            self.assertTrue(q.save_answer(
                "preferences.full_time_or_contract", "either", root=root
            )["ok"])
            cleared_list = q.clear_answer(
                "preferences.preferred_employment_types", root=root
            )
            self.assertTrue(cleared_list["ok"], cleared_list)
            self.assertTrue(cleared_list["cleared"])
            stored = prefs.load_preferences(root)
            self.assertEqual(stored["employment_types"], [])
            self.assertEqual(stored["employment_type_preference"], "either")

            before = profile_paths.profile_json(root).read_bytes()
            invalid = q.save_answer(
                "preferences.full_time_or_contract", "bogus", root=root
            )
            self.assertFalse(invalid["ok"])
            self.assertEqual(profile_paths.profile_json(root).read_bytes(), before)

    def test_catalog_employment_type_save_and_clear_preserve_custom_and_legacy_values(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir, preferences={
                "target_titles": ["ADAS Validation Engineer"],
                "employment_types": [
                    "full-time", "full_time", "Custom Role", " either ", "Second Custom",
                ],
                "employment_type_preference": "contract",
            })
            saved = q.save_answer(
                "preferences.preferred_employment_types",
                ["full_time", "contract"], root=root,
            )
            self.assertTrue(saved["ok"], saved)
            stored = prefs.load_preferences(root)
            self.assertEqual(stored["employment_types"], [
                "full-time", "Custom Role", " either ", "Second Custom", "contract",
            ])
            self.assertEqual(stored["employment_type_preference"], "contract")
            self.assertEqual(stored["target_titles"], ["ADAS Validation Engineer"])
            validation = prefs.validate_preferences(stored, root=root)
            self.assertTrue(validation["valid"])
            self.assertTrue(any(
                "either" in warning.lower() and "review" in warning.lower()
                for warning in validation["warnings"]
            ))

            cleared = q.clear_answer(
                "preferences.preferred_employment_types", root=root
            )
            self.assertTrue(cleared["ok"], cleared)
            self.assertTrue(cleared["cleared"])
            stored = prefs.load_preferences(root)
            self.assertEqual(stored["employment_types"], [
                "Custom Role", " either ", "Second Custom",
            ])
            self.assertEqual(stored["employment_type_preference"], "contract")
            state = q.get_question_state(
                "preferences.preferred_employment_types", root=root
            )
            self.assertEqual(state["value"],
                             ["Custom Role", "either", "Second Custom"])
            validation = prefs.validate_preferences(stored, root=root)
            self.assertTrue(any(
                "either" in warning.lower() and "review" in warning.lower()
                for warning in validation["warnings"]
            ))

            saved_again = q.save_answer(
                "preferences.preferred_employment_types", ["part_time"], root=root
            )
            self.assertTrue(saved_again["ok"], saved_again)
            stored = prefs.load_preferences(root)
            self.assertEqual(stored["employment_types"], [
                "Custom Role", " either ", "Second Custom", "part_time",
            ])
            self.assertEqual(stored["employment_type_preference"], "contract")
            self.assertEqual(banks.count(root=root), 0)

    def test_employment_preference_normalization_preservation_and_review_warning(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir, preferences={
                "employment_types": ["full-time", " either ", "Freelance"],
                "employment_type_preference": "full time",
                "exclusions": ["manager roles"],
            })
            raw_before = profile_paths.profile_json(root).read_bytes()
            stored = prefs.load_preferences(root)
            self.assertEqual(profile_paths.profile_json(root).read_bytes(), raw_before)
            self.assertEqual(stored["employment_types"],
                             ["full-time", " either ", "Freelance"])
            self.assertEqual(stored["employment_type_preference"], "full time")
            validation = prefs.validate_preferences(stored, root=root)
            self.assertTrue(validation["valid"], validation)
            self.assertTrue(any(
                "either" in warning and "review" in warning
                and "employment_types" in warning
                for warning in validation["warnings"]
            ), validation["warnings"])
            self.assertEqual(
                prefs.normalize_employment_types(stored["employment_types"]),
                ["full_time", "either", "Freelance"],
            )
            for variant in ("full-time", "full time", "full_time", "Full Time"):
                self.assertEqual(prefs.normalize_employment_type(variant), "full_time")
            self.assertEqual(prefs.normalize_employment_type("part-time"), "part_time")
            self.assertEqual(prefs.normalize_employment_type("Custom Role"), "Custom Role")
            for variant in ("full-time", "full time", "full_time"):
                self.assertEqual(
                    prefs.normalize_employment_type_preference(variant), "full_time"
                )
            self.assertEqual(prefs.normalize_employment_type_preference("contract"),
                             "contract")
            self.assertEqual(prefs.normalize_employment_type_preference("either"), "either")
            self.assertIsNone(prefs.normalize_employment_type_preference(None))
            self.assertIsNone(prefs.normalize_employment_type_preference("bogus"))

            # Unrelated update preserves raw legacy values exactly (no silent rewrite/removal).
            updated = prefs.update_preferences({"target_titles": ["ADAS"]}, root=root)
            self.assertTrue(updated["ok"], updated)
            stored = prefs.load_preferences(root)
            self.assertEqual(stored["employment_types"],
                             ["full-time", " either ", "Freelance"])
            self.assertEqual(stored["employment_type_preference"], "full time")
            self.assertEqual(stored["target_titles"], ["ADAS"])

            list_state = q.get_question_state(
                "preferences.preferred_employment_types", root=root
            )
            self.assertEqual(list_state["value"],
                             ["full_time", "either", "Freelance"])
            self.assertIn("Full-time", list_state["display_value"])
            self.assertIn("Freelance", list_state["display_value"])
            single_state = q.get_question_state(
                "preferences.full_time_or_contract", root=root
            )
            self.assertEqual(single_state["value"], "full_time")
            self.assertEqual(single_state["display_value"], "Full-time")
            snapshot = q.questionnaire_snapshot(root=root)
            self.assertTrue(any(
                "either" in warning and "employment_types" in warning
                for warning in snapshot["warnings"]
            ))

            # Updating the list keeps legacy raw tokens intact.
            updated_list = prefs.update_preferences({
                "employment_types": ["full-time", "either", "Custom Role"],
            }, root=root)
            self.assertTrue(updated_list["ok"], updated_list)
            stored = prefs.load_preferences(root)
            self.assertEqual(stored["employment_types"],
                             ["full-time", "either", "Custom Role"])
            self.assertEqual(stored["employment_type_preference"], "full time")

            before = profile_paths.profile_json(root).read_bytes()
            invalid = prefs.update_preferences(
                {"employment_type_preference": "bogus"}, root=root
            )
            self.assertFalse(invalid["ok"])
            self.assertTrue(invalid["errors"])
            self.assertEqual(profile_paths.profile_json(root).read_bytes(), before)

            explicit = prefs.update_preferences(
                {"employment_type_preference": "full-time"}, root=root
            )
            self.assertTrue(explicit["ok"], explicit)
            stored = prefs.load_preferences(root)
            self.assertEqual(stored["employment_type_preference"], "full_time")
            self.assertEqual(stored["employment_types"],
                             ["full-time", "either", "Custom Role"])


class QuestionnaireMalformedStateAndApiTests(unittest.TestCase):
    def test_malformed_profile_answer_bank_and_progress_files_fail_safely(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            profile_path = profile_paths.profile_json(root)
            original_profile = profile_path.read_bytes()
            profile_path.write_text("{bad", encoding="utf-8")
            questionnaire = q.get_questionnaire(root=root)
            self.assertTrue(questionnaire["ok"])
            self.assertTrue(any("profile.json is invalid" in warning
                                for warning in questionnaire["warnings"]))
            email_state = q.get_question_state("personal.email", root=root)
            self.assertEqual(email_state["status"], q.STATE_NOT_ANSWERED)
            refused_profile = q.save_answer("personal.email", "x@example.test", root=root)
            self.assertFalse(refused_profile["ok"])
            self.assertEqual(refused_profile["code"], "profile_unavailable")
            self.assertEqual(profile_path.read_bytes(), b"{bad")

            # Restore profile; corrupt Answer Bank should not crash retrieval or get overwritten.
            profile_path.write_bytes(original_profile)
            bank_path = profile_paths.answers_path(root)
            bank_path.write_text("{bad", encoding="utf-8")
            questionnaire = q.get_questionnaire(root=root)
            self.assertTrue(questionnaire["ok"])
            self.assertTrue(any("answer bank is invalid" in warning
                                for warning in questionnaire["warnings"]))
            failed = q.save_answer("personal.preferred_name", "Sam", root=root)
            self.assertFalse(failed["ok"])
            self.assertEqual(failed["code"], "answer_bank_invalid")
            self.assertEqual(bank_path.read_bytes(), b"{bad")
            # Manual Answer Bank behavior also stays safe on malformed file.
            self.assertFalse(banks.add_question("Q?", "A?", root=root)["ok"])
            self.assertEqual(bank_path.read_bytes(), b"{bad")

            # Corrupt progress file: progress calculation is safe and skip refuses to overwrite.
            bank_path.unlink()
            progress_path = profile_paths.questionnaire_progress_path(root)
            progress_path.write_text("{bad", encoding="utf-8")
            progress_data = q.progress(root=root)
            self.assertTrue(any("questionnaire progress" in warning
                                for warning in progress_data["warnings"]))
            skipped = q.skip_question("personal.preferred_name", root=root)
            self.assertFalse(skipped["ok"])
            self.assertEqual(skipped["code"], "progress_invalid")
            self.assertEqual(progress_path.read_bytes(), b"{bad")
            # A non-profile save still works without overwriting corrupt progress.
            saved = q.save_answer("personal.preferred_name", "Sam", root=root)
            self.assertTrue(saved["ok"], saved)
            self.assertEqual(progress_path.read_bytes(), b"{bad")

    def test_api_endpoints_are_thin_validate_paths_and_cover_questionnaire_flows(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir, preferences={"relocation": True})
            status, snapshot = ui.dispatch("GET", "/api/questionnaire", root=root)
            self.assertEqual(status, 200, snapshot)
            self.assertTrue(snapshot["ok"])
            self.assertEqual(snapshot["catalog_version"], "1.0.0")
            self.assertEqual(len(snapshot["categories"]), 9)
            self.assertEqual(snapshot["progress"]["total"], 46)

            status, categories = ui.dispatch("GET", "/api/questionnaire/categories", root=root)
            self.assertEqual(status, 200)
            self.assertEqual(len(categories["categories"]), 9)
            status, category = ui.dispatch(
                "GET", "/api/questionnaire/categories/personal_contact?onboarding_only=1", root=root
            )
            self.assertEqual(status, 200, category)
            self.assertEqual(category["category"]["id"], "personal_contact")
            self.assertEqual(category["count"], 6)
            status, question = ui.dispatch(
                "GET", "/api/questionnaire/questions/personal.preferred_name", root=root
            )
            self.assertEqual(status, 200, question)
            self.assertEqual(question["question"]["id"], "personal.preferred_name")
            status, missing = ui.dispatch(
                "GET", "/api/questionnaire/questions/does.not.exist", root=root
            )
            self.assertEqual(status, 404)
            self.assertEqual(missing["code"], "unknown_question")

            status, saved = ui.dispatch("POST", "/api/questionnaire/answers", {
                "question_id": "personal.preferred_name", "value": "Sam",
            }, root=root)
            self.assertEqual(status, 200, saved)
            status, updated = ui.dispatch("PUT", "/api/questionnaire/answers", {
                "question_id": "personal.preferred_name", "value": "Samuel",
            }, root=root)
            self.assertEqual(status, 200, updated)
            self.assertEqual(updated["answer"], "Samuel")
            status, progress = ui.dispatch("GET", "/api/questionnaire/progress", root=root)
            self.assertEqual(status, 200)
            self.assertEqual(progress["answered_needs_review"], 1)
            status, reviewed = ui.dispatch("GET", "/api/questionnaire/review", root=root)
            self.assertEqual(status, 200)
            self.assertEqual(reviewed["count"] >= 1, True)
            status, alias_review = ui.dispatch("GET", "/api/questionnaire/answers", root=root)
            self.assertEqual(status, 200)
            self.assertEqual(alias_review["count"], reviewed["count"])

            status, approved = ui.dispatch(
                "POST", "/api/questionnaire/answers/approve",
                {"question_id": "personal.preferred_name"}, root=root,
            )
            self.assertEqual(status, 200, approved)
            self.assertEqual(approved["status"], "approved")
            status, revoked = ui.dispatch(
                "POST", "/api/questionnaire/answers/revoke",
                {"question_id": "personal.preferred_name"}, root=root,
            )
            self.assertEqual(status, 200, revoked)
            self.assertEqual(revoked["status"], "needs_review")

            status, skipped = ui.dispatch(
                "POST", "/api/questionnaire/skip",
                {"question_id": "availability.shift_work_willingness"}, root=root,
            )
            self.assertEqual(status, 200, skipped)
            self.assertEqual(skipped["state"]["status"], "skipped")
            status, unskipped = ui.dispatch(
                "POST", "/api/questionnaire/unskip",
                {"question_id": "availability.shift_work_willingness"}, root=root,
            )
            self.assertEqual(status, 200, unskipped)
            self.assertEqual(unskipped["state"]["status"], "not_answered")
            status, cleared = ui.dispatch(
                "DELETE", "/api/questionnaire/answers",
                {"question_id": "personal.preferred_name"}, root=root,
            )
            self.assertEqual(status, 200, cleared)
            self.assertTrue(cleared["cleared"])

            # Restricted endpoint actions fail with controlled errors and allow confirmation list.
            status, restricted = ui.dispatch("POST", "/api/questionnaire/answers", {
                "question_id": "demographics.gender", "value": "prefer_not_to_answer",
                "confirm": True,
            }, root=root)
            self.assertEqual(status, 200, restricted)
            status, approved = ui.dispatch(
                "POST", "/api/questionnaire/answers/approve",
                {"question_id": "demographics.gender"}, root=root,
            )
            self.assertEqual(status, 200, approved)
            self.assertEqual(approved["status"], "approved")
            self.assertTrue(approved["approval_fingerprint"])
            status, pending = ui.dispatch(
                "GET", "/api/questionnaire/confirmation-required", root=root
            )
            self.assertEqual(status, 200)
            self.assertNotIn("demographics.gender", [item["id"] for item in pending["answers"]])
            status, stale = ui.dispatch("GET", "/api/questionnaire/stale", root=root)
            self.assertEqual(status, 200)
            self.assertEqual(stale["count"], 0)

            # Path/root injection and malformed values are rejected without side effects.
            status, injection = ui.dispatch("POST", "/api/questionnaire/answers", {
                "question_id": "personal.preferred_name", "value": "Sam",
                "path": temp_dir,
            }, root=root)
            self.assertEqual(status, 400)
            self.assertEqual(injection["code"], "paths_not_allowed")
            status, invalid = ui.dispatch("POST", "/api/questionnaire/answers", {
                "question_id": "personal.preferred_contact_method", "value": "pigeon",
            }, root=root)
            self.assertEqual(status, 400)
            self.assertEqual(invalid["code"], "invalid_value")
            status, app_scope = ui.dispatch("POST", "/api/questionnaire/answers", {
                "question_id": "other.previous_application", "value": True,
                "scope": "application",
            }, root=root)
            self.assertEqual(status, 400)
            self.assertEqual(app_scope["code"], "application_specific_not_global")
            status, unknown_category = ui.dispatch(
                "GET", "/api/questionnaire/categories/not_a_category", root=root
            )
            self.assertEqual(status, 404)
            self.assertEqual(unknown_category["code"], "unknown_category")
            status, invalid_query = ui.dispatch(
                "GET", "/api/questionnaire?onboarding_only=maybe", root=root
            )
            self.assertEqual(status, 400)
            self.assertEqual(invalid_query["code"], "invalid_filter")


if __name__ == "__main__":
    unittest.main()
