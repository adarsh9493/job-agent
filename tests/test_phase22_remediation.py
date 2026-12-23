"""Regression tests for Phase 2.2 catalog ambiguity and conditional approval dependency fixes."""
from __future__ import annotations

import copy
import datetime
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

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
    workflow_service as wf,
)


def synthetic_profile(preferences=None) -> dict:
    prefs_data = {
        "target_titles": ["ADAS Validation Engineer"],
        "locations": ["Detroit, MI"],
        "work_modes": ["hybrid"],
    }
    prefs_data.update(copy.deepcopy(preferences or {}))
    return {
        "schema_version": 1,
        "identity": {
            "legal_name": "Fixture User",
            "email": "fixture@example.test",
            "phone": "555-010-0100",
            "location": "Detroit, MI",
        },
        "work_authorization": {"status": "US citizen"},
        "preferences": prefs_data,
        "education": ["B.S. Mechanical Engineering"],
        "experience": [{
            "title": "ADAS Validation Engineer",
            "employer": "Fixture Motors",
            "dates": "2020 - Present",
            "details": [
                "Developed HIL test plans and test automation for ADAS features",
                "Analyzed requirements and logged defects",
            ],
        }],
        "skills": ["Python", "CANoe", "HIL", "ADAS validation", "test automation",
                   "requirements analysis"],
        "projects": ["Fixture Test Rig"],
        "certifications": ["Fixture Safety Certificate"],
        "years_experience": 5,
    }


def make_root(base, name: str, preferences=None) -> Path:
    root = Path(base) / name / "profile"
    profile_service.initialize_profile(root)
    saved = profile_service.save_profile(synthetic_profile(preferences), root)
    assert saved["ok"], saved
    banks.initialize(root=root)
    prefs.initialize_preferences(root=root)
    companies = (
        "# Target Companies\n\n"
        "| # | Company | Sector | Careers URL | ATS |\n"
        "|---|---|---|---|---|\n"
        "| 1 | Fixture Motors | Automotive | https://example.com/jobs | Workday |\n"
    )
    (root / "career" / "preferences" / "companies.md").write_text(companies, encoding="utf-8")
    return root


def workflow_key(root: Path, job_id="J1") -> str:
    posting = {
        "title": "ADAS Validation Engineer",
        "company": "Fixture Motors",
        "location": "Detroit, MI",
        "posted": datetime.date.today().isoformat(),
        "url": f"https://example.com/{job_id}",
        "job_id": job_id,
        "source": "fixture",
        "jd_text": (
            "ADAS Validation Engineer\n"
            "Fixture Motors - Detroit, MI (Hybrid)\n"
            "Required Qualifications:\n"
            "- 3+ years of experience in ADAS validation\n"
            "- Python and CANoe required\n"
            "- HIL testing and test automation required\n"
            "- Analyze requirements and log defects\n"
            "- Bachelor's degree in engineering\n"
            "Preferred Qualifications:\n"
            "- CANape preferred\n"
            "Responsibilities:\n"
            "- Develop and execute HIL test plans for ADAS features\n"
            "- Analyze requirements and log defects\n"
        ),
    }
    discovered = wf.discover_jobs(root, [posting], today=datetime.date.today())
    assert discovered["ok"], discovered
    return discovered["opportunities"][0]["workflow_key"]


