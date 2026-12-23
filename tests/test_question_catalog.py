"""Synthetic tests for the Phase 1 question catalog and Answer Bank data model."""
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
    question_catalog_service as catalog,
)


def default_catalog() -> dict:
    return catalog.load_catalog()


def question_by_id(data: dict, question_id: str) -> dict:
    return next(item for item in data["questions"] if item["id"] == question_id)


class QuestionCatalogLoadingTests(unittest.TestCase):
    def test_default_catalog_loads_validates_and_groups_predictably(self):
        data = catalog.load_catalog()
        summary = catalog.catalog_summary(data)
        self.assertEqual(summary["schema_version"], 1)
        self.assertEqual(summary["catalog_version"], "1.0.0")
        self.assertEqual(summary["category_count"], 9)
        self.assertGreaterEqual(summary["question_count"], 45)

        grouped = catalog.grouped_questions(data)
        self.assertEqual(
            [item["id"] for item in grouped],
            [
                "personal_contact",
                "employment_preferences",
                "work_authorization",
                "education_professional",
                "compensation",
                "availability_relocation",
                "employment_conflicts",
                "voluntary_demographics",
                "other_common",
            ],
        )
        flattened = [q for group in grouped for q in group["questions"]]
        self.assertEqual(len(flattened), summary["question_count"])
        self.assertEqual(
            [q["id"] for q in flattened],
            [q["id"] for q in catalog.list_questions(data)],
        )
        for group in grouped:
            orders = [q.get("order", 0) for q in group["questions"]]
            self.assertEqual(orders, sorted(orders), group["id"])
            for item in group["questions"]:
                self.assertEqual(item["category_id"], group["id"])

        legal_now = catalog.get_question("work_authorization.sponsorship_required_now", data)
        legal_future = catalog.get_question("work_authorization.sponsorship_required_future", data)
        self.assertIsNotNone(legal_now)
        self.assertIsNotNone(legal_future)
        self.assertNotEqual(legal_now["id"], legal_future["id"])
        self.assertNotIn("now or in the future require visa sponsorship",
                         " ".join(legal_now["aliases"]).lower())
        self.assertIsNotNone(catalog.get_question("other.how_heard_details", data))

    def test_catalog_version_and_malformed_file_errors(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            missing = catalog.load_catalog
            with self.assertRaises(catalog.QuestionCatalogError):
                missing(folder / "missing.json")

            bad_json = folder / "bad.json"
            bad_json.write_text("{not json", encoding="utf-8")
            with self.assertRaises(catalog.QuestionCatalogError) as context:
                catalog.load_catalog(bad_json)
            self.assertIn("could not be read", str(context.exception))

            wrong_schema = default_catalog()
            wrong_schema["schema_version"] = 99
            with self.assertRaises(catalog.QuestionCatalogError) as context:
                catalog.validate_catalog(wrong_schema)
            self.assertIn("unsupported schema_version", str(context.exception))

            missing_version = default_catalog()
            missing_version.pop("catalog_version")
            with self.assertRaises(catalog.QuestionCatalogError) as context:
                catalog.validate_catalog(missing_version)
            self.assertIn("catalog_version", str(context.exception))

            valid_path = folder / "valid.json"
            valid_path.write_text(json.dumps(default_catalog()), encoding="utf-8")
            loaded = catalog.load_catalog(valid_path)
            self.assertEqual(loaded["catalog_version"], "1.0.0")

    def test_duplicate_ids_unknown_categories_and_missing_metadata_rejected(self):
        duplicate = default_catalog()
        duplicate["questions"][1]["id"] = duplicate["questions"][0]["id"]
        with self.assertRaises(catalog.QuestionCatalogError) as context:
            catalog.validate_catalog(duplicate)
        self.assertIn("duplicate question id", str(context.exception))

        duplicate_category = default_catalog()
        duplicate_category["categories"][1]["id"] = duplicate_category["categories"][0]["id"]
        with self.assertRaises(catalog.QuestionCatalogError) as context:
            catalog.validate_catalog(duplicate_category)
        self.assertIn("duplicate category id", str(context.exception))

        bad_category = default_catalog()
        bad_category["questions"][0]["category_id"] = "missing_category"
        with self.assertRaises(catalog.QuestionCatalogError) as context:
            catalog.validate_catalog(bad_category)
        self.assertIn("unknown category_id", str(context.exception))

        bad_type = default_catalog()
        bad_type["questions"][0]["answer_type"] = "magic_widget"
        with self.assertRaises(catalog.QuestionCatalogError) as context:
            catalog.validate_catalog(bad_type)
        self.assertIn("unsupported answer_type", str(context.exception))

        for missing_field in ("id", "question", "category_id", "description",
                              "answer_type", "aliases", "required",
                              "onboarding_suitable", "sensitivity",
                              "reuse_policy", "explicit_confirmation_required"):
            with self.subTest(missing_field=missing_field):
                malformed = default_catalog()
                malformed["questions"][0].pop(missing_field)
                with self.assertRaises(catalog.QuestionCatalogError) as context:
                    catalog.validate_catalog(malformed)
                self.assertIn("missing required field", str(context.exception))

        malformed_alias = default_catalog()
        malformed_alias["questions"][0]["aliases"] = "not-a-list"
        with self.assertRaises(catalog.QuestionCatalogError):
            catalog.validate_catalog(malformed_alias)

    def test_choice_definitions_are_validated(self):
        missing_choices = default_catalog()
        question_by_id(missing_choices, "personal.preferred_contact_method")["choices"] = None
        with self.assertRaises(catalog.QuestionCatalogError) as context:
            catalog.validate_catalog(missing_choices)
        self.assertIn("requires a non-empty choices list", str(context.exception))

        bad_value = default_catalog()
        question_by_id(bad_value, "personal.preferred_contact_method")["choices"][0].pop("value")
        with self.assertRaises(catalog.QuestionCatalogError) as context:
            catalog.validate_catalog(bad_value)
        self.assertIn("choices[0].value", str(context.exception))

        bad_label = default_catalog()
        question_by_id(bad_label, "personal.preferred_contact_method")["choices"][0]["label"] = ""
        with self.assertRaises(catalog.QuestionCatalogError) as context:
            catalog.validate_catalog(bad_label)
        self.assertIn("choices[0].label", str(context.exception))

        duplicate = default_catalog()
        choices = question_by_id(duplicate, "personal.preferred_contact_method")["choices"]
        choices[1]["value"] = choices[0]["value"]
        with self.assertRaises(catalog.QuestionCatalogError) as context:
            catalog.validate_catalog(duplicate)
        self.assertIn("duplicate choice value", str(context.exception))

        duplicate_labels = default_catalog()
        choices = question_by_id(
            duplicate_labels, "personal.preferred_contact_method"
        )["choices"]
        choices[1]["label"] = choices[0]["label"]
        with self.assertRaises(catalog.QuestionCatalogError) as context:
            catalog.validate_catalog(duplicate_labels)
        self.assertIn("duplicate choice label", str(context.exception))

        bad_decline = default_catalog()
        question_by_id(bad_decline, "demographics.gender")["choices"][0]["is_decline"] = "yes"
        with self.assertRaises(catalog.QuestionCatalogError) as context:
            catalog.validate_catalog(bad_decline)
        self.assertIn("is_decline", str(context.exception))

        unexpected_choices = default_catalog()
        question_by_id(unexpected_choices, "personal.preferred_name")["choices"] = [
            {"value": "x", "label": "X"}
        ]
        with self.assertRaises(catalog.QuestionCatalogError) as context:
            catalog.validate_catalog(unexpected_choices)
        self.assertIn("has choices but answer_type", str(context.exception))

        no_decline = default_catalog()
        gender = question_by_id(no_decline, "demographics.gender")
        for choice in gender["choices"]:
            choice.pop("is_decline", None)
        with self.assertRaises(catalog.QuestionCatalogError) as context:
            catalog.validate_catalog(no_decline)
        self.assertIn("decline", str(context.exception).lower())

    def test_conditional_question_references_and_cycles_are_validated(self):
        default = default_catalog()
        conditional = [
            q for q in default["questions"] if q.get("conditional_on") is not None
        ]
        self.assertGreaterEqual(len(conditional), 2)
        for item in conditional:
            target = item["conditional_on"]["question_id"]
            self.assertIsNotNone(catalog.get_question(target, default))
            self.assertNotEqual(target, item["id"])

        unknown = default_catalog()
        question_by_id(unknown, "other.how_heard_details")["conditional_on"] = {
            "question_id": "does.not.exist", "equals": "other"
        }
        with self.assertRaises(catalog.QuestionCatalogError) as context:
            catalog.validate_catalog(unknown)
        self.assertIn("unknown question_id", str(context.exception))

        self_ref = default_catalog()
        question_by_id(self_ref, "other.how_heard_details")["conditional_on"] = {
            "question_id": "other.how_heard_details", "equals": "x"
        }
        with self.assertRaises(catalog.QuestionCatalogError) as context:
            catalog.validate_catalog(self_ref)
        self.assertIn("cannot reference itself", str(context.exception))

        cycle = default_catalog()
        q1 = question_by_id(cycle, "other.how_heard")
        q2 = question_by_id(cycle, "other.how_heard_details")
        q1["conditional_on"] = {"question_id": q2["id"], "equals": "x"}
        q2["conditional_on"] = {"question_id": q1["id"], "equals": "x"}
        with self.assertRaises(catalog.QuestionCatalogError) as context:
            catalog.validate_catalog(cycle)
        self.assertIn("cycle", str(context.exception).lower())

        bad_operator = default_catalog()
        question_by_id(bad_operator, "other.how_heard_details")["conditional_on"] = {
            "question_id": "other.how_heard", "operator": "approximately", "value": "other"
        }
        with self.assertRaises(catalog.QuestionCatalogError) as context:
            catalog.validate_catalog(bad_operator)
        self.assertIn("unsupported operator", str(context.exception))

        bad_in = default_catalog()
        question_by_id(bad_in, "other.how_heard_details")["conditional_on"] = {
            "question_id": "other.how_heard", "in": []
        }
        with self.assertRaises(catalog.QuestionCatalogError) as context:
            catalog.validate_catalog(bad_in)
        self.assertIn("non-empty list", str(context.exception))

    def test_sensitivity_reuse_and_demographic_policy_enforcement(self):
        data = default_catalog()
        for item in data["questions"]:
            if item["sensitivity"] in catalog.SENSITIVE_SENSITIVITIES:
                self.assertTrue(item["explicit_confirmation_required"], item["id"])
                self.assertEqual(
                    item["reuse_policy"],
                    catalog.REUSE_PER_APPLICATION_CONFIRMATION,
                    item["id"],
                )
            if item["sensitivity"] == "voluntary_demographic":
                self.assertFalse(item["required"], item["id"])
                self.assertIsNone(item.get("profile_source"), item["id"])
                self.assertEqual(
                    item["reuse_policy"],
                    catalog.REUSE_PER_APPLICATION_CONFIRMATION,
                    item["id"],
                )
                self.assertTrue(item["explicit_confirmation_required"], item["id"])
                self.assertFalse(any(key in item for key in catalog.FORBIDDEN_DEFAULT_FIELDS))
            if item["sensitivity"] in ("work_authorization", "legal"):
                self.assertTrue(item["explicit_confirmation_required"], item["id"])
                self.assertEqual(
                    item["reuse_policy"],
                    catalog.REUSE_PER_APPLICATION_CONFIRMATION,
                    item["id"],
                )
                self.assertIsNone(item.get("profile_source"), item["id"])
                self.assertFalse(any(key in item for key in catalog.FORBIDDEN_DEFAULT_FIELDS))

        legal_reusable = default_catalog()
        item = question_by_id(legal_reusable, "work_authorization.legally_authorized")
        item["reuse_policy"] = catalog.REUSE_REUSABLE_AFTER_APPROVAL
        item["explicit_confirmation_required"] = False
        with self.assertRaises(catalog.QuestionCatalogError) as context:
            catalog.validate_catalog(legal_reusable)
        self.assertIn("explicit_confirmation_required=true", str(context.exception))
        self.assertIn("per_application_confirmation", str(context.exception))

        demographic_required = default_catalog()
        question_by_id(demographic_required, "demographics.race")["required"] = True
        with self.assertRaises(catalog.QuestionCatalogError) as context:
            catalog.validate_catalog(demographic_required)
        self.assertIn("must not be required", str(context.exception))

        demographic_default = default_catalog()
        question_by_id(demographic_default, "demographics.gender")["default_value"] = "woman"
        with self.assertRaises(catalog.QuestionCatalogError) as context:
            catalog.validate_catalog(demographic_default)
        self.assertIn("must not define inferred/default field", str(context.exception))

        demographic_source = default_catalog()
        question_by_id(demographic_source, "demographics.gender")["profile_source"] = "identity.legal_name"
        with self.assertRaises(catalog.QuestionCatalogError) as context:
            catalog.validate_catalog(demographic_source)
        self.assertIn("profile_source", str(context.exception))

        legal_source = default_catalog()
        question_by_id(legal_source, "work_authorization.legally_authorized")["profile_source"] = "identity.legal_name"
        with self.assertRaises(catalog.QuestionCatalogError) as context:
            catalog.validate_catalog(legal_source)
        self.assertIn("profile_source", str(context.exception))

        bad_source = default_catalog()
        question_by_id(bad_source, "personal.legal_name")["profile_source"] = "preferences.locations"
        with self.assertRaises(catalog.QuestionCatalogError) as context:
            catalog.validate_catalog(bad_source)
        self.assertIn("personal_contact profile_source", str(context.exception))

        unknown_source = default_catalog()
        question_by_id(unknown_source, "personal.legal_name")["profile_source"] = "identity.unknown"
        with self.assertRaises(catalog.QuestionCatalogError) as context:
            catalog.validate_catalog(unknown_source)
        self.assertIn("unknown profile_source", str(context.exception))

        inconsistent = default_catalog()
        question_by_id(inconsistent, "personal.preferred_name")[
            "explicit_confirmation_required"
        ] = True
        with self.assertRaises(catalog.QuestionCatalogError):
            catalog.validate_catalog(inconsistent)

    def test_catalog_is_read_only_and_separate_from_profile_answers(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "profile"
            banks.initialize(root=root)
            bank_path = profile_paths.answers_path(root)
            bank_before = bank_path.read_bytes()
            catalog_path = catalog.DEFAULT_CATALOG_PATH
            self.assertTrue(catalog_path.is_file())
            self.assertNotIn(str(profile_paths.profile_root(root)), str(catalog_path))
            file_before = catalog_path.read_bytes()
            loaded = catalog.load_catalog()
            loaded["questions"][0]["question"] = "Mutated by caller"
            grouped = catalog.grouped_questions()
            grouped[0]["questions"][0]["question"] = "Mutated again"
            reloaded = catalog.load_catalog()
            self.assertNotEqual(reloaded["questions"][0]["question"], "Mutated by caller")
            self.assertNotEqual(reloaded["questions"][0]["question"], "Mutated again")
            self.assertEqual(catalog_path.read_bytes(), file_before)
            self.assertEqual(bank_path.read_bytes(), bank_before)
            self.assertEqual(catalog.catalog_summary(reloaded)["question_count"], 57)

    def test_default_catalog_covers_required_categories_and_source_boundaries(self):
        data = default_catalog()
        all_questions = {item["id"]: item for item in data["questions"]}
        for required_id in (
            "personal.legal_name", "personal.preferred_name", "personal.email",
            "personal.phone", "personal.current_location",
            "preferences.preferred_employment_types", "preferences.work_mode",
            "preferences.travel_willingness", "preferences.preferred_work_locations",
            "work_authorization.legally_authorized",
            "work_authorization.sponsorship_required_now",
            "work_authorization.sponsorship_required_future",
            "work_authorization.other_restrictions",
            "education.highest_level", "education.degree", "education.field_of_study",
            "education.certifications", "experience.total_professional_experience",
            "experience.relevant_experience", "experience.leadership_experience",
            "compensation.desired_salary", "compensation.minimum_salary",
            "compensation.salary_range", "compensation.hourly_rate",
            "compensation.flexibility", "availability.start_date",
            "availability.notice_period", "availability.relocation_willingness",
            "availability.relocation_locations", "availability.travel_availability",
            "employment.previous_employment_with_employer",
            "employment.current_employment_with_employer",
            "employment.relatives_at_employer", "employment.potential_conflicts",
            "employment.non_compete_restrictions",
            "demographics.race", "demographics.ethnicity", "demographics.gender",
            "demographics.disability_status", "demographics.veteran_status",
            "other.background_check_willingness", "other.drug_screening_willingness",
            "other.references_available", "other.how_heard",
            "other.previous_application",
        ):
            self.assertIn(required_id, all_questions)
        # Existing verified profile/preferences data is referenced, not duplicated as a default.
        self.assertEqual(all_questions["personal.legal_name"]["profile_source"],
                         "identity.legal_name")
        self.assertEqual(all_questions["preferences.work_mode"]["profile_source"],
                         "preferences.work_modes")
        self.assertEqual(
            all_questions["preferences.preferred_employment_types"]["profile_source"],
            "preferences.employment_types",
        )
        self.assertEqual(
            all_questions["preferences.full_time_or_contract"]["profile_source"],
            "preferences.employment_type_preference",
        )
        self.assertIn("preferences.employment_type_preference",
                      catalog.PREFERENCE_PROFILE_SOURCES)
        self.assertEqual(all_questions["education.highest_level"]["profile_source"],
                         "education")
        for item in (all_questions["compensation.desired_salary"],
                     all_questions["compensation.minimum_salary"],
                     all_questions["compensation.salary_range"]):
            self.assertIsNone(item.get("profile_source"), item["id"])
        # Employer-specific questions are marked not suitable for generic onboarding.
        for question_id in (
            "employment.previous_employment_with_employer",
            "employment.current_employment_with_employer",
            "other.how_heard",
            "other.previous_application",
        ):
            self.assertFalse(all_questions[question_id]["onboarding_suitable"])
        # No question embeds a default answer.
        for item in data["questions"]:
            self.assertFalse(any(key in item for key in catalog.FORBIDDEN_DEFAULT_FIELDS))


class AnswerBankDataModelTests(unittest.TestCase):
    def test_optional_metadata_roundtrip_and_exposure(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "profile"
            banks.initialize(root=root)
            metadata = {
                "question_id": "personal.preferred_name",
                "original_question": "What should we call you?",
                "category": "personal_contact",
                "answer_type": "text",
                "sensitivity": "personal_contact",
                "reuse_policy": "reusable_after_approval",
                "source": "onboarding",
                "scope": "global",
                "catalog_version": "1.0.0",
                "confirmed_at": "2026-12-17",
                "reviewed_at": "2026-12-17",
                "explicit_confirmation_required": False,
                "structured_value": "Sam",
            }
            validation = banks.validate_answer_metadata(metadata)
            self.assertTrue(validation["valid"], validation)
            added = banks.add_question(
                "What should we call you?", "Sam", root=root, metadata=metadata
            )
            self.assertTrue(added["ok"], added)
            self.assertEqual(added["status"], "needs_review")
            self.assertEqual(added["metadata"]["question_id"], "personal.preferred_name")
            listed = banks.list_answers(root=root)
            self.assertEqual(len(listed), 1)
            entry = listed[0]
            self.assertEqual(entry["question_id"], "personal.preferred_name")
            self.assertEqual(entry["original_question"], "What should we call you?")
            self.assertEqual(entry["category"], "personal_contact")
            self.assertEqual(entry["answer_type"], "text")
            self.assertEqual(entry["sensitivity"], "personal_contact")
            self.assertEqual(entry["reuse_policy"], "reusable_after_approval")
            self.assertEqual(entry["source"], "onboarding")
            self.assertEqual(entry["scope"], "global")
            self.assertEqual(entry["catalog_version"], "1.0.0")
            self.assertEqual(entry["confirmed_at"], "2026-12-17")
            self.assertEqual(entry["reviewed_at"], "2026-12-17")
            self.assertEqual(entry["structured_value"], "Sam")
            self.assertFalse(entry["explicit_confirmation_required"])
            stored = json.loads(profile_paths.answers_path(root).read_text(encoding="utf-8"))
            self.assertEqual(stored["metadata"]["What should we call you?"]
                             ["question_id"], "personal.preferred_name")
            self.assertEqual(stored["answers"]["What should we call you?"], "Sam")

    def test_metadata_sensitive_policy_restricts_and_blocks_approval(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "profile"
            banks.initialize(root=root)
            metadata = {
                "question_id": "demographics.other_self_identification",
                "category": "voluntary_demographics",
                "answer_type": "text",
                "sensitivity": "voluntary_demographic",
                "reuse_policy": "per_application_confirmation",
                "explicit_confirmation_required": True,
                "source": "onboarding",
                "scope": "global",
            }
            added = banks.add_question(
                "How would you describe yourself?", "Prefer not to answer",
                root=root, metadata=metadata,
            )
            self.assertTrue(added["ok"], added)
            self.assertEqual(added["status"], "restricted")
            entry = banks.list_answers(root=root)[0]
            self.assertTrue(entry["restricted"])
            self.assertFalse(entry["approved"])
            self.assertTrue(entry["explicit_confirmation_required"])
            self.assertEqual(entry["reuse_policy"], "per_application_confirmation")
            approved = banks.approve_answer("How would you describe yourself?", root=root)
            self.assertTrue(approved["ok"])
            self.assertEqual(approved["status"], "approved")
            self.assertTrue(approved.get("approval_fingerprint"))
            approved_entries = banks.retrieve_approved_answers(
                "How would you describe yourself?", root=root)
            self.assertEqual(len(approved_entries), 1)
            self.assertTrue(approved_entries[0]["approved"])
            updated = banks.update_answer(
                "How would you describe yourself?", "Self-described", root=root
            )
            self.assertEqual(updated["status"], "restricted")
            stored_entry = banks.list_answers(root=root)[0]
            self.assertEqual(stored_entry["question_id"],
                             "demographics.other_self_identification")
            self.assertEqual(stored_entry["source"], "onboarding")
            self.assertFalse(stored_entry["approved"])
            confirmed = banks.confirm_new_answer(
                "How would you describe yourself?", "Self-described",
                approve=True, root=root, metadata=metadata,
            )
            self.assertEqual(confirmed["status"], "approved")
            self.assertTrue(confirmed["approved"])

    def test_metadata_preserved_and_confirmation_cleared_on_edit(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "profile"
            banks.initialize(root=root)
            metadata = {
                "question_id": "personal.preferred_name",
                "category": "personal_contact",
                "answer_type": "text",
                "sensitivity": "personal_contact",
                "reuse_policy": "reusable_after_approval",
                "source": "onboarding",
                "scope": "global",
                "catalog_version": "1.0.0",
                "explanation": "kept custom metadata",
            }
            banks.add_question("What should we call you?", "Sam", root=root, metadata=metadata)
            approved = banks.approve_answer("What should we call you?", root=root)
            self.assertTrue(approved["ok"])
            entry = banks.list_answers(root=root, status="approved")[0]
            self.assertEqual(entry["question_id"], "personal.preferred_name")
            self.assertEqual(entry["source"], "onboarding")
            self.assertTrue(entry.get("approved_at"))
            self.assertTrue(entry.get("reviewed_at"))
            self.assertEqual(entry["category"], "personal_contact")
            # Approval preserves metadata in the file too.
            stored = json.loads(profile_paths.answers_path(root).read_text(encoding="utf-8"))
            self.assertEqual(stored["metadata"]["What should we call you?"]
                             ["question_id"], "personal.preferred_name")
            self.assertEqual(stored["metadata"]["What should we call you?"]
                             ["explanation"], "kept custom metadata")
            edited = banks.update_answer("What should we call you?", "Samuel", root=root)
            self.assertTrue(edited["ok"])
            self.assertEqual(edited["status"], "needs_review")
            entry = banks.list_answers(root=root)[0]
            self.assertEqual(entry["status"], "needs_review")
            self.assertEqual(entry["question_id"], "personal.preferred_name")
            self.assertEqual(entry["source"], "onboarding")
            self.assertFalse(entry.get("approved_at"))
            self.assertFalse(entry.get("confirmed_at"))
            self.assertFalse(entry.get("reviewed_at"))
            stored_after_edit = json.loads(
                profile_paths.answers_path(root).read_text(encoding="utf-8")
            )
            self.assertEqual(
                stored_after_edit["metadata"]["What should we call you?"]["explanation"],
                "kept custom metadata",
            )
            banks.approve_answer("What should we call you?", root=root)
            revoked = banks.revoke_approval("What should we call you?", root=root)
            self.assertTrue(revoked["ok"])
            self.assertEqual(revoked["status"], "needs_review")
            entry = banks.list_answers(root=root)[0]
            self.assertEqual(entry["question_id"], "personal.preferred_name")
            self.assertEqual(entry["source"], "onboarding")
            self.assertFalse(entry.get("approved_at"))

    def test_application_specific_scope_is_modeled_but_rejected_by_global_bank(self):
        validation = banks.validate_answer_metadata({
            "question_id": "other.previous_application",
            "category": "other_common",
            "answer_type": "boolean",
            "sensitivity": "none",
            "reuse_policy": "per_application_confirmation",
            "explicit_confirmation_required": True,
            "source": "application",
            "scope": "application",
        })
        self.assertTrue(validation["valid"], validation)
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "profile"
            banks.initialize(root=root)
            rejected = banks.add_question(
                "Have you previously applied for a position with this employer?",
                "No", root=root,
                metadata={
                    "question_id": "other.previous_application",
                    "category": "other_common",
                    "answer_type": "boolean",
                    "sensitivity": "none",
                    "reuse_policy": "per_application_confirmation",
                    "explicit_confirmation_required": True,
                    "source": "application",
                    "scope": "application",
                },
            )
            self.assertFalse(rejected["ok"])
            self.assertIn("application-specific", rejected["error"])
            self.assertEqual(banks.count(root=root), 0)
            # Application source with global scope is allowed for an explicit future save.
            added = banks.add_question(
                "Have you previously applied for a position with this employer?",
                "No", root=root,
                metadata={
                    "question_id": "other.previous_application",
                    "category": "other_common",
                    "answer_type": "boolean",
                    "sensitivity": "none",
                    "reuse_policy": "per_application_confirmation",
                    "explicit_confirmation_required": True,
                    "source": "application",
                    "scope": "global",
                },
            )
            self.assertTrue(added["ok"], added)
            self.assertEqual(added["status"], "restricted")
            self.assertEqual(added["metadata"]["source"], "application")
            updated = banks.update_answer(
                "Have you previously applied for a position with this employer?",
                "Yes", root=root,
                metadata={"scope": "application"},
            )
            self.assertFalse(updated["ok"])
            self.assertIn("application-specific", updated["error"])

    def test_status_distinction_and_legacy_schema_compatibility(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "profile"
            bank_path = profile_paths.answers_path(root)
            bank_path.parent.mkdir(parents=True)
            legacy = {
                "version": 1,
                "updated_at": "2026-10-01",
                "answers": {
                    "Are you willing to relocate?": "Yes",
                    "Do you require visa sponsorship?": "No",
                    "Do you know Python?": "Yes",
                },
                "metadata": {
                    "Do you know Python?": {
                        "status": "approved",
                        "created_at": "2026-09-01",
                        "updated_at": "2026-09-02",
                        "approved_at": "2026-09-02",
                    }
                },
            }
            bank_path.write_text(json.dumps(legacy), encoding="utf-8")
            before = bank_path.read_bytes()
            entries = {item["question"]: item for item in banks.list_answers(root=root)}
            self.assertEqual(entries["Are you willing to relocate?"]["status"], "needs_review")
            self.assertEqual(entries["Do you require visa sponsorship?"]["status"], "restricted")
            # Legacy approved metadata lacking content/fingerprint binding fails closed.
            self.assertEqual(entries["Do you know Python?"]["status"], "needs_review")
            self.assertFalse(entries["Do you know Python?"]["approved"])
            self.assertEqual(entries["Do you know Python?"]["approval_code"],
                             "legacy_approval_unbound")
            self.assertEqual(banks.retrieve_approved_answers(
                "Do you know Python?", root=root), [])
            self.assertEqual(bank_path.read_bytes(), before)
            # Reading old schema must not add new metadata keys or silently approve legacy answers.
            stored = json.loads(bank_path.read_text(encoding="utf-8"))
            self.assertNotIn("metadata", stored["answers"])
            self.assertEqual(stored["version"], 1)

            # New answers retain manual behavior and four distinct answer states.
            banks.add_question("Do you enjoy testing?", "Yes", root=root)
            self.assertEqual(banks.list_answers(
                root=root, status="needs_review")[0]["status"], "needs_review")
            banks.approve_answer("Do you enjoy testing?", root=root)
            self.assertEqual(banks.list_answers(
                root=root, status="approved")[0]["status"], "approved")
            banks.add_question("What is your salary expectation?", "100000", root=root)
            self.assertEqual(banks.list_answers(
                root=root, status="restricted")[0]["status"], "restricted")
            # Updating a legacy answer resets approval and does not invent catalog metadata.
            edited = banks.update_answer("Do you know Python?", "Yes, advanced", root=root)
            self.assertEqual(edited["status"], "needs_review")
            edited_entry = next(
                item for item in banks.list_answers(root=root)
                if item["question"] == "Do you know Python?"
            )
            self.assertEqual(edited_entry["status"], "needs_review")
            self.assertNotIn(
                "Do you know Python?",
                [item["question"] for item in banks.list_answers(root=root, status="approved")],
            )
            self.assertTrue(banks.delete_answer("Do you know Python?", root=root)["ok"])

    def test_metadata_validation_rejects_bad_shapes_without_writing(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "profile"
            banks.initialize(root=root)
            before = profile_paths.answers_path(root).read_bytes()
            bad_metadata_cases = [
                {"answer_type": "invalid"},
                {"sensitivity": "invalid"},
                {"reuse_policy": "invalid"},
                {"source": "invalid"},
                {"scope": "invalid"},
                {"explicit_confirmation_required": "yes"},
                {"confirmed_at": 123},
                {"sensitivity": "legal", "reuse_policy": "reusable_after_approval",
                 "explicit_confirmation_required": True},
                {"sensitivity": "legal", "reuse_policy": "per_application_confirmation",
                 "explicit_confirmation_required": False},
                {"reuse_policy": "reusable_after_approval",
                 "explicit_confirmation_required": True},
            ]
            for metadata in bad_metadata_cases:
                with self.subTest(metadata=metadata):
                    result = banks.add_question(
                        "A safe question", "An answer", root=root, metadata=metadata
                    )
                    self.assertFalse(result["ok"])
                    self.assertIn("invalid answer metadata", result["error"])
                    self.assertEqual(profile_paths.answers_path(root).read_bytes(), before)
            self.assertFalse(banks.validate_answer_metadata("not-an-object")["valid"])
            self.assertTrue(banks.validate_answer_metadata(None)["valid"])
            self.assertTrue(banks.validate_answer_metadata({"source": "manual"})["valid"])
            self.assertTrue(banks.validate_answer_metadata(
                {"answer": "ignored", "source": "onboarding"})["valid"])
            self.assertFalse(banks.validate_answer_metadata(
                {"sensitivity": "legal"})["valid"])
            self.assertFalse(banks.validate_answer_metadata(
                {"reuse_policy": "per_application_confirmation"})["valid"])
            self.assertFalse(banks.validate_answer_metadata(
                {"explicit_confirmation_required": True})["valid"])


if __name__ == "__main__":
    unittest.main()
