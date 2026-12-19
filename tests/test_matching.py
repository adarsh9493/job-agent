"""Phase 5 full-JD matching tests.

All fixtures are neutral and synthetic; nothing here reads real profile or legacy data.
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
for sub in ("scripts", "scripts/runtime", "scripts/scan", "scripts/tailoring"):
    path = str(ROOT / sub)
    if path not in sys.path:
        sys.path.insert(0, path)

import fresh_scan  # noqa: E402
from services import (  # noqa: E402
    answer_bank_service as banks,
    candidate_evidence_service as evidence_service,
    jd_analysis_service as jd_service,
    matching_service as matching,
    privacy,
    profile_service,
    tracker_service,
)

STRONG_JD = """ADAS Validation Engineer
Fixture Motors - Detroit, MI (Hybrid)

Required Qualifications:
- 3+ years of experience in ADAS validation
- Strong Python and CANoe experience
- Experience with HIL testing and test automation
- Analyze requirements and log defects
- Bachelor's degree in engineering

Preferred Qualifications:
- CANape experience
- ISO 26262 knowledge

Responsibilities:
- Develop and execute HIL test plans for ADAS features
- Analyze requirements and log defects
"""

STRONG_PROFILE = {
    "schema_version": 1,
    "identity": {
        "legal_name": "Fixture User",
        "email": "fixture@example.com",
        "phone": "555-010-0100",
    },
    "work_authorization": {"status": "US citizen"},
    "skills": ["Python", "CANoe", "HIL", "ADAS validation", "test automation",
               "requirements analysis"],
    "experience": [{
        "title": "ADAS Validation Engineer",
        "employer": "Fixture Motors",
        "dates": "2020 - Present",
        "details": [
            "Developed HIL test plans and test automation for ADAS features",
            "Analyzed requirements and logged defects",
        ],
    }],
    "education": ["B.S. Mechanical Engineering"],
    "projects": ["ADAS sensor test rig"],
    "certifications": ["Example Safety Certificate"],
    "years_experience": 5,
    "preferences": {
        "target_titles": ["ADAS Validation Engineer"],
        "locations": ["Detroit, MI"],
        "work_modes": ["hybrid"],
    },
}


def write_job_folder(folder: Path, jd_text: str, metadata: dict | None = None) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "job-description.md").write_text(jd_text, encoding="utf-8")
    if metadata is not None:
        (folder / "tailoring.json").write_text(json.dumps(metadata), encoding="utf-8")
    return folder


def run_cli(script: str, *args: str, env: dict):
    return subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "runtime" / script), *args],
        cwd=ROOT, env=env, capture_output=True, text=True, check=False,
    )


class JDAnalysisTests(unittest.TestCase):
    def setUp(self):
        jd_service.clear_analysis_cache()

    def test_complete_jd_extracts_role_required_preferred_constraints(self):
        text = STRONG_JD + (
            "\nEmployment Type: Full-time\n"
            "Authorized to work in the United States without sponsorship.\n"
            "Active security clearance preferred.\n"
            "Must be located in Detroit, MI.\n"
            "Travel up to 10%.\n"
        )
        analysis = jd_service.analyze_job_description(
            text, title="Senior ADAS Validation Engineer", company="Fixture Motors",
            location="Detroit, MI", url="https://example.com/job/1", job_id="J1",
        )
        self.assertEqual(analysis["analysis_completeness"], "complete")
        role = analysis["role"]
        self.assertEqual(role["title"], "Senior ADAS Validation Engineer")
        self.assertEqual(role["company"], "Fixture Motors")
        self.assertEqual(role["location"], "Detroit, MI")
        self.assertEqual(role["work_mode"], "hybrid")
        self.assertEqual(role["seniority"], "senior")
        self.assertEqual(role["url"], "https://example.com/job/1")
        self.assertIn("employment_type", role)
        required = analysis["required"]
        preferred = analysis["preferred"]
        for skill in ("python", "canoe", "hil", "test automation", "adas"):
            self.assertIn(skill, required["skills"], skill)
        self.assertIn("canoe", required["tools"])
        self.assertIn("python", required["tools"])
        self.assertIn("adas validation", required["domain_knowledge"])
        self.assertTrue(required["experience"])
        self.assertTrue(required["education"])
        self.assertTrue(analysis["responsibilities"])
        self.assertIn("canape", preferred["skills"])
        self.assertIn("iso 26262", preferred["skills"])
        constraints = analysis["potential_constraints"]
        self.assertTrue(constraints["work_authorization"])
        self.assertTrue(constraints["sponsorship"])
        self.assertTrue(constraints["clearance"])
        self.assertTrue(constraints["location"])
        self.assertTrue(constraints["travel"])
        self.assertEqual(len(analysis["required"]["skills"]),
                         len(set(analysis["required"]["skills"])))

    def test_mandatory_and_preferred_wording_is_respected(self):
        text = (
            "Requirements:\n"
            "- Python required\n"
            "- CANape is preferred\n"
            "Preferred Qualifications:\n"
            "- Kubernetes is a plus\n"
            "- HIL experience is required\n"
        )
        analysis = jd_service.analyze_job_description(text)
        required_skills = set(analysis["required"]["skills"])
        preferred_skills = set(analysis["preferred"]["skills"])
        self.assertIn("python", required_skills)
        self.assertNotIn("canape", required_skills)
        self.assertIn("canape", preferred_skills)
        self.assertIn("kubernetes", preferred_skills)
        self.assertIn("hil", required_skills)
        self.assertNotIn("hil", preferred_skills)

    def test_missing_and_short_jd_are_incomplete_not_invented(self):
        missing = jd_service.analyze_job_description(
            "", title="ADAS Validation Engineer", company="Fixture Motors"
        )
        self.assertEqual(missing["analysis_completeness"], "missing")
        self.assertFalse(missing["analysis_complete"])
        self.assertEqual(missing["required"]["items"], [])
        self.assertEqual(missing["preferred"]["items"], [])
        self.assertEqual(missing["responsibilities"], [])
        self.assertTrue(missing["analysis_notes"])
        self.assertEqual(missing["role"]["title"], "ADAS Validation Engineer")

        short = jd_service.analyze_job_description("Need a Python tester.")
        self.assertIn(short["analysis_completeness"], ("partial", "complete"))
        self.assertTrue(short["analysis_complete"] is False
                        or "python" in short["required"]["skills"])

        malformed = jd_service.analyze_job_description(None)
        self.assertEqual(malformed["analysis_completeness"], "missing")

    def test_work_mode_location_and_responsibilities_extraction(self):
        remote = jd_service.analyze_job_description(
            "Location: Austin, TX (Remote)\nWhat you'll do:\n"
            "- Build and run HIL tests\n", title="Test Engineer"
        )
        self.assertEqual(remote["role"]["work_mode"], "remote")
        self.assertIn("Austin", remote["role"]["location"])
        self.assertTrue(remote["responsibilities"])
        onsite = jd_service.analyze_job_description(
            "This role is on-site in Detroit, MI.\nMust be located in Detroit, MI.\n"
            "Responsibilities:\n- Create test plans\n"
        )
        self.assertEqual(onsite["role"]["work_mode"], "onsite")
        self.assertIn("Detroit", onsite["role"]["location"])
        unknown = jd_service.analyze_job_description(
            "Requirements:\n- Python\n", title="Validation Engineer"
        )
        self.assertEqual(unknown["role"]["work_mode"], "unknown")
        self.assertEqual(unknown["role"]["employment_type"], "unknown")
        self.assertEqual(unknown["role"]["seniority"], "unknown")

    def test_analysis_cache_returns_isolated_copies(self):
        jd_service.clear_analysis_cache()
        first = jd_service.analyze_job_description(STRONG_JD, title="Test Engineer")
        first["required"]["skills"].append("injected")
        second = jd_service.analyze_job_description(STRONG_JD, title="Test Engineer")
        self.assertNotIn("injected", second["required"]["skills"])
        self.assertEqual(second["analysis_completeness"], "complete")


class CandidateEvidenceTests(unittest.TestCase):
    def test_direct_evidence_from_profile_sections(self):
        evidence = evidence_service.build_candidate_evidence(STRONG_PROFILE)
        self.assertTrue(evidence["usable"])
        for term in ("python", "canoe", "hil", "adas", "test automation"):
            self.assertIn(term, evidence["terms"])
        self.assertIn("adas validation", evidence["domain_terms"])
        self.assertEqual(evidence["experience_years"], 5.0)
        self.assertIn("ADAS Validation Engineer", evidence["titles"])
        self.assertIn("Fixture Motors", evidence["employers"])
        self.assertTrue(evidence["education"])
        self.assertTrue(evidence["certifications"])
        self.assertTrue(evidence["projects"])

    def test_missing_profile_information_is_not_invented(self):
        evidence = evidence_service.build_candidate_evidence({"identity": {"legal_name": "Fixture"}})
        self.assertFalse(evidence["usable"])
        self.assertEqual(evidence["terms"], [])
        self.assertEqual(evidence["education"], [])
        self.assertEqual(evidence["experience"], [])
        self.assertIsNone(evidence["experience_years"])
        self.assertTrue(evidence["warnings"])

        built = evidence_service.build_candidate_evidence(
            {"skills": ["Python"], "experience": []}, resume_text=""
        )
        self.assertEqual(built["terms"], ["python"])
        self.assertEqual(built["education"], [])
        self.assertEqual(built["certifications"], [])

    def test_unconfirmed_review_and_unapproved_answers_are_not_promoted(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "profile"
            profile_service.initialize_profile(root)
            profile_service.save_profile({
                "schema_version": 1,
                "identity": {"legal_name": "Fixture User"},
                "skills": ["Python"],
                "work_authorization": {},
                "preferences": {},
                "education": [], "experience": [], "projects": [], "certifications": [],
            }, root)
            review = root / "career" / "resume" / "resume-review.json"
            review.write_text(json.dumps({
                "confirmed": False,
                "extracted": {"skills": ["Kubernetes", "CANoe"]},
            }), encoding="utf-8")
            banks.initialize(root=root)
            banks.add_question("Synthetic answer with CANape", "CANape", root=root)
            unapproved = evidence_service.load_candidate_evidence(root)
            self.assertIn("python", unapproved["terms"])
            self.assertNotIn("kubernetes", unapproved["terms"])
            self.assertNotIn("canoe", unapproved["terms"])
            self.assertNotIn("canape", unapproved["terms"])
            banks.approve_answer("Synthetic answer with CANape", root=root)
            approved = evidence_service.load_candidate_evidence(root)
            self.assertIn("canape", approved["terms"])
            self.assertNotIn("kubernetes", approved["terms"])


class MatchingTierTests(unittest.TestCase):
    def setUp(self):
        jd_service.clear_analysis_cache()

    def _job(self, text=STRONG_JD, **metadata):
        job = {"jd_text": text, "title": "ADAS Validation Engineer",
               "company": "Fixture Motors", "location": "Detroit, MI",
               "url": "https://example.com/job/1", "job_id": "J1"}
        job.update(metadata)
        return job

    def test_strong_match_is_tier_a_and_explained(self):
        result = matching.evaluate_job(self._job(), profile=STRONG_PROFILE)
        self.assertEqual(result["tier"], "A", result["explanation"])
        self.assertEqual(result["tier_label"], "Strong match")
        self.assertEqual(result["status"], "Complete", result["explanation"])
        self.assertIsNotNone(result["match_score"])
        self.assertTrue(result["strong_matching_qualifications"])
        self.assertTrue(result["score_breakdown"]["required"])
        self.assertIn("Tier A", result["explanation"])
        self.assertIn("Direct support", result["explanation"])
        self.assertEqual(result["job"]["url"], "https://example.com/job/1")
        self.assertFalse(result["hard_constraint"])
        self.assertFalse(result["needs_confirmation"])

    def test_potential_match_is_tier_b(self):
        profile = copy.deepcopy(STRONG_PROFILE)
        profile["skills"] = ["Python", "HIL", "ADAS validation"]
        profile["experience"] = [{
            "title": "ADAS Validation Engineer", "employer": "Fixture Motors",
            "dates": "2020 - Present",
            "details": ["Ran HIL tests for ADAS validation"],
        }]
        result = matching.evaluate_job(self._job(), profile=profile)
        self.assertEqual(result["tier"], "B", result["explanation"])
        self.assertEqual(result["tier_label"], "Potential match")
        self.assertTrue(result["mandatory_requirement_gaps"])
        self.assertIn("Tier B", result["explanation"])

    def test_weak_match_is_tier_c_with_explanation(self):
        profile = {
            "schema_version": 1,
            "skills": ["Marketing", "Copywriting"],
            "experience": [{"title": "Marketing Coordinator", "employer": "Fixture Co",
                            "details": ["Managed campaigns"]}],
            "education": ["B.A. History"],
            "projects": [], "certifications": [],
            "work_authorization": {"status": "US citizen"},
        }
        text = (
            "ADAS Validation Engineer\nRequired Qualifications:\n"
            "- Python and CANoe required\n- HIL validation required\n"
            "- ADAS sensor validation required\n- Bachelor's degree in engineering\n"
        )
        result = matching.evaluate_job(self._job(text=text), profile=profile)
        self.assertEqual(result["tier"], "C", result["explanation"])
        self.assertEqual(result["tier_label"], "Weak match")
        self.assertTrue(result["mandatory_requirement_gaps"])
        self.assertIn("weak", result["explanation"].lower())

    def test_different_title_with_equivalent_responsibilities_is_not_penalized(self):
        same_body = STRONG_JD.split("\n", 1)[1]
        profile = copy.deepcopy(STRONG_PROFILE)
        profile["preferences"]["target_titles"] = ["ADAS Validation Engineer"]
        one = matching.evaluate_job(self._job(), profile=profile)
        other = matching.evaluate_job(
            self._job(same_body, title="Vehicle Test Specialist"), profile=profile
        )
        self.assertEqual(other["tier"], "A", other["explanation"])
        self.assertEqual(other["match_score"], one["match_score"])
        self.assertNotIn("title", " ".join(other["missing_qualifications"]).lower())
        self.assertIn("title_alignment_note", other)

    def test_preferred_gaps_do_not_force_weak_tier(self):
        profile = copy.deepcopy(STRONG_PROFILE)
        result = matching.evaluate_job(self._job(), profile=profile)
        self.assertTrue(result["preferred_qualification_gaps"])
        self.assertEqual(result["tier"], "A")

    def test_missing_mandatory_qualifications_are_reported_honestly(self):
        profile = copy.deepcopy(STRONG_PROFILE)
        profile["skills"] = ["Python"]
        profile["experience"] = [{"title": "ADAS Validation Engineer",
                                  "employer": "Fixture Motors", "details": ["Python scripts"]}]
        result = matching.evaluate_job(self._job(), profile=profile)
        self.assertIn(result["tier"], ("B", "C"))
        self.assertTrue(result["mandatory_requirement_gaps"])
        self.assertNotIn("proof", " ".join(result["mandatory_requirement_gaps"]).lower())

    def test_direct_transferable_partial_and_missing_evidence_distinction(self):
        jd = (
            "Requirements:\n"
            "- Python required\n"
            "- CANoe required\n"
            "- Hardware validation required\n"
            "- Kubernetes required\n"
        )
        profile = {
            "skills": ["Python", "CANalyzer", "validation"],
            "experience": [], "education": [], "projects": [], "certifications": [],
            "work_authorization": {"status": "US citizen"},
        }
        result = matching.evaluate_job(self._job(jd), profile=profile)
        self.assertIn("python", result["strong_matching_qualifications"])
        self.assertTrue(any("canoe" in item for item in result["transferable_experience"]))
        self.assertTrue(any("hardware validation" in item
                            for item in result["partially_matching_qualifications"]))
        self.assertIn("kubernetes", result["missing_qualifications"])
        self.assertIn("kubernetes", result["mandatory_requirement_gaps"])

    def test_unknown_eligibility_is_needs_confirmation_not_inferred(self):
        profile = copy.deepcopy(STRONG_PROFILE)
        profile.pop("work_authorization")
        text = STRONG_JD + (
            "\nAuthorized to work in the United States without sponsorship.\n"
        )
        result = matching.evaluate_job(self._job(text=text), profile=profile)
        self.assertEqual(result["status"], "Needs confirmation", result["explanation"])
        self.assertTrue(result["needs_confirmation"])
        self.assertNotEqual(result["tier"], "C")
        self.assertTrue(result["items_requiring_confirmation"])
        self.assertTrue(any(item["status"] == "needs_confirmation"
                            for item in result["constraint_evaluations"]))

    def test_explicit_no_sponsorship_with_explicit_profile_need_is_hard_block(self):
        profile = copy.deepcopy(STRONG_PROFILE)
        profile["work_authorization"] = {"requires_sponsorship": True}
        text = STRONG_JD + "\nWe are unable to sponsor visas for this role.\n"
        result = matching.evaluate_job(self._job(text=text), profile=profile)
        self.assertTrue(result["hard_constraint"])
        self.assertEqual(result["tier"], "C")
        self.assertTrue(any(item["status"] == "hard_block"
                            for item in result["constraint_evaluations"]))

    def test_clearance_unknown_vs_explicit_contradiction(self):
        text = STRONG_JD + "\nActive security clearance required.\n"
        unknown_profile = copy.deepcopy(STRONG_PROFILE)
        unknown_profile.pop("work_authorization")
        unknown = matching.evaluate_job(self._job(text=text), profile=unknown_profile)
        self.assertEqual(unknown["status"], "Needs confirmation")
        self.assertFalse(unknown["hard_constraint"])
        blocked_profile = copy.deepcopy(STRONG_PROFILE)
        blocked_profile["security_clearance"] = False
        blocked = matching.evaluate_job(self._job(text=text), profile=blocked_profile)
        self.assertTrue(blocked["hard_constraint"])
        self.assertEqual(blocked["tier"], "C")

    def test_preferred_legal_requirement_does_not_hard_block(self):
        profile = copy.deepcopy(STRONG_PROFILE)
        profile["security_clearance"] = False
        text = STRONG_JD + "\nPreferred Qualifications:\n- Active security clearance preferred\n"
        result = matching.evaluate_job(self._job(text=text), profile=profile)
        self.assertFalse(result["hard_constraint"])
        self.assertNotEqual(result["tier"], "C")
        self.assertEqual(result["status"], "Needs confirmation")

    def test_employment_type_is_a_soft_preference(self):
        profile = copy.deepcopy(STRONG_PROFILE)
        profile["preferences"]["employment_types"] = ["full-time"]
        text = STRONG_JD + "\nEmployment Type: Contract\n"
        result = matching.evaluate_job(self._job(text=text), profile=profile)
        self.assertNotEqual(result["tier"], "C")
        self.assertTrue(any("employment type" in item
                            for item in result["preference_mismatches"]))

    def test_employment_type_matching_normalizes_legacy_variants_preserving_custom(self):
        matched_profile = copy.deepcopy(STRONG_PROFILE)
        matched_profile["preferences"]["employment_types"] = [
            "full-time", " full time ", "full_time", "Custom Role",
        ]
        matched = matching.evaluate_job(
            {"jd_text": STRONG_JD + "\nEmployment Type: Full-time\n",
             "title": "ADAS Validation Engineer", "company": "Fixture Motors",
             "location": "Detroit, MI", "url": "https://example.com/job/1"},
            profile=matched_profile,
        )
        self.assertFalse(any("employment type" in item
                             for item in matched["preference_mismatches"]))

        custom = matching.evaluate_job(
            {"jd_text": STRONG_JD + "\nEmployment Type: Custom Role\n",
             "title": "ADAS Validation Engineer", "company": "Fixture Motors",
             "location": "Detroit, MI", "url": "https://example.com/job/1",
             "employment_type": "Custom Role"},
            profile=matched_profile,
        )
        self.assertFalse(any("employment type" in item
                             for item in custom["preference_mismatches"]))

        mismatch = matching.evaluate_job(
            {"jd_text": STRONG_JD + "\nEmployment Type: Contract\n",
             "title": "ADAS Validation Engineer", "company": "Fixture Motors",
             "location": "Detroit, MI", "url": "https://example.com/job/1"},
            profile=matched_profile,
        )
        self.assertTrue(any("employment type" in item
                            for item in mismatch["preference_mismatches"]))

        # A separate single-select preference never rewrites or substitutes for the list.
        single_only = copy.deepcopy(STRONG_PROFILE)
        single_only["preferences"]["employment_types"] = []
        single_only["preferences"]["employment_type_preference"] = "contract"
        result = matching.evaluate_job(
            {"jd_text": STRONG_JD + "\nEmployment Type: Full-time\n",
             "title": "ADAS Validation Engineer", "company": "Fixture Motors",
             "location": "Detroit, MI", "url": "https://example.com/job/1"},
            profile=single_only,
        )
        self.assertFalse(any("employment type" in item
                             for item in result["preference_mismatches"]))

    def test_missing_jd_is_incomplete_not_tier_c(self):
        result = matching.evaluate_job(
            {"title": "ADAS Validation Engineer", "company": "Fixture Motors",
             "url": "https://example.com/missing"},
            profile=STRONG_PROFILE,
        )
        self.assertIsNone(result["tier"])
        self.assertEqual(result["analysis_completeness"], "missing")
        self.assertEqual(result["status"], "Incomplete analysis")
        self.assertIsNone(result["match_score"])
        self.assertIn("not a weak match", result["explanation"].lower())
        self.assertTrue(result["needs_confirmation"])

    def test_incomplete_candidate_profile_does_not_crash(self):
        result = matching.evaluate_job(
            self._job(), profile={"identity": {"legal_name": "Fixture"}},
        )
        self.assertEqual(result["status"], "Needs profile")
        self.assertIsNone(result["tier"])
        self.assertFalse(result["candidate_sources"].get("profile") is False)

    def test_search_result_exposes_no_personal_contact_values(self):
        result = matching.evaluate_job(self._job(), profile=STRONG_PROFILE)
        text = json.dumps(result) + privacy.redact_secrets(result).__str__()
        for value in ("fixture@example.com", "555-010-0100", "Fixture User"):
            self.assertNotIn(value, text)


class WorkAuthorizationMatchingTests(unittest.TestCase):
    def setUp(self):
        jd_service.clear_analysis_cache()

    def _legal(self, profile, category, text, section="required"):
        analysis = {
            "constraint_items": [
                {"category": category, "text": text, "section": section}
            ],
            "potential_constraints": {},
        }
        return matching._legal_constraint_results(analysis, profile)[0]

    def test_canonical_sponsorship_now_and_future_are_distinct(self):
        generic = "We are unable to sponsor visas for this role."
        now_only = "We cannot sponsor visas now for this role."
        future_only = "We cannot sponsor visas in the future for this role."

        both_false = {"work_authorization": {
            "sponsorship_now": False, "sponsorship_future": False,
        }}
        for text in (generic, now_only, future_only):
            result = self._legal(both_false, "sponsorship", text)
            self.assertEqual(result["status"], "satisfied", (text, result))

        now_true = {"work_authorization": {
            "sponsorship_now": True, "sponsorship_future": False,
        }}
        self.assertEqual(self._legal(now_true, "sponsorship", generic)["status"],
                         "hard_block")
        self.assertEqual(self._legal(now_true, "sponsorship", now_only)["status"],
                         "hard_block")

        future_true = {"work_authorization": {
            "sponsorship_now": False, "sponsorship_future": True,
        }}
        self.assertEqual(self._legal(future_true, "sponsorship", future_only)["status"],
                         "hard_block")
        # Current-only requirement is decided by sponsorship_now, not sponsorship_future.
        self.assertEqual(self._legal(future_true, "sponsorship", now_only)["status"],
                         "satisfied")
        self.assertEqual(self._legal(future_true, "sponsorship", generic)["status"],
                         "hard_block")

        partial = {"work_authorization": {"sponsorship_now": False}}
        self.assertEqual(self._legal(partial, "sponsorship", now_only)["status"],
                         "satisfied")
        self.assertEqual(self._legal(partial, "sponsorship", future_only)["status"],
                         "needs_confirmation")
        self.assertEqual(self._legal(partial, "sponsorship", generic)["status"],
                         "needs_confirmation")

        nulls = {"work_authorization": {
            "sponsorship_now": None, "sponsorship_future": None,
        }}
        self.assertEqual(self._legal(nulls, "sponsorship", generic)["status"],
                         "needs_confirmation")

    def test_legacy_aliases_fallback_and_conflicts_fail_closed(self):
        generic = "We are unable to sponsor visas for this role."
        legacy_true = {"work_authorization": {"requires_sponsorship": True}}
        self.assertEqual(self._legal(legacy_true, "sponsorship", generic)["status"],
                         "hard_block")
        for key in ("requires_sponsorship", "sponsorship_required", "needs_sponsorship"):
            for profile in (
                {"work_authorization": {key: True}},
                {"sponsorship_required": True},
            ):
                self.assertEqual(
                    self._legal(profile, "sponsorship", generic)["status"], "hard_block"
                )
        for profile in (
            {"work_authorization": {"requires_sponsorship": False}},
            {"work_authorization": {"sponsorship_required": False}},
            {"work_authorization": {"needs_sponsorship": False}},
            {"sponsorship_required": False},
        ):
            self.assertEqual(
                self._legal(profile, "sponsorship", generic)["status"], "satisfied"
            )

        # Canonical false/false with legacy false agrees and stays satisfied.
        agrees = {"sponsorship_required": False, "work_authorization": {
            "sponsorship_now": False, "sponsorship_future": False,
        }}
        self.assertEqual(self._legal(agrees, "sponsorship", generic)["status"],
                         "satisfied")
        # Canonical false/false with legacy true is ambiguous -> needs confirmation.
        conflict = {"sponsorship_required": True, "work_authorization": {
            "sponsorship_now": False, "sponsorship_future": False,
        }}
        result = self._legal(conflict, "sponsorship", generic)
        self.assertEqual(result["status"], "needs_confirmation")
        self.assertIn("conflict", result["reason"].lower())

        # Canonical true contradicts legacy false -> needs confirmation, not hard block.
        conflict2 = {"work_authorization": {
            "sponsorship_now": True, "requires_sponsorship": False,
        }}
        result = self._legal(conflict2, "sponsorship", generic)
        self.assertEqual(result["status"], "needs_confirmation")
        self.assertIn("conflict", result["reason"].lower())

        # A single canonical false with a conflicting legacy true stays ambiguous.
        conflict3 = {"work_authorization": {
            "sponsorship_now": False, "requires_sponsorship": True,
        }}
        result = self._legal(conflict3, "sponsorship", generic)
        self.assertEqual(result["status"], "needs_confirmation")
        self.assertIn("conflict", result["reason"].lower())

        # Multiple legacy aliases disagreeing fail closed.
        disagree = {"work_authorization": {
            "requires_sponsorship": True, "needs_sponsorship": False,
        }}
        result = self._legal(disagree, "sponsorship", generic)
        self.assertEqual(result["status"], "needs_confirmation")
        self.assertIn("disagree", result["reason"].lower())

        # Invalid canonical value fails closed.
        invalid = {"work_authorization": {"sponsorship_now": "maybe"}}
        result = self._legal(invalid, "sponsorship", generic)
        self.assertEqual(result["status"], "needs_confirmation")
        self.assertIn("invalid", result["reason"].lower())

    def test_nationality_visa_text_and_resume_never_infer_eligibility(self):
        generic_sponsor = "We are unable to sponsor visas for this role."
        work_auth_text = "Authorized to work in the United States without sponsorship."
        for profile in (
            {"work_authorization": {"status": "US citizen"}},
            {"work_authorization": {"status": "Green card holder"}},
            {"work_authorization": {"status": "H-1B visa holder",
                                    "visa_type": "H-1B"}},
            {"work_authorization": {"status": "authorized to work in the US"}},
            {"work_authorization": {}, "resume_text": "US citizen authorized to work"},
        ):
            self.assertEqual(
                self._legal(profile, "sponsorship", generic_sponsor)["status"],
                "needs_confirmation", profile,
            )
            self.assertEqual(
                self._legal(profile, "work_authorization", work_auth_text)["status"],
                "needs_confirmation", profile,
            )
            self.assertEqual(
                self._legal(profile, "work_authorization",
                            "Must be authorized to work in the United States.")["status"],
                "needs_confirmation", profile,
            )

        # Explicit structured current no-sponsorship need is honored for current work auth.
        explicit_now_false = {"work_authorization": {
            "sponsorship_now": False, "sponsorship_future": True,
        }}
        self.assertEqual(
            self._legal(explicit_now_false, "work_authorization",
                        work_auth_text)["status"],
            "satisfied",
        )
        future_required = ("Authorized to work in the United States now and in the "
                           "future without sponsorship.")
        self.assertEqual(
            self._legal(explicit_now_false, "work_authorization",
                        future_required)["status"],
            "hard_block",
        )
        partial_current = {"work_authorization": {
            "sponsorship_now": False, "sponsorship_future": None,
        }}
        self.assertEqual(
            self._legal(partial_current, "work_authorization",
                        future_required)["status"],
            "needs_confirmation",
        )
        # Non-no-sponsorship generic authorization stays conservative across stated periods.
        self.assertEqual(
            self._legal({"work_authorization": {"sponsorship_now": True}},
                        "work_authorization",
                        "Must be authorized to work in the United States.")["status"],
            "needs_confirmation",
        )
        self.assertEqual(
            self._legal(explicit_now_false, "work_authorization",
                        "Must be authorized to work now and in the future.")["status"],
            "needs_confirmation",
        )
        both_false = {"work_authorization": {
            "sponsorship_now": False, "sponsorship_future": False,
        }}
        self.assertEqual(
            self._legal(both_false, "work_authorization",
                        "Must be authorized to work now and in the future.")["status"],
            "satisfied",
        )
        # Positive sponsorship availability statement stays conservative.
        self.assertEqual(
            self._legal({"work_authorization": {"sponsorship_now": True}},
                        "sponsorship", "Visa sponsorship is available for this role.")["status"],
            "needs_confirmation",
        )
        # Preferred legal constraint never hard-blocks.
        preferred = self._legal(
            {"work_authorization": {"sponsorship_now": True}},
            "sponsorship",
            "Preferred Qualifications: unable to sponsor visas",
            section="preferred",
        )
        self.assertEqual(preferred["status"], "needs_confirmation")

    def _job(self, text=STRONG_JD, **metadata):
        job = {"jd_text": text, "title": "ADAS Validation Engineer",
               "company": "Fixture Motors", "location": "Detroit, MI",
               "url": "https://example.com/job/1", "job_id": "J1"}
        job.update(metadata)
        return job

    def test_evaluate_job_honors_canonical_sponsorship(self):
        weak_profile = copy.deepcopy(STRONG_PROFILE)
        weak_profile["work_authorization"] = {
            "sponsorship_now": False, "sponsorship_future": False,
        }
        text = STRONG_JD + "\nWe are unable to sponsor visas for this role.\n"
        result = matching.evaluate_job(self._job(text=text), profile=weak_profile)
        self.assertFalse(result["hard_constraint"])
        legal = [item for item in result["constraint_evaluations"]
                 if item["category"] in ("sponsorship", "work_authorization")]
        self.assertTrue(legal)
        self.assertTrue(all(item["status"] == "satisfied" for item in legal))

        blocked_profile = copy.deepcopy(STRONG_PROFILE)
        blocked_profile["work_authorization"] = {"sponsorship_now": True}
        blocked = matching.evaluate_job(self._job(text=text), profile=blocked_profile)
        self.assertTrue(blocked["hard_constraint"])
        self.assertEqual(blocked["tier"], "C")


class ScoringAndRankingTests(unittest.TestCase):
    def setUp(self):
        jd_service.clear_analysis_cache()

    def test_score_is_reproducible_and_explainable(self):
        one = matching.evaluate_job({"jd_text": STRONG_JD, "title": "ADAS Validation Engineer",
                                     "company": "Fixture Motors"}, profile=STRONG_PROFILE)
        two = matching.evaluate_job({"jd_text": STRONG_JD, "title": "ADAS Validation Engineer",
                                     "company": "Fixture Motors"}, profile=STRONG_PROFILE)
        self.assertEqual(one["match_score"], two["match_score"])
        self.assertEqual(one["tier"], two["tier"])
        breakdown = one["score_breakdown"]
        self.assertIn("required", breakdown)
        self.assertIn("preferred", breakdown)
        self.assertEqual(breakdown["final_score"], one["match_score"])
        self.assertEqual(breakdown["weights"], matching.REQUIRED_COMPONENT_WEIGHTS)
        self.assertIn("required_coverage", breakdown)

    def test_duplicate_keywords_and_long_jd_do_not_inflate_score(self):
        base_jd = (
            "ADAS Validation Engineer\nRequired Qualifications:\n"
            "- Python required\n- CANoe required\n- HIL required\n"
            "Responsibilities:\n- Develop HIL tests\n"
        )
        repeated_jd = base_jd.replace(
            "- Python required", "- Python required\n- Python required\n- Python required"
        ) + "\nAbout Us:\n" + ("We are a growing automotive company. " * 80)
        base = matching.evaluate_job({"jd_text": base_jd, "title": "ADAS Validation Engineer"},
                                     profile=STRONG_PROFILE)
        repeated = matching.evaluate_job(
            {"jd_text": repeated_jd, "title": "ADAS Validation Engineer"}, profile=STRONG_PROFILE
        )
        self.assertEqual(repeated["score_breakdown"]["required"]["skills"]["counts"]["direct"],
                         len(repeated["jd_analysis"]["required"]["skills"]))
        self.assertEqual(repeated["jd_analysis"]["required"]["skills"].count("python"), 1)
        self.assertLessEqual(repeated["match_score"], base["match_score"] + 1)
        self.assertLessEqual(repeated["jd_analysis"]["required"]["skills"].count("python"), 1)

    def test_preference_mismatch_reduces_score_without_hard_elimination(self):
        matched = matching.evaluate_job(
            {"jd_text": STRONG_JD, "title": "ADAS Validation Engineer",
             "location": "Detroit, MI"}, profile=STRONG_PROFILE
        )
        mismatched_profile = copy.deepcopy(STRONG_PROFILE)
        mismatched_profile["preferences"] = {
            "locations": ["Austin, TX"], "work_modes": ["onsite"],
            "target_titles": ["ADAS Validation Engineer"],
        }
        mismatched = matching.evaluate_job(
            {"jd_text": STRONG_JD, "title": "ADAS Validation Engineer",
             "location": "Detroit, MI"}, profile=mismatched_profile
        )
        self.assertEqual(matched["tier"], "A")
        self.assertEqual(mismatched["tier"], "A")
        self.assertLess(mismatched["match_score"], matched["match_score"])
        self.assertTrue(mismatched["preference_mismatches"])

    def test_explicit_hard_exclusion_is_tier_c(self):
        profile = copy.deepcopy(STRONG_PROFILE)
        profile["preferences"]["hard_exclusions"] = ["security clearance"]
        text = STRONG_JD + "\nActive security clearance required.\n"
        result = matching.evaluate_job({"jd_text": text, "title": "ADAS Validation Engineer"},
                                       profile=profile)
        self.assertTrue(result["hard_constraint"])
        self.assertEqual(result["tier"], "C")

    def test_tier_ranking_order_and_configurable_filters_preserve_omitted(self):
        weak_profile = {
            "skills": ["Marketing"], "experience": [], "education": [], "projects": [],
            "certifications": [], "work_authorization": {"status": "US citizen"},
        }
        jobs = [
            {"jd_text": STRONG_JD, "title": "ADAS Validation Engineer",
             "company": "Fixture Motors", "url": "https://example.com/a"},
            {"jd_text": "Requirements:\n- Python and CANoe required\n- HIL required\n"
                        "- ADAS validation required\n- Kubernetes required\n"
                        "- Rust required\n",
             "title": "ADAS Validation Engineer", "company": "Fixture Motors",
             "url": "https://example.com/b"},
            {"jd_text": "Requirements:\n- Welding and plumbing required\n",
             "title": "Operator", "company": "Fixture Co",
             "url": "https://example.com/c"},
        ]
        ranked = matching.rank_jobs(jobs[:2], profile=STRONG_PROFILE)
        self.assertEqual([item["tier"] for item in ranked], ["A", "B"])
        self.assertGreater(ranked[0]["match_score"], ranked[1]["match_score"])
        self.assertEqual(ranked[0]["rank"], 1)
        self.assertIn("ranking", ranked[0])
        report = matching.rank_jobs_report(
            jobs[:1] + [{"jd_text": "", "title": "No JD", "company": "Fixture",
                         "url": "https://example.com/nojd"}],
            profile=STRONG_PROFILE, tiers={"A"},
        )
        self.assertEqual(len(report["ranked"]), 1)
        self.assertEqual(len(report["omitted"]), 1)
        self.assertEqual(report["omitted"][0]["status"], "Incomplete analysis")
        self.assertEqual(report["filters"]["tiers"], {"A"})
        full = matching.rank_jobs_report(jobs[:1], profile=STRONG_PROFILE)
        self.assertEqual(full["ranked"][0]["job"]["url"], "https://example.com/a")
        self.assertTrue(full["ranking_explanation"])
        self.assertIn("Tier", full["ranking_explanation"][0])

    def test_rank_jobs_default_keeps_lower_tiers_and_incomplete(self):
        jobs = [
            {"jd_text": STRONG_JD, "title": "ADAS Validation Engineer",
             "company": "Fixture Motors"},
            {"jd_text": "", "title": "No JD", "company": "Fixture"},
        ]
        ranked = matching.rank_jobs(jobs, profile=STRONG_PROFILE)
        self.assertEqual(len(ranked), 2)
        self.assertEqual(ranked[0]["tier"], "A")
        self.assertIsNone(ranked[1]["tier"])
        self.assertIn("not a weak match", ranked[1]["explanation"].lower())

    def test_matching_does_not_touch_tracker_and_tracker_stays_valid(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "profile"
            profile_service.initialize_profile(root)
            tracker_service.initialize_tracker(root)
            tracker_file = root / "applications" / "tracker" / "applications.xlsx"
            before = tracker_file.read_bytes()
            matching.evaluate_job(
                {"jd_text": STRONG_JD, "title": "ADAS Validation Engineer"},
                profile=STRONG_PROFILE,
            )
            self.assertEqual(tracker_file.read_bytes(), before)
            self.assertEqual(tracker_service.validate_tracker(root)["status"], "Ready")


class DiscoveryAndCliTests(unittest.TestCase):
    def test_scanner_preserves_policy_and_supports_adjacent_review(self):
        self.assertIsNone(fresh_scan.in_scope("Senior ADAS Validation Engineer"))
        self.assertIsNotNone(fresh_scan.in_scope("Software Engineer"))
        self.assertEqual(fresh_scan.classify_title("ADAS Validation Engineer")["scope"],
                         "primary")
        self.assertEqual(fresh_scan.classify_title("ADAS Validation Manager")["scope"],
                         "excluded")
        self.assertEqual(fresh_scan.classify_title("Systems Engineer")["scope"], "adjacent")
        self.assertEqual(fresh_scan.classify_title("Sales Representative")["scope"], "excluded")

    def test_cli_analyze_evaluate_rank_and_profile_isolation(self):
        default_profile_existed = (ROOT / "my_profile").exists()
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "profile"
            profile_service.initialize_profile(root)
            saved = profile_service.save_profile(copy.deepcopy(STRONG_PROFILE), root)
            self.assertTrue(saved["ok"], saved)
            env = {**os.environ, "JOB_AGENT_PROFILE_DIR": str(root),
                   "PYTHONDONTWRITEBYTECODE": "1"}
            jd_path = Path(temp_dir) / "jd.md"
            jd_path.write_text(STRONG_JD, encoding="utf-8")
            analyzed = run_cli("match_job.py", "analyze", "--jd", str(jd_path),
                               "--title", "ADAS Validation Engineer", env=env)
            self.assertEqual(analyzed.returncode, 0, analyzed.stderr)
            self.assertEqual(json.loads(analyzed.stdout)["analysis_completeness"], "complete")
            evaluated = run_cli(
                "match_job.py", "evaluate", "--jd", str(jd_path),
                "--title", "ADAS Validation Engineer", "--company", "Fixture Motors",
                env=env,
            )
            self.assertEqual(evaluated.returncode, 0, evaluated.stderr)
            payload = json.loads(evaluated.stdout)
            self.assertEqual(payload["tier"], "A")
            self.assertEqual(payload["status"], "Complete")
            folder = write_job_folder(
                Path(temp_dir) / "job", STRONG_JD,
                {"title": "ADAS Validation Engineer", "company": "Fixture Motors",
                 "url": "https://example.com/ranked"},
            )
            ranked = run_cli("match_job.py", "rank", "--job-folder", str(folder), env=env)
            self.assertEqual(ranked.returncode, 0, ranked.stderr)
            report = json.loads(ranked.stdout)
            self.assertEqual(report["ranked"][0]["job"]["url"],
                             "https://example.com/ranked")
            self.assertEqual((ROOT / "my_profile").exists(), default_profile_existed)

    def test_service_evaluate_loads_profile_from_explicit_root(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "profile"
            profile_service.initialize_profile(root)
            saved = profile_service.save_profile(copy.deepcopy(STRONG_PROFILE), root)
            self.assertTrue(saved["ok"], saved)
            result = matching.evaluate_job(
                {"jd_text": STRONG_JD, "title": "ADAS Validation Engineer",
                 "company": "Fixture Motors"}, root=root,
            )
            self.assertEqual(result["tier"], "A", result["explanation"])
            self.assertTrue(result["candidate_sources"]["profile"])

    def test_cli_missing_jd_folder_is_incomplete(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "profile"
            folder = Path(temp_dir) / "job"
            folder.mkdir()
            env = {**os.environ, "JOB_AGENT_PROFILE_DIR": str(root),
                   "PYTHONDONTWRITEBYTECODE": "1"}
            result = run_cli("match_job.py", "evaluate", "--job-folder", str(folder), env=env)
            self.assertEqual(result.returncode, 0, result.stderr)
            payload = json.loads(result.stdout)
            self.assertEqual(payload["analysis_completeness"], "missing")
            self.assertEqual(payload["status"], "Incomplete analysis")


if __name__ == "__main__":
    unittest.main()