class CatalogAmbiguityTests(unittest.TestCase):
    def setUp(self):
        self.base = catalog.load_catalog()
        self.by_id = {item["id"]: item for item in self.base["questions"]}

    def _with_orders(self, mutate):
        variants = []
        normal = copy.deepcopy(self.base)
        mutate(normal)
        variants.append(normal)
        reordered = copy.deepcopy(self.base)
        mutate(reordered)
        restricted_first = copy.deepcopy(reordered)
        restricted = next(item for item in restricted_first["questions"]
                          if catalog.question_requires_restriction(item))
        restricted_first["questions"] = [
            restricted,
            *[item for item in restricted_first["questions"]
              if item.get("id") != restricted.get("id")],
        ]
        variants.append(restricted_first)
        return variants

    def test_exact_audit_collision_rejected(self):
        modified = copy.deepcopy(self.base)
        early = next(item for item in modified["questions"]
                     if item["id"] == "personal.preferred_name")
        late = next(item for item in modified["questions"]
                    if item["id"] == "compensation.hourly_rate")
        early["aliases"].append(late["question"])
        with self.assertRaises(catalog.QuestionCatalogError) as context:
            catalog.validate_catalog(modified)
        self.assertIn("ambiguous catalog reference", str(context.exception))

    def test_shared_alias_rejected_in_both_insertion_orders(self):
        def add_alias(doc):
            early = next(item for item in doc["questions"]
                         if item["id"] == "personal.preferred_name")
            late = next(item for item in doc["questions"]
                        if item["id"] == "compensation.hourly_rate")
            early["aliases"].append("Shared Fixture Alias")
            late["aliases"].append("Shared Fixture Alias")
            return {"personal.preferred_name", "compensation.hourly_rate"}

        for doc in self._with_orders(add_alias):
            with self.assertRaises(catalog.QuestionCatalogError):
                catalog.validate_catalog(doc)

    def test_canonical_text_vs_alias_rejected_both_directions(self):
        # Non-restricted earlier question aliases restricted canonical text.
        modified = copy.deepcopy(self.base)
        personal = next(item for item in modified["questions"]
                        if item["id"] == "personal.preferred_name")
        comp = next(item for item in modified["questions"]
                    if item["id"] == "compensation.hourly_rate")
        personal["aliases"].append(comp["question"])
        with self.assertRaises(catalog.QuestionCatalogError):
            catalog.validate_catalog(modified)

        # Restricted question aliases non-restricted canonical text, with restricted first.
        modified2 = copy.deepcopy(self.base)
        personal2 = next(item for item in modified2["questions"]
                         if item["id"] == "personal.preferred_name")
        comp2 = next(item for item in modified2["questions"]
                     if item["id"] == "compensation.hourly_rate")
        comp2["aliases"].append(personal2["question"])
        modified2["questions"] = [
            comp2,
            *[item for item in modified2["questions"] if item["id"] != comp2["id"]],
        ]
        with self.assertRaises(catalog.QuestionCatalogError):
            catalog.validate_catalog(modified2)

    def test_normalized_punctuation_case_whitespace_collisions_rejected(self):
        modified = copy.deepcopy(self.base)
        early = next(item for item in modified["questions"]
                     if item["id"] == "personal.preferred_name")
        late = next(item for item in modified["questions"]
                    if item["id"] == "compensation.hourly_rate")
        early["aliases"].append("Shared-Fixture Alias!")
        late["aliases"].append("  shared fixture   alias  ")
        with self.assertRaises(catalog.QuestionCatalogError):
            catalog.validate_catalog(modified)

    def test_id_alias_and_canonical_text_collisions_rejected(self):
        modified = copy.deepcopy(self.base)
        early = next(item for item in modified["questions"]
                     if item["id"] == "personal.preferred_name")
        early["aliases"].append("compensation.hourly_rate")
        with self.assertRaises(catalog.QuestionCatalogError):
            catalog.validate_catalog(modified)

        modified2 = copy.deepcopy(self.base)
        other = next(item for item in modified2["questions"]
                     if item["id"] == "personal.preferred_name")
        other["aliases"].append("COMPENSATION.HOURLY-RATE")
        with self.assertRaises(catalog.QuestionCatalogError):
            catalog.validate_catalog(modified2)

    def test_default_catalog_remains_valid_and_aliases_preserve_behavior(self):
        validated = catalog.validate_catalog(copy.deepcopy(self.base))
        self.assertEqual(validated["catalog_version"], "1.0.0")
        # Same-question self-normalization (ID vs own alias) remains valid.
        self.assertEqual(
            catalog.match_question_reference("Expected hourly rate", validated)["id"],
            "compensation.hourly_rate",
        )
        self.assertEqual(
            catalog.match_question_reference("What is your gender identity?", validated)["id"],
            "demographics.gender",
        )

    def test_runtime_resolution_fails_closed_for_ambiguous_references(self):
        modified = copy.deepcopy(self.base)
        personal = next(item for item in modified["questions"]
                        if item["id"] == "personal.preferred_name")
        comp = next(item for item in modified["questions"]
                    if item["id"] == "compensation.hourly_rate")
        personal["aliases"].append(comp["question"])
        with patch.object(catalog, "validate_catalog",
                          side_effect=lambda data, **kwargs: copy.deepcopy(data)):
            matches = catalog.match_question_references(comp["question"], modified)
            self.assertEqual({item["id"] for item in matches},
                             {"personal.preferred_name", "compensation.hourly_rate"})
            self.assertIsNone(catalog.match_question_reference(comp["question"], modified))
            policy = catalog.resolve_answer_policy(comp["question"], catalog=modified)
            self.assertTrue(policy["requires_restriction"])
            self.assertTrue(policy["ambiguous"])
            self.assertEqual(policy["question_id"], "compensation.hourly_rate")
            self.assertEqual(set(policy["candidate_ids"]),
                             {"personal.preferred_name", "compensation.hourly_rate"})

        # Ambiguous references where every candidate is non-restricted still fail closed.
        modified_nonrestricted = copy.deepcopy(self.base)
        a = next(item for item in modified_nonrestricted["questions"]
                 if item["id"] == "personal.preferred_name")
        second = next(item for item in modified_nonrestricted["questions"]
                      if item["id"] == "preferences.work_schedule")
        a["aliases"].append("Shared Nonrestricted Fixture Alias")
        second["aliases"].append("Shared Nonrestricted Fixture Alias")
        with patch.object(catalog, "validate_catalog",
                          side_effect=lambda data, **kwargs: copy.deepcopy(data)):
            policy2 = catalog.resolve_answer_policy(
                "Shared Nonrestricted Fixture Alias", catalog=modified_nonrestricted
            )
            self.assertTrue(policy2["ambiguous"])
            self.assertTrue(policy2["requires_restriction"])
            self.assertEqual(policy2["question_id"], "")
            self.assertIn("ambiguous", policy2["reason"].lower())


class MetadataSensitivityRemediationTests(unittest.TestCase):
    def test_restricted_metadata_labels_and_policies_cannot_be_weakened(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir, "meta")
            added = banks.add_question(
                "Fixture custom policy question?", "Yes", root=root,
                metadata={
                    "sensitivity": "legal",
                    "reuse_policy": "per_application_confirmation",
                    "explicit_confirmation_required": True,
                    "source": "manual", "scope": "global",
                },
            )
            self.assertTrue(added["ok"], added)
            self.assertEqual(added["status"], "restricted")
            partial = banks.update_answer(
                "Fixture custom policy question?", "No", root=root,
                metadata={
                    "sensitivity": "none",
                    "reuse_policy": "per_application_confirmation",
                    "explicit_confirmation_required": True,
                },
            )
            self.assertTrue(partial["ok"], partial)
            self.assertEqual(partial["status"], "restricted")
            self.assertEqual(partial["metadata"]["sensitivity"], "legal")
            full = banks.update_answer(
                "Fixture custom policy question?", "Maybe", root=root,
                metadata={
                    "sensitivity": "none",
                    "reuse_policy": "reusable_after_approval",
                    "explicit_confirmation_required": False,
                },
            )
            self.assertTrue(full["ok"], full)
            self.assertEqual(full["status"], "restricted")
            self.assertEqual(full["metadata"]["sensitivity"], "legal")
            self.assertEqual(full["metadata"]["reuse_policy"],
                             "per_application_confirmation")
            self.assertTrue(full["metadata"]["explicit_confirmation_required"])
            approved = banks.approve_answer(
                "Fixture custom policy question?", root=root
            )
            self.assertTrue(approved["ok"], approved)
            self.assertEqual(approved["status"], "approved")
            self.assertEqual(banks.list_answers(root=root)[0]["sensitivity"], "legal")
            attached = banks.attach_answer_metadata(
                "Fixture custom policy question?",
                {"sensitivity": "none", "reuse_policy": "reusable_after_approval",
                 "explicit_confirmation_required": False},
                root=root,
            )
            self.assertEqual(attached["metadata"]["sensitivity"], "legal")
            self.assertEqual(attached["metadata"]["sensitivity"], "legal")

    def test_nonrestricted_sensitivity_label_not_downgraded_to_none(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir, "meta-personal")
            added = banks.add_question(
                "Fixture personal metadata question?", "Fixture", root=root,
                metadata={
                    "sensitivity": "personal_contact",
                    "reuse_policy": "reusable_after_approval",
                    "explicit_confirmation_required": False,
                },
            )
            self.assertTrue(added["ok"], added)
            updated = banks.update_answer(
                "Fixture personal metadata question?", "Fixture 2", root=root,
                metadata={
                    "sensitivity": "none",
                    "reuse_policy": "reusable_after_approval",
                    "explicit_confirmation_required": False,
                },
            )
            self.assertTrue(updated["ok"], updated)
            self.assertEqual(updated["status"], "needs_review")
            self.assertEqual(updated["metadata"]["sensitivity"], "personal_contact")
            self.assertTrue(banks.approve_answer(
                "Fixture personal metadata question?", root=root
            )["ok"])

    def test_catalog_policy_still_overrides_caller_metadata(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir, "meta-catalog")
            saved = q.save_answer(
                "compensation.hourly_rate", 55, root=root, confirm=True
            )
            self.assertTrue(saved["ok"], saved)
            key = saved["entry"]["question"]
            updated = banks.update_answer(
                key, "60", root=root, metadata={
                    "sensitivity": "none",
                    "reuse_policy": "reusable_after_approval",
                    "explicit_confirmation_required": False,
                },
            )
            self.assertEqual(updated["status"], "restricted")
            self.assertEqual(updated["metadata"]["sensitivity"], "compensation")
            self.assertEqual(updated["metadata"]["reuse_policy"],
                             "per_application_confirmation")
            approved = banks.approve_answer(key, root=root)
            self.assertTrue(approved["ok"], approved)
            self.assertEqual(approved["status"], "approved")
            self.assertEqual(banks.list_answers(root=root)[0]["sensitivity"],
                             "compensation")


class ConditionalApprovalDependencyTests(unittest.TestCase):
    QUESTION = "Which locations would you prefer to relocate to?"
    QID = "availability.relocation_locations"

    def _approved_root(self, base, name="conditional", parent=True):
        root = make_root(base, name, preferences={"relocation": parent})
        if parent:
            saved = q.save_answer(self.QID, "Detroit, MI", root=root)
            self.assertTrue(saved["ok"], saved)
            approved = q.approve_answer(self.QID, root=root)
            self.assertTrue(approved["ok"], approved)
        return root

    def test_dependency_recorded_and_sequential_lifecycle_requires_reapproval(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir, "seq", preferences={"relocation": True})
            key = workflow_key(root, "SEQ1")
            saved = q.save_answer(self.QID, "Detroit, MI", root=root)
            self.assertTrue(saved["ok"], saved)
            approved = q.approve_answer(self.QID, root=root)
            self.assertTrue(approved["ok"], approved)
            entry = banks.list_answers(root=root)[0]
            dependency = entry.get("approval_dependency")
            self.assertIsInstance(dependency, dict)
            self.assertEqual(dependency["parent_question_id"],
                             "availability.relocation_willingness")
            self.assertTrue(dependency["condition_satisfied"])
            self.assertTrue(dependency["parent_value_fingerprint"])
            self.assertEqual(dependency["catalog_version"], "1.0.0")
            self.assertTrue(banks.answer_for_application(self.QUESTION, root=root)["approved"])
            reviewed = wf.review_question(root, key, self.QUESTION)
            self.assertEqual(reviewed["status"], "approved")
            self.assertTrue(reviewed["auto_reusable"])

            prefs.update_preferences({"relocation": False}, root=root)
            entry = banks.list_answers(root=root)[0]
            self.assertEqual(entry["status"], "needs_review")
            self.assertNotIn("approval_dependency", entry)
            state = q.get_question_state(self.QID, root=root)
            self.assertEqual(state["status"], q.STATE_CONDITIONALLY_UNAVAILABLE)
            self.assertTrue(state["conditional_invalid"])
            self.assertFalse(state["approved"])
            self.assertFalse(state["reusable"])
            self.assertEqual(
                [item["status"] for item in q.review_answers(root=root)["answers"]
                 if item["id"] == self.QID],
                [q.STATE_CONDITIONALLY_UNAVAILABLE],
            )
            stale = [item["reasons"] for item in q.stale_answers(root=root)["answers"]
                     if item["question_id"] == self.QID]
            self.assertTrue(stale)
            self.assertIn("conditional_prerequisite_not_satisfied", stale[0])
            progress_all = q.progress(root=root, apply_conditions=False)
            self.assertEqual(progress_all["conditional_unavailable"], 1)
            self.assertEqual(banks.retrieve_approved_answers(self.QUESTION, root=root), [])
            self.assertFalse(banks.answer_for_application(self.QUESTION, root=root)["approved"])
            reviewed_false = wf.review_question(root, key, self.QUESTION)
            self.assertFalse(reviewed_false["auto_reusable"])
            self.assertTrue(reviewed_false["requires_user_confirmation"])

            prefs.update_preferences({"relocation": True}, root=root)
            state = q.get_question_state(self.QID, root=root)
            self.assertEqual(state["status"], q.STATE_NEEDS_REVIEW)
            self.assertFalse(state["approved"])
            self.assertFalse(state["reusable"])
            self.assertFalse(banks.answer_for_application(self.QUESTION, root=root)["approved"])
            reapproved = q.approve_answer(self.QID, root=root)
            self.assertTrue(reapproved["ok"], reapproved)
            self.assertTrue(banks.answer_for_application(self.QUESTION, root=root)["approved"])

    def test_concurrent_false_to_true_service_updates_cannot_skip_invalidation(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = self._approved_root(temp_dir, "race")
            original_notify = profile_service._notify_questionnaire_conditions

            def slow_notify(root=None):
                time.sleep(0.25)
                return original_notify(root=root)

            errors = []

            def set_parent(value):
                result = prefs.update_preferences({"relocation": value}, root=root)
                if not result.get("ok"):
                    errors.append(result)

            with patch.object(profile_service, "_notify_questionnaire_conditions", slow_notify):
                false_thread = threading.Thread(target=set_parent, args=(False,))
                true_thread = threading.Thread(target=set_parent, args=(True,))
                false_thread.start()
                time.sleep(0.05)
                true_thread.start()
                false_thread.join(timeout=10)
                true_thread.join(timeout=10)
                self.assertFalse(false_thread.is_alive())
                self.assertFalse(true_thread.is_alive())
            self.assertEqual(errors, [])
            entry = banks.list_answers(root=root)[0]
            self.assertEqual(entry["status"], "needs_review")
            self.assertNotIn("approval_dependency", entry)
            self.assertFalse(banks.answer_for_application(self.QUESTION, root=root)["approved"])
            state = q.get_question_state(self.QID, root=root)
            self.assertEqual(state["status"], q.STATE_NEEDS_REVIEW)
            self.assertFalse(state["approved"])

    def test_concurrent_parent_update_and_conditional_approval_never_stays_reusable(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir, "approve-race", preferences={"relocation": True})
            saved = q.save_answer(self.QID, "Detroit, MI", root=root)
            self.assertTrue(saved["ok"], saved)
            barrier = threading.Barrier(2)
            outcomes = {}

            def approve_worker():
                barrier.wait()
                outcomes["approve"] = banks.approve_answer(self.QUESTION, root=root)

            def parent_worker():
                barrier.wait()
                outcomes["parent"] = prefs.update_preferences(
                    {"relocation": False}, root=root
                )

            threads = [threading.Thread(target=approve_worker),
                       threading.Thread(target=parent_worker)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=10)
                self.assertFalse(thread.is_alive())
            self.assertEqual(outcomes["parent"].get("ok"), True)
            # Parent is currently false, so dependent is never reusable.
            self.assertFalse(banks.answer_for_application(self.QUESTION, root=root)["approved"])
            state = q.get_question_state(self.QID, root=root)
            self.assertFalse(state["approved"])
            self.assertFalse(state["reusable"])

    def test_cross_process_parent_transitions_do_not_skip_invalidation(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = self._approved_root(temp_dir, "proc-race")
            script = (
                "import sys, time\n"
                "from pathlib import Path\n"
                "sys.path[:0] = sys.argv[1:4]\n"
                "from services import preferences_service as prefs\n"
                "root, value, marker = sys.argv[4], sys.argv[5] == 'true', Path(sys.argv[6])\n"
                "while not marker.exists():\n"
                "    time.sleep(0.005)\n"
                "result = prefs.update_preferences({'relocation': value}, root=root)\n"
                "if not result.get('ok'):\n"
                "    raise SystemExit(result)\n"
            )
            marker = Path(temp_dir) / "go.marker"
            env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
            processes = [
                subprocess.Popen([
                    sys.executable, "-B", "-c", script,
                    str(ROOT / "scripts"), str(ROOT / "scripts" / "runtime"),
                    str(ROOT / "scripts" / "services"), str(root), "false", str(marker),
                ], env=env),
                subprocess.Popen([
                    sys.executable, "-B", "-c", script,
                    str(ROOT / "scripts"), str(ROOT / "scripts" / "runtime"),
                    str(ROOT / "scripts" / "services"), str(root), "true", str(marker),
                ], env=env),
            ]
            try:
                time.sleep(0.15)
                marker.write_text("go", encoding="utf-8")
                for process in processes:
                    self.assertEqual(process.wait(timeout=30), 0)
            finally:
                for process in processes:
                    if process.poll() is None:
                        process.kill()
                        process.wait(timeout=10)
            entry = banks.list_answers(root=root)[0]
            self.assertEqual(entry["status"], "needs_review")
            self.assertNotIn("approval_dependency", entry)
            self.assertFalse(banks.answer_for_application(self.QUESTION, root=root)["approved"])

    def test_legacy_approved_conditional_without_dependency_fails_closed(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir, "legacy-conditional", preferences={"relocation": True})
            raw = {
                "version": 1,
                "updated_at": "2025-01-01",
                "answers": {self.QUESTION: "Detroit, MI"},
                "metadata": {self.QUESTION: {"status": "approved"}},
            }
            profile_paths.answers_path(root).write_text(json.dumps(raw), encoding="utf-8")
            entries = banks.list_answers(root=root)
            self.assertEqual(entries[0]["status"], "needs_review")
            self.assertFalse(banks.answer_for_application(self.QUESTION, root=root)["approved"])
            state = q.get_question_state(self.QID, root=root)
            self.assertEqual(state["status"], q.STATE_NEEDS_REVIEW)
            self.assertTrue(state["conditional_invalid"])
            self.assertFalse(state["approval_dependency_valid"])
            self.assertIn("conditional_approval_dependency_changed", state["stale_reasons"])
            stale = next(item for item in q.stale_answers(root=root)["answers"]
                         if item["question_id"] == self.QID)
            self.assertIn("conditional_approval_dependency_changed", stale["reasons"])
            self.assertTrue(banks.approve_answer(self.QUESTION, root=root)["ok"])
            self.assertTrue(banks.answer_for_application(self.QUESTION, root=root)["approved"])

    def test_bank_parent_service_changes_and_concurrent_transitions_invalidate_dependency(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir, "bank-parent")
            parent = "preferences.travel_willingness"
            child = "availability.travel_availability"
            child_question = catalog.get_question(child)["question"]
            self.assertTrue(q.save_answer(parent, "yes", root=root)["ok"])
            self.assertTrue(q.save_answer(child, "Yes, up to 25%", root=root)["ok"])
            self.assertTrue(q.approve_answer(child, root=root)["ok"])
            self.assertTrue(banks.answer_for_application(child_question, root=root)["approved"])
            # Service-mediated parent change that keeps the condition true still invalidates
            # the old approval dependency and requires renewed approval.
            self.assertTrue(q.save_answer(parent, "limited", root=root)["ok"])
            child_entry = next(item for item in banks.list_answers(root=root)
                               if item["question_id"] == child)
            self.assertEqual(child_entry["status"], "needs_review")
            self.assertNotIn("approval_dependency", child_entry)
            self.assertFalse(banks.answer_for_application(child_question, root=root)["approved"])
            self.assertTrue(q.approve_answer(child, root=root)["ok"])
            self.assertTrue(banks.answer_for_application(child_question, root=root)["approved"])

            barrier = threading.Barrier(2)
            outcomes = []

            def update_parent(value):
                barrier.wait()
                outcomes.append(q.save_answer(parent, value, root=root))

            threads = [threading.Thread(target=update_parent, args=("no",)),
                       threading.Thread(target=update_parent, args=("yes",))]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=10)
                self.assertFalse(thread.is_alive())
            self.assertTrue(all(item.get("ok") for item in outcomes), outcomes)
            child_entry = next(item for item in banks.list_answers(root=root)
                               if item["question_id"] == child)
            self.assertEqual(child_entry["status"], "needs_review")
            self.assertNotIn("approval_dependency", child_entry)
            self.assertFalse(banks.answer_for_application(child_question, root=root)["approved"])

    def test_direct_parent_value_change_invalidates_dependency_even_if_condition_still_true(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir, "dependency-change")
            parent = "What is your willingness to travel for work?"
            # Use a canonical parent question with a permissive condition.
            parent_def = catalog.get_question("preferences.travel_willingness")
            self.assertIsNotNone(parent_def)
            saved_parent = q.save_answer("preferences.travel_willingness", "yes", root=root)
            self.assertTrue(saved_parent["ok"], saved_parent)
            child = q.save_answer("availability.travel_availability", "Yes, up to 25%", root=root)
            self.assertTrue(child["ok"], child)
            approved = q.approve_answer("availability.travel_availability", root=root)
            self.assertTrue(approved["ok"], approved)
            self.assertTrue(banks.answer_for_application(
                "What travel availability or restrictions should employers know about?",
                root=root,
            )["approved"])
            # Directly mutate stored parent bank value to another value satisfying the
            # not_equals "no" condition; dependency fingerprint must mismatch.
            raw = json.loads(profile_paths.answers_path(root).read_text(encoding="utf-8"))
            raw["answers"][parent_def["question"]] = "limited"
            raw.setdefault("metadata", {}).setdefault(parent_def["question"], {})[
                "structured_value"
            ] = "limited"
            profile_paths.answers_path(root).write_text(json.dumps(raw), encoding="utf-8")
            state = q.get_question_state("availability.travel_availability", root=root)
            self.assertTrue(state["available"])
            self.assertEqual(state["status"], q.STATE_NEEDS_REVIEW)
            self.assertTrue(state["conditional_invalid"])
            self.assertFalse(state["approval_dependency_valid"])
            self.assertIn("conditional_approval_dependency_changed", state["stale_reasons"])
            self.assertFalse(banks.answer_for_application(
                "What travel availability or restrictions should employers know about?",
                root=root,
            )["approved"])

    def test_direct_profile_edit_trust_boundary_and_transient_limitation(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = self._approved_root(temp_dir, "external")
            pfile = profile_paths.profile_json(root)
            original = json.loads(pfile.read_text(encoding="utf-8"))
            mutated = copy.deepcopy(original)
            mutated["preferences"]["relocation"] = False
            storage.write_json(pfile, mutated)
            status = q.conditional_approval_status(
                self.QID, banks._entry(self.QUESTION, "Detroit, MI",
                                       banks._read_raw(profile_paths.answers_path(root))[0]),
                root=root,
            )
            self.assertFalse(status["valid"])
            self.assertFalse(status["condition_satisfied"])
            self.assertFalse(banks.answer_for_application(self.QUESTION, root=root)["approved"])
            self.assertEqual(q.get_question_state(self.QID, root=root)["status"],
                             q.STATE_CONDITIONALLY_UNAVAILABLE)
            # Documented limitation: an out-of-band false->true edit that restores the exact
            # previously approved value without any service observing the false state is not
            # detectable without a durable journal/watcher.
            storage.write_json(pfile, original)
            restored = q.conditional_approval_status(
                self.QID, banks._entry(self.QUESTION, "Detroit, MI",
                                       banks._read_raw(profile_paths.answers_path(root))[0]),
                root=root,
            )
            self.assertTrue(restored["valid"])
            self.assertTrue(banks.answer_for_application(self.QUESTION, root=root)["approved"])

    def test_invalidation_failure_is_not_swallowed_and_rolls_back_parent_change(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = self._approved_root(temp_dir, "failure")
            with patch.object(
                q, "invalidate_unavailable_conditional_answers",
                return_value={"ok": False, "code": "injected_failure",
                              "error": "injected failure", "invalidated": [], "failed": []},
            ):
                failed = prefs.update_preferences({"relocation": False}, root=root)
            self.assertFalse(failed["ok"])
            self.assertEqual(failed["code"], "injected_failure")
            self.assertTrue(prefs.load_preferences(root)["relocation"])
            self.assertEqual(banks.list_answers(root=root)[0]["status"], "approved")
            self.assertTrue(banks.answer_for_application(self.QUESTION, root=root)["approved"])
            # Successful path remains available after failure.
            changed = prefs.update_preferences({"relocation": False}, root=root)
            self.assertTrue(changed["ok"], changed)
            self.assertEqual(banks.list_answers(root=root)[0]["status"], "needs_review")
            self.assertFalse(banks.answer_for_application(self.QUESTION, root=root)["approved"])

    def test_bank_reconciliation_failure_rolls_back_bank_mutation(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = self._approved_root(temp_dir, "bank-failure")
            with patch.object(
                q, "conditional_approval_revocations",
                return_value={"ok": False, "error": "injected reconcile failure",
                              "keys": [], "reasons": {}},
            ):
                failed = banks.add_question("Fixture new question?", "Answer", root=root)
            self.assertFalse(failed["ok"])
            self.assertEqual(failed["code"], "conditional_invalidation_failed")
            self.assertIsNone(next((item for item in banks.list_answers(root=root)
                                    if item["question"] == "Fixture new question?"), None))
            self.assertTrue(banks.answer_for_application(self.QUESTION, root=root)["approved"])
            added = banks.add_question("Fixture new question?", "Answer", root=root)
            self.assertTrue(added["ok"], added)

    def test_approval_dependency_metadata_cannot_be_forged_by_callers(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir, "forge", preferences={"relocation": True})
            fake = {
                "parent_question_id": "availability.relocation_willingness",
                "condition_satisfied": True,
                "parent_value_fingerprint": "0" * 64,
                "catalog_version": "1.0.0",
            }
            saved = q.save_answer(self.QID, "Detroit, MI", root=root)
            self.assertTrue(saved["ok"], saved)
            banks.update_answer(
                self.QUESTION, "Detroit, MI", root=root,
                metadata={"approval_dependency": fake},
            )
            entry = banks.list_answers(root=root)[0]
            self.assertNotEqual(entry.get("approval_dependency"), fake)
            attached = banks.attach_answer_metadata(
                self.QUESTION, {"approval_dependency": fake}, root=root
            )
            self.assertTrue(attached["ok"], attached)
            entry = banks.list_answers(root=root)[0]
            self.assertNotEqual(entry.get("approval_dependency"), fake)
            self.assertTrue(banks.approve_answer(self.QUESTION, root=root)["ok"])
            entry = banks.list_answers(root=root)[0]
            self.assertNotEqual(entry["approval_dependency"]["parent_value_fingerprint"],
                                "0" * 64)

    def test_confirmation_trust_boundary_and_legacy_exception_remain_documented(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir, "confirmation")
            missing = q.save_answer("demographics.gender", "prefer_not_to_answer", root=root)
            self.assertFalse(missing["ok"])
            self.assertEqual(missing["code"], "explicit_confirmation_required")
            saved = q.save_answer(
                "demographics.gender", "prefer_not_to_answer", root=root, confirm=True
            )
            self.assertTrue(saved["ok"], saved)
            self.assertEqual(saved["status"], "restricted")
            approved = banks.approve_answer(
                "What is your gender identity?", root=root
            )
            self.assertTrue(approved["ok"], approved)
            self.assertEqual(approved["status"], "approved")
            # Legacy manual API edits the value and invalidates the prior approval.
            status, _body = ui.dispatch(
                "POST", "/api/answers",
                {"question": "What is your gender identity?", "answer": "Woman"},
                root=root,
            )
            self.assertEqual(status, 200)
            self.assertFalse(banks.answer_for_application(
                "What is your gender identity?", root=root
            )["approved"])


if __name__ == "__main__":
    unittest.main()
