"""End-to-end Phase 6 workflow integration tests using isolated temporary profiles."""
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
from datetime import date, timedelta
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
for sub in ("scripts", "scripts/runtime", "scripts/scan", "scripts/tailoring"):
    path = str(ROOT / sub)
    if path not in sys.path:
        sys.path.insert(0, path)

import profile_paths  # noqa: E402
from services import (  # noqa: E402
    answer_bank_service as banks,
    profile_service,
    tracker_service,
    workflow_service as wf,
)

TODAY = date(2026, 12, 14)

STRONG_JD = """ADAS Validation Engineer
Fixture Motors - Detroit, MI (Hybrid)
Required Qualifications:
- 3+ years of experience in ADAS validation
- Python and CANoe required
- HIL testing and test automation required
- Analyze requirements and log defects
- Bachelor's degree in engineering
Preferred Qualifications:
- CANape preferred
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

COMPANIES_MD = (
    "# Target Companies\n\n"
    "| # | Company | Sector | Careers URL | ATS |\n"
    "|---|---|---|---|---|\n"
    "| 1 | Fixture Motors | Automotive | https://example.com/jobs | Workday |\n"
)


def make_root(temp_dir: str, profile: dict | None = None, tracker: bool = True) -> Path:
    root = Path(temp_dir) / "profile"
    profile_service.initialize_profile(root)
    saved = profile_service.save_profile(copy.deepcopy(profile or STRONG_PROFILE), root)
    assert saved["ok"], saved
    (root / "career" / "preferences" / "companies.md").write_text(
        COMPANIES_MD, encoding="utf-8"
    )
    banks.initialize(root=root)
    if tracker:
        tracker_service.initialize_tracker(root)
    return root


def posting(title="ADAS Validation Engineer", company="Fixture Motors",
            posted=TODAY.isoformat(), url="https://example.com/job/1",
            job_id="J1", jd_text=STRONG_JD, **extra) -> dict:
    item = {
        "title": title, "company": company, "location": "Detroit, MI",
        "posted": posted, "url": url, "job_id": job_id,
        "source": "fixture-scanner", "jd_text": jd_text,
    }
    item.update(extra)
    return item


def fake_builder(folder, root):
    folder = Path(folder)
    resume = folder / "Fixture_User_Resume.pdf"
    cover = folder / "Fixture_User_CoverLetter.pdf"
    resume.write_bytes(b"%PDF-fixture-resume")
    cover.write_bytes(b"%PDF-fixture-cover")
    generated_resume = profile_paths.generated_resumes(root) / folder.name / resume.name
    generated_cover = profile_paths.generated_cover_letters(root) / folder.name / cover.name
    generated_resume.parent.mkdir(parents=True, exist_ok=True)
    generated_cover.parent.mkdir(parents=True, exist_ok=True)
    generated_resume.write_bytes(resume.read_bytes())
    generated_cover.write_bytes(cover.read_bytes())
    return {"ok": True, "generated_files": [str(resume), str(cover),
                                             str(generated_resume), str(generated_cover)]}


def valid_tailoring_config(folder: Path) -> dict:
    return {
        "key": "fixture_job",
        "folder": folder.name,
        "summary": "ADAS validation engineer with Python, CANoe, HIL test and test automation.",
        "skills": [["Tools", "Python, CANoe"], ["Validation", "HIL, ADAS validation"]],
        "project_order": [],
        "cover_paras": ["Fixture cover letter based on verified ADAS validation experience."],
        "cover_company": "Fixture Motors",
        "cover_addr": "Detroit, MI",
    }


def prepare_selected(root: Path, key: str, *, render=False, builder=None,
                     config=None) -> dict:
    selected = wf.select_opportunity(root, key)
    assert selected["ok"], selected
    folder = Path(selected["folder"])
    if config is not None:
        (folder / "tailoring.json").write_text(json.dumps(config), encoding="utf-8")
    return wf.prepare_resume(root, key, render=render, builder=builder)


def ready_for_submission(temp_dir: str, profile: dict | None = None,
                         jd_text: str = STRONG_JD, tracker: bool = True):
    root = make_root(temp_dir, profile=profile, tracker=tracker)
    discovered = wf.discover_jobs(
        root, [posting(jd_text=jd_text)], today=TODAY
    )
    key = discovered["opportunities"][0]["workflow_key"]
    selected = wf.select_opportunity(root, key)
    folder = Path(selected["folder"])
    (folder / "tailoring.json").write_text(
        json.dumps(valid_tailoring_config(folder)), encoding="utf-8"
    )
    prepared = wf.prepare_resume(root, key, builder=fake_builder)
    assert prepared["ok"], prepared
    assert wf.approve_resume(root, key, approve=True)["ok"]
    assert wf.mark_questions_reviewed(root, key, confirm=True)["ok"]
    return root, key, folder


def run_cli(script: str, *args: str, env: dict):
    return subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "runtime" / script), *args],
        cwd=ROOT, env=env, capture_output=True, text=True, check=False,
    )


class DiscoveryAndRankingTests(unittest.TestCase):
    def test_end_to_end_discovery_filters_ranks_and_preserves_sources(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            tracker_service.add_application(
                "Fixture Motors", "ADAS Validation Engineer", root=root,
                job_id="DUP1", status="Applied",
            )
            postings = [
                posting(),
                posting(title="Systems Engineer", url="https://example.com/job/2",
                        job_id="J2", jd_text=""),
                posting(title="ADAS Validation Engineer", company="Unapproved Co",
                        url="https://example.com/job/3", job_id="J3"),
                posting(posted=(TODAY - timedelta(days=30)).isoformat(),
                        url="https://example.com/job/4", job_id="J4"),
                posting(url="https://example.com/job/dup", job_id="DUP1"),
                posting(title="Operator", url="https://example.com/job/5", job_id="J5",
                        jd_text="Requirements:\n- Welding required\n"),
            ]
            result = wf.discover_jobs(
                root, postings, include_adjacent=True, today=TODAY, max_days=7
            )
            self.assertTrue(result["ok"])
            by_url = {item["job"]["url"]: item for item in result["opportunities"]}
            self.assertIn("https://example.com/job/1", by_url)
            self.assertEqual(by_url["https://example.com/job/1"]["tier"], "A")
            self.assertEqual(by_url["https://example.com/job/1"]["workflow_state"],
                             "Ready for review")
            self.assertEqual(by_url["https://example.com/job/1"]["job"]["source"],
                             "fixture-scanner")
            self.assertEqual(by_url["https://example.com/job/1"]["job"]["url"],
                             "https://example.com/job/1")
            # Missing JD is incomplete, not a weak match, and not silently hidden.
            self.assertIn("https://example.com/job/2", by_url)
            self.assertIsNone(by_url["https://example.com/job/2"]["tier"])
            self.assertEqual(by_url["https://example.com/job/2"]["analysis_completeness"],
                             "missing")
            self.assertEqual(by_url["https://example.com/job/2"]["workflow_state"],
                             "Discovered")
            reasons = " | ".join(item["reason"] for item in result["filtered"])
            self.assertIn("company not in approved list", reasons)
            self.assertIn("older than 7 days", reasons)
            self.assertIn("duplicate", reasons)
            self.assertIn("title excluded", reasons)

            no_adjacent = wf.discover_jobs(
                root, [posting(title="Systems Engineer", url="https://example.com/job/2",
                               job_id="J2", jd_text="")],
                include_adjacent=False, today=TODAY,
            )
            self.assertEqual(no_adjacent["opportunities"], [])
            self.assertIn("adjacent-title", " | ".join(
                item["reason"] for item in no_adjacent["filtered"]
            ))

            # Attaching a complete JD re-evaluates and resumes without losing other work.
            key = next(item["workflow_key"] for item in result["opportunities"]
                       if item["job"]["url"] == "https://example.com/job/2")
            attached = wf.attach_job_description(root, key, jd_text=STRONG_JD)
            self.assertTrue(attached["ok"])
            self.assertEqual(attached["match"]["tier"], "A")
            self.assertEqual(attached["workflow_state"], "Ready for review")

    def test_exclusions_and_unknown_dates_are_configurable(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            profile = copy.deepcopy(STRONG_PROFILE)
            profile["preferences"]["exclusions"] = ["Manager"]
            profile["preferences"]["hard_exclusions"] = ["clearance"]
            root = make_root(temp_dir, profile=profile)
            postings = [
                posting(title="ADAS Validation Manager", job_id="M1"),
                posting(title="ADAS Validation Engineer", job_id="E1",
                        jd_text=STRONG_JD + "\nActive security clearance required.\n"),
                posting(title="ADAS Validation Engineer", job_id="X1", posted=None),
            ]
            result = wf.discover_jobs(root, postings, today=TODAY, require_fresh=True)
            self.assertEqual(result["opportunities"], [])
            reasons = " | ".join(item["reason"] for item in result["filtered"])
            self.assertIn("configured exclusion", reasons)
            self.assertIn("unknown posting date", reasons)

    def test_scanner_and_jd_fetcher_partial_failure_keep_completed_work(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            def fetcher(job):
                if job.get("job_id") == "GOOD":
                    return STRONG_JD
                raise RuntimeError("portal unavailable for JD")
            postings = [
                posting(job_id="GOOD", url="https://example.com/good", jd_text=None),
                posting(job_id="FAIL", url="https://example.com/fail", jd_text=None),
            ]
            result = wf.discover_jobs(
                root, postings, today=TODAY, jd_fetcher=fetcher
            )
            self.assertTrue(result["ok"])
            self.assertEqual(len(result["opportunities"]), 2)
            by_url = {item["job"]["url"]: item for item in result["opportunities"]}
            self.assertEqual(by_url["https://example.com/good"]["tier"], "A")
            self.assertEqual(by_url["https://example.com/fail"]["status"],
                             "Incomplete analysis")
            self.assertTrue(result["warnings"])
            state = wf.load_workflow_state(root)
            self.assertEqual(state["opportunities"][
                by_url["https://example.com/good"]["workflow_key"]]["state"],
                "Ready for review")

    def test_missing_profile_is_handled_with_readiness_guidance(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "empty-profile"
            profile_service.initialize_profile(root)
            result = wf.discover_jobs(
                root, [posting()], today=TODAY, companies=["Fixture Motors"]
            )
            self.assertTrue(result["ok"])
            self.assertTrue(result["warnings"])
            self.assertEqual(result["opportunities"][0]["status"], "Needs profile")
            self.assertIsNone(result["opportunities"][0]["tier"])


class OpportunityReviewTests(unittest.TestCase):
    def test_review_output_contains_required_fields_and_ranking(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            postings = [
                posting(url="https://example.com/weak", job_id="W1",
                        jd_text="Requirements:\n- Kubernetes required\n- Rust required\n"
                                "- Terraform required\n"),
                posting(url="https://example.com/strong", job_id="A1"),
                posting(url="https://example.com/missing", job_id="I1", jd_text=""),
                posting(url="https://example.com/potential", job_id="B1",
                        jd_text="Requirements:\n- Python and CANoe required\n"
                                "- ADAS validation required\n- Kubernetes required\n"
                                "- Rust required\n"),
            ]
            wf.discover_jobs(root, postings, today=TODAY)
            report = wf.review_opportunities(root)
            self.assertEqual([item["tier"] for item in report["ranked"]],
                             ["A", "B", "C", None])
            required_fields = {
                "title", "company", "location", "work_mode", "url", "tier",
                "match_score", "analysis_completeness", "strong_matching_qualifications",
                "transferable_experience", "mandatory_requirement_gaps",
                "preferred_qualification_gaps", "items_requiring_confirmation",
                "ranking_reason", "explanation", "workflow_key", "workflow_state",
            }
            for item in report["ranked"]:
                self.assertTrue(required_fields <= set(item), required_fields - set(item))
            strong = report["ranked"][0]
            self.assertEqual(strong["url"], "https://example.com/strong")
            self.assertIn("Tier A", strong["explanation"])
            text = report["text"]
            for marker in ("https://example.com/strong", "https://example.com/missing",
                           "Tier:", "Ranking:", "Preferred gaps"):
                self.assertIn(marker, text)
            self.assertIn("https://example.com/weak", text)

            filtered = wf.review_opportunities(root, tiers={"A"})
            self.assertEqual(len(filtered["ranked"]), 1)
            self.assertEqual(len(filtered["omitted"]), 3)
            self.assertTrue(all(item["reason"] for item in filtered["omitted"]))

            key = strong["workflow_key"]
            inspected = wf.inspect_opportunity(root, key)
            self.assertTrue(inspected["ok"])
            self.assertEqual(inspected["job"]["url"], "https://example.com/strong")
            self.assertIn("score_breakdown", inspected["match"])
            self.assertIn("jd_analysis", inspected["match"])
            self.assertTrue(inspected["history"])
            self.assertFalse(wf.inspect_opportunity(root, "missing-key")["ok"])


class ResumeTailoringWorkflowTests(unittest.TestCase):
    def test_brief_validation_invented_terms_and_generation_flow(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            master = profile_paths.resume_dir(root) / "master_resume.docx"
            master_bytes = b"confirmed-master-resume-bytes"
            master.write_bytes(master_bytes)
            discovered = wf.discover_jobs(root, [posting()], today=TODAY)
            key = discovered["opportunities"][0]["workflow_key"]
            score_before = discovered["opportunities"][0]["match_score"]
            selected = wf.select_opportunity(root, key)
            self.assertTrue(selected["ok"])
            folder = Path(selected["folder"])
            self.assertTrue((folder / "job-description.md").is_file())
            self.assertTrue((folder / "match-analysis.json").is_file())

            no_config = wf.prepare_resume(root, key, render=False)
            self.assertFalse(no_config["ok"])
            self.assertEqual(no_config["status"], "Needs tailoring config")
            brief = json.loads(Path(no_config["artifacts"]["tailoring_brief"]).read_text(
                encoding="utf-8"))
            self.assertIn("Python", brief["verified_evidence"]["skills"])
            self.assertTrue(brief["rules"])

            bad_config = valid_tailoring_config(folder)
            bad_config["skills"].append(["Invented", "Kubernetes"])
            (folder / "tailoring.json").write_text(json.dumps(bad_config), encoding="utf-8")
            blocked = wf.prepare_resume(root, key, builder=fake_builder)
            self.assertFalse(blocked["ok"])
            self.assertIn("unsupported", blocked["error"])
            self.assertIn("kubernetes", blocked["unsupported_terms"])
            self.assertEqual(Path(master).read_bytes(), master_bytes)

            valid = valid_tailoring_config(folder)
            (folder / "tailoring.json").write_text(json.dumps(valid), encoding="utf-8")
            fake_called = []

            def builder(folder_arg, root_arg):
                fake_called.append((folder_arg, root_arg))
                return fake_builder(folder_arg, root_arg)

            prepared = wf.prepare_resume(root, key, builder=builder)
            self.assertTrue(prepared["ok"], prepared)
            self.assertEqual(prepared["workflow_state"], "Resume prepared")
            self.assertTrue(fake_called)
            self.assertEqual(Path(master).read_bytes(), master_bytes)
            for path in prepared["generated_files"]:
                self.assertTrue(Path(path).is_file())
            generated_resume = (profile_paths.generated_resumes(root) / folder.name /
                                 "Fixture_User_Resume.pdf")
            self.assertTrue(generated_resume.is_file())
            self.assertEqual(Path(master).read_bytes(), master_bytes)
            # Tailoring cannot inflate the match result or overwrite the master.
            inspected = wf.inspect_opportunity(root, key)
            self.assertEqual(inspected["match"]["match_score"], score_before)
            self.assertFalse(wf.approve_resume(root, key, approve=False)["ok"])
            approved = wf.approve_resume(root, key, approve=True)
            self.assertTrue(approved["ok"])
            self.assertTrue(approved["resume_reviewed"])

    def test_resume_generation_failure_is_resumable(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            discovered = wf.discover_jobs(root, [posting()], today=TODAY)
            key = discovered["opportunities"][0]["workflow_key"]
            selected = wf.select_opportunity(root, key)
            folder = Path(selected["folder"])
            (folder / "tailoring.json").write_text(
                json.dumps(valid_tailoring_config(folder)), encoding="utf-8"
            )
            failed = wf.prepare_resume(
                root, key,
                builder=lambda folder_arg, root_arg: {"ok": False, "error": "renderer missing"},
            )
            self.assertFalse(failed["ok"])
            self.assertEqual(failed["status"], "Resume generation failed")
            self.assertEqual(failed["workflow_state"], "Ready for review")
            retry = wf.prepare_resume(root, key, builder=fake_builder)
            self.assertTrue(retry["ok"])
            self.assertEqual(retry["workflow_state"], "Resume prepared")
            self.assertTrue((folder / "Fixture_User_Resume.pdf").is_file())


class AnswerBankWorkflowTests(unittest.TestCase):
    def test_approved_unapproved_low_relevance_new_edit_revoke_and_restricted(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            discovered = wf.discover_jobs(root, [posting()], today=TODAY)
            key = discovered["opportunities"][0]["workflow_key"]

            # Approved relevant answer is proposed with its source.
            banks.add_question("Willing to relocate?", "Yes", root=root)
            banks.approve_answer("Willing to relocate?", root=root)
            reviewed = wf.review_question(root, key, "Are you willing to relocate?")
            self.assertEqual(reviewed["status"], "approved")
            self.assertTrue(reviewed["auto_reusable"])
            self.assertFalse(reviewed["requires_user_confirmation"])
            self.assertEqual(reviewed["proposed_answer"], "Yes")
            self.assertEqual(reviewed["source"]["type"], "answer_bank")
            self.assertEqual(reviewed["source"]["question"], "Willing to relocate?")

            # Unapproved keyword overlap is never silently reused.
            banks.add_question("Do you have a driver's license?", "Yes", root=root)
            unapproved = wf.review_question(root, key, "Do you have a driver's license?")
            self.assertEqual(unapproved["status"], "needs_confirmation")
            self.assertTrue(unapproved["requires_user_confirmation"])
            self.assertFalse(unapproved["auto_reusable"])

            # Approved but below relevance threshold is not silently reused.
            banks.add_question("Do you know Python?", "Yes", root=root)
            banks.approve_answer("Do you know Python?", root=root)
            low = wf.review_question(root, key, "Do you know Python and Kubernetes?")
            self.assertEqual(low["status"], "needs_confirmation")
            self.assertFalse(low["auto_reusable"])
            self.assertTrue(low["requires_user_confirmation"])

            # Per-application answer workflow never creates global Answer Bank entries.
            bank_before = copy.deepcopy(banks.list_answers(root=root))
            saved = wf.save_question_answer(
                root, key, "Are you willing to travel?", "Occasionally", approve=False
            )
            self.assertTrue(saved["ok"])
            self.assertEqual(saved["status"], "needs_review")
            self.assertEqual(saved["scope"], "application")
            self.assertFalse(saved["stored_in_answer_bank"])
            self.assertFalse(any(
                item["question"] == "Are you willing to travel?"
                for item in banks.list_answers(root=root)
            ))
            approved = wf.approve_question_answer(root, key, "Are you willing to travel?")
            self.assertEqual(approved["status"], "approved")
            self.assertEqual(approved["record"]["proposed_answer"], "Occasionally")
            edited = wf.edit_question_answer(
                root, key, "Are you willing to travel?", "Up to 10 percent"
            )
            self.assertEqual(edited["status"], "needs_review")
            self.assertEqual(edited["record"]["proposed_answer"], "Up to 10 percent")
            revoked = wf.approve_question_answer(
                root, key, "Are you willing to travel?", approve=False
            )
            self.assertEqual(revoked["status"], "needs_review")
            self.assertEqual(banks.list_answers(root=root), bank_before)

            # Restricted/legal question requires explicit per-use confirmation; global bank
            # is never created, updated, approved, or deleted by workflow actions.
            restricted = wf.review_question(
                root, key, "Do you require visa sponsorship?"
            )
            self.assertEqual(restricted["status"], "restricted")
            self.assertTrue(restricted["requires_user_confirmation"])
            self.assertFalse(restricted["auto_reusable"])
            saved_restricted = wf.save_question_answer(
                root, key, "Do you require visa sponsorship?", "No", approve=True
            )
            self.assertEqual(saved_restricted["status"], "restricted")
            self.assertEqual(saved_restricted["answer_bank"]["status"], "restricted")
            self.assertFalse(saved_restricted["stored_in_answer_bank"])
            approved_sensitive_record = wf.approve_question_answer(
                root, key, "Do you require visa sponsorship?"
            )
            self.assertTrue(approved_sensitive_record["ok"])
            self.assertEqual(approved_sensitive_record["status"], "approved")
            self.assertFalse(approved_sensitive_record["record"]["auto_reusable"])
            restricted_entries = banks.list_answers(root=root, status="restricted")
            self.assertFalse(any(item["question"] == "Do you require visa sponsorship?"
                                 for item in restricted_entries))
            refused = wf.confirm_question_for_job(
                root, key, "Do you require visa sponsorship?", approve=False
            )
            self.assertFalse(refused["ok"])
            confirmed = wf.confirm_question_for_job(
                root, key, "Do you require visa sponsorship?", approve=True
            )
            self.assertTrue(confirmed["ok"])
            self.assertEqual(confirmed["status"], "confirmed_for_job")
            self.assertEqual(confirmed["answer_bank_status"], "restricted")
            self.assertEqual(confirmed["answer"], "No")
            self.assertEqual(banks.list_answers(root=root), bank_before)

            report = wf.submission_review(root, key)
            self.assertFalse(report["ready_for_submission"])
            self.assertTrue(report["blockers"])

    def test_application_question_actions_never_mutate_global_answer_bank(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            discovered = wf.discover_jobs(root, [
                posting(job_id="J1", url="https://example.com/job/1"),
                posting(job_id="J2", url="https://example.com/job/2", location="Austin, TX"),
            ], today=TODAY)
            keys = [item["workflow_key"] for item in discovered["opportunities"]]
            self.assertEqual(len(keys), 2)
            key1, key2 = keys

            # Existing user-entered global Answer Bank entries remain read-only suggestions.
            banks.add_question("Willing to relocate?", "Yes", root=root)
            self.assertTrue(banks.approve_answer("Willing to relocate?", root=root)["ok"])
            bank_path = profile_paths.answers_path(root)
            bank_before = bank_path.read_bytes()
            bank_entries_before = copy.deepcopy(banks.list_answers(root=root))

            reviewed = wf.review_question(root, key1, "Are you willing to relocate?")
            self.assertEqual(reviewed["status"], "approved")
            self.assertEqual(reviewed["proposed_answer"], "Yes")
            self.assertEqual(reviewed["source"]["type"], "answer_bank")
            self.assertEqual(bank_path.read_bytes(), bank_before)

            saved1 = wf.save_question_answer(
                root, key1, "Are you willing to travel?", "Sometimes"
            )
            self.assertTrue(saved1["ok"])
            self.assertEqual(saved1["scope"], "application")
            self.assertFalse(saved1["stored_in_answer_bank"])
            self.assertEqual(bank_path.read_bytes(), bank_before)

            approved1 = wf.approve_question_answer(
                root, key1, "Are you willing to travel?", approve=True
            )
            self.assertTrue(approved1["ok"])
            self.assertEqual(approved1["status"], "approved")
            self.assertEqual(bank_path.read_bytes(), bank_before)

            edited1 = wf.edit_question_answer(
                root, key1, "Are you willing to travel?", "Up to 25 percent"
            )
            self.assertEqual(edited1["status"], "needs_review")
            self.assertEqual(bank_path.read_bytes(), bank_before)

            confirmed1 = wf.confirm_question_for_job(
                root, key1, "Are you willing to travel?", approve=True,
                answer="Up to 25 percent",
            )
            self.assertEqual(confirmed1["status"], "confirmed_for_job")
            self.assertEqual(confirmed1["scope"], "application")
            self.assertEqual(bank_path.read_bytes(), bank_before)

            restricted1 = wf.confirm_question_for_job(
                root, key1, "Do you require visa sponsorship?", approve=True, answer="No"
            )
            self.assertTrue(restricted1["ok"])
            self.assertEqual(restricted1["status"], "confirmed_for_job")
            self.assertEqual(bank_path.read_bytes(), bank_before)

            # Per-opportunity records stay isolated; job 2 has no travel record/confirmation.
            info2 = wf.inspect_opportunity(root, key2)
            self.assertFalse(any(
                record.get("question") == "Are you willing to travel?"
                for record in info2["questions"]
            ))
            saved2 = wf.save_question_answer(
                root, key2, "Do you require visa sponsorship?", "Yes"
            )
            self.assertEqual(saved2["status"], "restricted")
            approved2 = wf.approve_question_answer(
                root, key2, "Do you require visa sponsorship?", approve=True
            )
            self.assertTrue(approved2["ok"])
            self.assertEqual(approved2["status"], "approved")
            self.assertFalse(approved2["record"]["auto_reusable"])
            self.assertEqual(approved2["scope"], "application")
            self.assertEqual(bank_path.read_bytes(), bank_before)
            self.assertEqual(banks.list_answers(root=root), bank_entries_before)

            # Existing user-entered global entries are preserved exactly.
            stored = banks.list_answers(root=root)
            self.assertEqual(len(stored), 1)
            self.assertEqual(stored[0]["question"], "Willing to relocate?")
            self.assertEqual(stored[0]["answer"], "Yes")
            self.assertEqual(stored[0]["status"], "approved")
            # Workflow records remain in runtime/workflow.json with JD fingerprints for
            # confirmed records and no Answer Bank leakage.
            state = wf.load_workflow_state(root)
            record1 = next(
                record for record in state["opportunities"][key1]["questions"]
                if record["question"] == "Are you willing to travel?"
            )
            self.assertTrue(record1["confirmed_for_job"])
            self.assertEqual(record1["jd_fingerprint"],
                             wf.inspect_opportunity(root, key1)["jd_meta"]["fingerprint"])
            record2 = next(
                record for record in state["opportunities"][key2]["questions"]
                if record["question"] == "Do you require visa sponsorship?"
            )
            self.assertEqual(record2["proposed_answer"], "Yes")
            self.assertTrue(record2["confirmed_for_job"])
            self.assertEqual(record2["jd_fingerprint"],
                             wf.inspect_opportunity(root, key2)["jd_meta"]["fingerprint"])

    def test_review_question_preserves_existing_answers_and_separates_suggestions(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            discovered = wf.discover_jobs(root, [posting()], today=TODAY)
            key = discovered["opportunities"][0]["workflow_key"]
            banks.add_question("Do you have a driver's license?", "Yes", root=root)
            self.assertTrue(banks.approve_answer(
                "Do you have a driver's license?", root=root
            )["ok"])
            banks.add_question("Do you require visa sponsorship?", "No", root=root)
            bank_path = profile_paths.answers_path(root)
            bank_before = bank_path.read_bytes()
            bank_entries_before = copy.deepcopy(banks.list_answers(root=root))

            # No existing application answer: existing approved-suggestion behavior remains.
            fresh = wf.review_question(root, key, "Do you have a driver's license?")
            self.assertEqual(fresh["status"], "approved")
            self.assertTrue(fresh["auto_reusable"])
            self.assertEqual(fresh["proposed_answer"], "Yes")
            self.assertEqual(fresh["source"]["type"], "answer_bank")
            self.assertFalse(fresh["application_answer_present"])
            self.assertFalse(fresh["existing_application_answer"])
            self.assertTrue(fresh["suggestion"]["available"])
            self.assertEqual(fresh["suggestion"]["answer"], "Yes")
            self.assertEqual(fresh["answer_bank_suggestion"]["answer"], "Yes")
            self.assertTrue(fresh["suggestion"]["read_only"])
            self.assertTrue(fresh["suggestion"]["requires_explicit_user_action"])
            self.assertFalse(fresh["suggestion"]["auto_reusable"])

            # Existing non-sensitive application answer differs from approved global answer.
            saved = wf.save_question_answer(
                root, key, "Do you have a driver's license?", "No"
            )
            self.assertTrue(saved["ok"])
            state_path = profile_paths.workflow_path(root)
            entry_before = copy.deepcopy(
                wf.load_workflow_state(root)["opportunities"][key]
            )
            record_before = copy.deepcopy(next(
                record for record in entry_before["questions"]
                if record["question"] == "Do you have a driver's license?"
            ))
            workflow_before = state_path.read_bytes()
            reviewed = wf.review_question(root, key, "Do you have a driver's license?")
            self.assertTrue(reviewed["ok"])
            self.assertTrue(reviewed["application_answer_present"])
            self.assertTrue(reviewed["existing_application_answer"])
            self.assertEqual(reviewed["status"], "needs_review")
            self.assertEqual(reviewed["proposed_answer"], "No")
            self.assertEqual(reviewed["source"]["type"], "user")
            self.assertTrue(reviewed["requires_user_confirmation"])
            self.assertFalse(reviewed["auto_reusable"])
            self.assertFalse(reviewed["confirmed_for_job"])
            self.assertEqual(reviewed["record"], record_before)
            suggestion = reviewed["suggestion"]
            self.assertEqual(suggestion["answer"], "Yes")
            self.assertEqual(suggestion["status"], "approved")
            self.assertTrue(suggestion["read_only"])
            self.assertTrue(suggestion["requires_explicit_user_action"])
            self.assertFalse(suggestion["auto_reusable"])
            self.assertEqual(reviewed["answer_bank_suggestion"], suggestion)
            self.assertEqual(
                wf.load_workflow_state(root)["opportunities"][key],
                entry_before,
            )
            self.assertEqual(state_path.read_bytes(), workflow_before)
            self.assertEqual(bank_path.read_bytes(), bank_before)

            # Explicit user selection of the global suggestion uses normal save/confirm rules.
            applied = wf.save_question_answer(
                root, key, "Do you have a driver's license?", "Yes"
            )
            self.assertTrue(applied["ok"])
            self.assertFalse(applied["auto_reusable"])
            confirmed = wf.confirm_question_for_job(
                root, key, "Do you have a driver's license?",
                approve=True, answer="Yes",
            )
            self.assertTrue(confirmed["ok"])
            self.assertEqual(confirmed["status"], "confirmed_for_job")
            self.assertEqual(confirmed["answer"], "Yes")
            self.assertFalse(confirmed["auto_reusable"])
            self.assertEqual(confirmed["record"]["source"]["type"],
                             "per_use_confirmation")
            self.assertEqual(bank_path.read_bytes(), bank_before)

            # Existing restricted application answer differs from restricted global answer.
            saved_restricted = wf.save_question_answer(
                root, key, "Do you require visa sponsorship?", "Yes"
            )
            self.assertEqual(saved_restricted["status"], "restricted")
            entry_before = copy.deepcopy(
                wf.load_workflow_state(root)["opportunities"][key]
            )
            record_before = copy.deepcopy(next(
                record for record in entry_before["questions"]
                if record["question"] == "Do you require visa sponsorship?"
            ))
            workflow_before = state_path.read_bytes()
            reviewed_restricted = wf.review_question(
                root, key, "Do you require visa sponsorship?"
            )
            self.assertTrue(reviewed_restricted["application_answer_present"])
            self.assertEqual(reviewed_restricted["status"], "restricted")
            self.assertEqual(reviewed_restricted["proposed_answer"], "Yes")
            self.assertEqual(reviewed_restricted["source"]["type"], "user")
            self.assertTrue(reviewed_restricted["requires_user_confirmation"])
            self.assertFalse(reviewed_restricted["auto_reusable"])
            self.assertEqual(reviewed_restricted["record"], record_before)
            restricted_suggestion = reviewed_restricted["suggestion"]
            self.assertEqual(restricted_suggestion["answer"], "No")
            self.assertEqual(restricted_suggestion["status"], "restricted")
            self.assertTrue(restricted_suggestion["read_only"])
            self.assertTrue(restricted_suggestion["requires_explicit_user_action"])
            self.assertFalse(restricted_suggestion["auto_reusable"])
            self.assertEqual(
                wf.load_workflow_state(root)["opportunities"][key],
                entry_before,
            )
            self.assertEqual(state_path.read_bytes(), workflow_before)
            self.assertEqual(bank_path.read_bytes(), bank_before)

            # Applying the restricted suggestion explicitly follows per-use confirmation policy.
            explicit_restricted = wf.save_question_answer(
                root, key, "Do you require visa sponsorship?", "No"
            )
            self.assertEqual(explicit_restricted["status"], "restricted")
            confirmed_restricted = wf.confirm_question_for_job(
                root, key, "Do you require visa sponsorship?",
                approve=True, answer="No",
            )
            self.assertTrue(confirmed_restricted["ok"])
            self.assertEqual(confirmed_restricted["status"], "confirmed_for_job")
            self.assertFalse(confirmed_restricted["auto_reusable"])
            self.assertTrue(confirmed_restricted["record"]["sensitive"])
            self.assertEqual(bank_path.read_bytes(), bank_before)
            self.assertEqual(banks.list_answers(root=root), bank_entries_before)

    def test_review_question_preserves_legacy_user_input_and_ambiguous_answers(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            discovered = wf.discover_jobs(root, [posting()], today=TODAY)
            key = discovered["opportunities"][0]["workflow_key"]
            question = "Are you willing to relocate?"
            banks.add_question(question, "Yes", root=root)
            self.assertTrue(banks.approve_answer(question, root=root)["ok"])
            restricted_question = "Do you require visa sponsorship?"
            banks.add_question(restricted_question, "No", root=root)
            bank_path = profile_paths.answers_path(root)
            bank_before = bank_path.read_bytes()
            bank_entries_before = copy.deepcopy(banks.list_answers(root=root))
            state_path = profile_paths.workflow_path(root)

            def persist_questions(records):
                state = wf.load_workflow_state(root)
                state["opportunities"][key]["questions"] = copy.deepcopy(records)
                wf.save_workflow_state(state, root)
                entry = copy.deepcopy(
                    wf.load_workflow_state(root)["opportunities"][key]
                )
                self.assertEqual(entry["questions"], records)
                return entry, state_path.read_bytes()

            # Exact independent-audit failure: legacy user_input record with a saved answer
            # must not be overwritten by an approved global Answer Bank answer.
            legacy_record = {
                "question": question,
                "proposed_answer": "No",
                "source": {"type": "user_input", "status": "legacy"},
                "status": "needs_review",
                "requires_user_confirmation": True,
                "auto_reusable": False,
                "confirmed_for_job": False,
            }
            entry_before, workflow_before = persist_questions([legacy_record])
            record_before = copy.deepcopy(entry_before["questions"][0])
            reviewed = wf.review_question(root, key, question)
            self.assertTrue(reviewed["ok"])
            self.assertTrue(reviewed["application_answer_present"])
            self.assertTrue(reviewed["existing_application_answer"])
            self.assertEqual(reviewed["proposed_answer"], "No")
            self.assertEqual(reviewed["source"], legacy_record["source"])
            self.assertEqual(reviewed["status"], "needs_review")
            self.assertTrue(reviewed["requires_user_confirmation"])
            self.assertFalse(reviewed["auto_reusable"])
            self.assertFalse(reviewed["confirmed_for_job"])
            self.assertEqual(reviewed["record"], record_before)
            self.assertTrue(reviewed["suggestion"]["read_only"])
            self.assertTrue(reviewed["suggestion"]["requires_explicit_user_action"])
            self.assertFalse(reviewed["suggestion"]["auto_reusable"])
            self.assertEqual(reviewed["suggestion"]["answer"], "Yes")
            self.assertEqual(reviewed["answer_bank_suggestion"], reviewed["suggestion"])
            self.assertEqual(
                wf.load_workflow_state(root)["opportunities"][key], entry_before
            )
            self.assertEqual(state_path.read_bytes(), workflow_before)
            self.assertEqual(bank_path.read_bytes(), bank_before)
            for _ in range(2):
                repeated = wf.review_question(root, key, question)
                self.assertEqual(repeated["proposed_answer"], "No")
                self.assertEqual(repeated["source"], legacy_record["source"])
                self.assertEqual(repeated["status"], "needs_review")
                self.assertFalse(repeated["auto_reusable"])
                self.assertEqual(repeated["record"], record_before)
                self.assertEqual(repeated["suggestion"]["answer"], "Yes")
                self.assertTrue(repeated["suggestion"]["read_only"])
                self.assertEqual(
                    wf.load_workflow_state(root)["opportunities"][key], entry_before
                )
                self.assertEqual(state_path.read_bytes(), workflow_before)
                self.assertEqual(bank_path.read_bytes(), bank_before)

            # Legacy `answer` field (no proposed_answer) is a recognized saved answer field.
            legacy_answer_record = {
                "question": question,
                "answer": "Sometimes",
                "source": {"type": "user_input", "status": "legacy"},
                "status": "needs_review",
                "requires_user_confirmation": True,
                "auto_reusable": False,
                "confirmed_for_job": False,
            }
            entry_before, workflow_before = persist_questions([legacy_answer_record])
            reviewed = wf.review_question(root, key, question)
            self.assertTrue(reviewed["application_answer_present"])
            self.assertEqual(reviewed["proposed_answer"], "Sometimes")
            self.assertEqual(reviewed["source"], legacy_answer_record["source"])
            self.assertEqual(reviewed["record"], legacy_answer_record)
            self.assertEqual(reviewed["suggestion"]["answer"], "Yes")
            self.assertTrue(reviewed["suggestion"]["read_only"])
            self.assertEqual(
                wf.load_workflow_state(root)["opportunities"][key], entry_before
            )
            self.assertEqual(state_path.read_bytes(), workflow_before)

            # Empty legacy answer is not an application answer; normal fresh suggestion
            # behavior and pure Answer Bank suggestion records remain intact.
            empty_record = {
                "question": question,
                "proposed_answer": "   ",
                "answer": "",
                "source": {"type": "user_input", "status": "required"},
                "status": "new_question",
                "requires_user_confirmation": True,
                "auto_reusable": False,
                "confirmed_for_job": False,
            }
            persist_questions([empty_record])
            fresh = wf.review_question(root, key, question)
            self.assertEqual(fresh["status"], "approved")
            self.assertTrue(fresh["auto_reusable"])
            self.assertEqual(fresh["proposed_answer"], "Yes")
            self.assertEqual(fresh["source"]["type"], "answer_bank")
            self.assertFalse(fresh["application_answer_present"])
            pure_record = copy.deepcopy(
                wf.load_workflow_state(root)["opportunities"][key]["questions"][0]
            )
            self.assertEqual(pure_record["source"]["type"], "answer_bank")
            self.assertEqual(pure_record["status"], "approved")
            self.assertTrue(pure_record["auto_reusable"])
            self.assertFalse(wf._record_has_application_answer(pure_record))
            pure_again = wf.review_question(root, key, question)
            self.assertEqual(pure_again["status"], "approved")
            self.assertTrue(pure_again["auto_reusable"])
            self.assertEqual(pure_again["proposed_answer"], "Yes")

            # Unknown/incomplete/missing source metadata with a saved answer is protected.
            missing_source = object()
            source_variants = [
                ("unknown type", {"type": "legacy_contract"}),
                ("incomplete empty", {}),
                ("incomplete status only", {"status": "legacy"}),
                ("unknown type None", {"type": None}),
                ("null source", None),
                ("missing source", missing_source),
            ]
            for label, source in source_variants:
                with self.subTest(source=label):
                    record = {
                        "question": question,
                        "proposed_answer": "No",
                        "status": "needs_review",
                        "requires_user_confirmation": True,
                        "auto_reusable": False,
                        "confirmed_for_job": False,
                    }
                    if source is not missing_source:
                        record["source"] = source
                    entry_before, workflow_before = persist_questions([record])
                    reviewed = wf.review_question(root, key, question)
                    self.assertTrue(reviewed["application_answer_present"])
                    self.assertTrue(reviewed["existing_application_answer"])
                    self.assertEqual(reviewed["proposed_answer"], "No")
                    self.assertEqual(reviewed["status"], "needs_review")
                    self.assertFalse(reviewed["auto_reusable"])
                    self.assertEqual(reviewed["record"], record)
                    self.assertEqual(reviewed["suggestion"]["answer"], "Yes")
                    self.assertTrue(reviewed["suggestion"]["read_only"])
                    self.assertEqual(
                        wf.load_workflow_state(root)["opportunities"][key],
                        entry_before,
                    )
                    self.assertEqual(state_path.read_bytes(), workflow_before)

            # Restricted legacy saved answer remains restricted and is not replaced.
            restricted_record = {
                "question": restricted_question,
                "proposed_answer": "Yes",
                "source": {"type": "user_input", "status": "legacy"},
                "status": "restricted",
                "requires_user_confirmation": True,
                "auto_reusable": False,
                "sensitive": True,
                "confirmed_for_job": False,
            }
            entry_before, workflow_before = persist_questions([restricted_record])
            reviewed = wf.review_question(root, key, restricted_question)
            self.assertTrue(reviewed["application_answer_present"])
            self.assertEqual(reviewed["status"], "restricted")
            self.assertEqual(reviewed["proposed_answer"], "Yes")
            self.assertEqual(reviewed["source"], restricted_record["source"])
            self.assertTrue(reviewed["requires_user_confirmation"])
            self.assertFalse(reviewed["auto_reusable"])
            self.assertEqual(reviewed["record"], restricted_record)
            self.assertEqual(reviewed["suggestion"]["answer"], "No")
            self.assertEqual(reviewed["suggestion"]["status"], "restricted")
            self.assertTrue(reviewed["suggestion"]["read_only"])
            self.assertEqual(
                wf.load_workflow_state(root)["opportunities"][key], entry_before
            )
            self.assertEqual(state_path.read_bytes(), workflow_before)

            # Stale legacy confirmation is demoted without replacing the saved answer.
            stale_record = {
                "question": question,
                "proposed_answer": "No",
                "source": {"type": "user_input", "status": "legacy"},
                "status": "approved",
                "requires_user_confirmation": False,
                "auto_reusable": False,
                "confirmed_for_job": True,
                "confirmed_at": "2026-12-14T00:00:00",
                "jd_fingerprint": "stale-fingerprint",
            }
            persist_questions([stale_record])
            stale = wf.review_question(root, key, question)
            self.assertEqual(stale["status"], "needs_review")
            self.assertEqual(stale["proposed_answer"], "No")
            self.assertEqual(stale["source"], stale_record["source"])
            self.assertTrue(stale["requires_user_confirmation"])
            self.assertFalse(stale["auto_reusable"])
            self.assertFalse(stale["confirmed_for_job"])
            self.assertEqual(stale["record"]["proposed_answer"], "No")
            self.assertEqual(stale["record"]["source"], stale_record["source"])
            self.assertEqual(stale["record"]["jd_fingerprint"], "")
            self.assertFalse(stale["record"]["confirmed_for_job"])
            self.assertEqual(stale["suggestion"]["answer"], "Yes")
            self.assertTrue(stale["suggestion"]["read_only"])

            # A submission-locked opportunity refuses review without rewriting legacy state.
            entry_before, _ = persist_questions([legacy_record])
            state = wf.load_workflow_state(root)
            state["opportunities"][key]["state"] = wf.STAGE_SUBMITTED
            state["opportunities"][key].setdefault("submission", {})["submitted"] = True
            wf.save_workflow_state(state, root)
            locked_entry = copy.deepcopy(
                wf.load_workflow_state(root)["opportunities"][key]
            )
            locked_bytes = state_path.read_bytes()
            locked = wf.review_question(root, key, question)
            self.assertFalse(locked["ok"])
            self.assertTrue(locked.get("locked"))
            self.assertEqual(locked.get("code"), "submission_locked")
            self.assertEqual(
                wf.load_workflow_state(root)["opportunities"][key], locked_entry
            )
            self.assertEqual(state_path.read_bytes(), locked_bytes)
            self.assertEqual(bank_path.read_bytes(), bank_before)
            self.assertEqual(banks.list_answers(root=root), bank_entries_before)

    def test_questions_reviewed_requires_explicit_confirmation_and_resolution(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            discovered = wf.discover_jobs(root, [posting()], today=TODAY)
            key = discovered["opportunities"][0]["workflow_key"]
            selected = wf.select_opportunity(root, key)
            folder = Path(selected["folder"])
            (folder / "tailoring.json").write_text(
                json.dumps(valid_tailoring_config(folder)), encoding="utf-8"
            )
            self.assertTrue(wf.prepare_resume(root, key, builder=fake_builder)["ok"])
            self.assertTrue(wf.approve_resume(root, key, approve=True)["ok"])
            wf.review_question(root, key, "Do you require visa sponsorship?")
            refused = wf.mark_questions_reviewed(root, key, confirm=False)
            self.assertFalse(refused["ok"])
            unresolved = wf.mark_questions_reviewed(root, key, confirm=True)
            self.assertFalse(unresolved["ok"])
            self.assertTrue(unresolved["blockers"])
            wf.save_question_answer(root, key, "Do you require visa sponsorship?", "No")
            wf.confirm_question_for_job(
                root, key, "Do you require visa sponsorship?", approve=True
            )
            done = wf.mark_questions_reviewed(root, key, confirm=True)
            self.assertTrue(done["ok"])
            self.assertEqual(done["workflow_state"], "Application questions reviewed")

    def test_applied_answer_identity_survives_lifecycle_and_jd_changes(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            discovered = wf.discover_jobs(root, [posting()], today=TODAY)
            key = discovered["opportunities"][0]["workflow_key"]
            question = "Are you willing to relocate?"
            banks.add_question(question, "Yes", root=root)
            self.assertTrue(banks.approve_answer(question, root=root)["ok"])
            restricted_question = "Do you require visa sponsorship?"
            banks.add_question(restricted_question, "No", root=root)
            bank_path = profile_paths.answers_path(root)
            bank_before = bank_path.read_bytes()
            bank_entries_before = copy.deepcopy(banks.list_answers(root=root))
            state_path = profile_paths.workflow_path(root)

            def record_for(q):
                return next(
                    record for record in wf.load_workflow_state(root)
                    ["opportunities"][key]["questions"]
                    if record["question"] == q
                )

            # Fresh unapplied suggestion has an explicit suggestion marker.
            fresh = wf.review_question(root, key, question)
            self.assertEqual(fresh["status"], "approved")
            self.assertFalse(fresh["application_answer_present"])
            pure_record = copy.deepcopy(record_for(question))
            self.assertIs(pure_record["applied_to_application"], False)
            self.assertFalse(wf._record_has_application_answer(pure_record))
            repeated_pure = wf.review_question(root, key, question)
            self.assertEqual(repeated_pure["status"], "approved")
            self.assertTrue(repeated_pure["auto_reusable"])

            # Editing/applying the suggestion durably marks it as an application answer.
            edited = wf.edit_question_answer(root, key, question, "No")
            self.assertTrue(edited["ok"])
            self.assertIs(edited["record"]["applied_to_application"], True)
            entry_after_edit = copy.deepcopy(
                wf.load_workflow_state(root)["opportunities"][key]
            )
            workflow_after_edit = state_path.read_bytes()
            for _ in range(2):
                reviewed = wf.review_question(root, key, question)
                self.assertTrue(reviewed["application_answer_present"])
                self.assertEqual(reviewed["proposed_answer"], "No")
                self.assertEqual(reviewed["status"], "needs_review")
                self.assertFalse(reviewed["auto_reusable"])
                self.assertTrue(reviewed["record"]["applied_to_application"])
                self.assertTrue(reviewed["suggestion"]["read_only"])
                self.assertEqual(reviewed["suggestion"]["answer"], "Yes")
                self.assertEqual(
                    wf.load_workflow_state(root)["opportunities"][key],
                    entry_after_edit,
                )
                self.assertEqual(state_path.read_bytes(), workflow_after_edit)

            # Approval and revocation preserve marker and answer identity.
            approved = wf.approve_question_answer(root, key, question, approve=True)
            self.assertTrue(approved["ok"])
            self.assertIs(approved["record"]["applied_to_application"], True)
            approved_review = wf.review_question(root, key, question)
            self.assertEqual(approved_review["proposed_answer"], "No")
            self.assertTrue(approved_review["application_answer_present"])
            self.assertFalse(approved_review["auto_reusable"])
            revoked = wf.approve_question_answer(root, key, question, approve=False)
            self.assertTrue(revoked["ok"])
            self.assertIs(revoked["record"]["applied_to_application"], True)
            revoked_review = wf.review_question(root, key, question)
            self.assertEqual(revoked_review["proposed_answer"], "No")
            self.assertTrue(revoked_review["application_answer_present"])
            self.assertFalse(revoked_review["auto_reusable"])

            # Confirmation followed by JD invalidation remains application-specific.
            confirmed = wf.confirm_question_for_job(
                root, key, question, approve=True, answer="No"
            )
            self.assertTrue(confirmed["ok"])
            self.assertIs(confirmed["record"]["applied_to_application"], True)
            changed = wf.attach_job_description(
                root, key,
                jd_text=STRONG_JD + "\nPreferred Qualifications:\n- C++ preferred\n",
            )
            self.assertTrue(changed["ok"])
            self.assertTrue(changed["jd_changed"])
            invalidated_record = copy.deepcopy(record_for(question))
            self.assertIs(invalidated_record["applied_to_application"], True)
            self.assertEqual(invalidated_record["proposed_answer"], "No")
            self.assertFalse(invalidated_record["confirmed_for_job"])
            self.assertFalse(invalidated_record["auto_reusable"])
            invalidated_entry = copy.deepcopy(
                wf.load_workflow_state(root)["opportunities"][key]
            )
            invalidated_bytes = state_path.read_bytes()
            for _ in range(2):
                reviewed = wf.review_question(root, key, question)
                self.assertEqual(reviewed["proposed_answer"], "No")
                self.assertTrue(reviewed["application_answer_present"])
                self.assertFalse(reviewed["auto_reusable"])
                self.assertEqual(reviewed["record"], invalidated_record)
                self.assertTrue(reviewed["suggestion"]["read_only"])
                self.assertEqual(
                    wf.load_workflow_state(root)["opportunities"][key],
                    invalidated_entry,
                )
                self.assertEqual(state_path.read_bytes(), invalidated_bytes)

            # Restricted confirmation remains protected and non-reusable after JD change.
            saved_restricted = wf.save_question_answer(
                root, key, restricted_question, "Yes"
            )
            self.assertEqual(saved_restricted["status"], "restricted")
            self.assertIs(saved_restricted["record"]["applied_to_application"], True)
            confirmed_restricted = wf.confirm_question_for_job(
                root, key, restricted_question, approve=True, answer="Yes"
            )
            self.assertTrue(confirmed_restricted["ok"])
            self.assertIs(
                confirmed_restricted["record"]["applied_to_application"], True
            )
            changed_again = wf.attach_job_description(
                root, key,
                jd_text=STRONG_JD +
                       "\nPreferred Qualifications:\n- CANape preferred\n",
            )
            self.assertEqual(changed_again["workflow_key"], key)
            self.assertTrue(changed_again["jd_changed"])
            restricted_record = copy.deepcopy(record_for(restricted_question))
            self.assertIs(restricted_record["applied_to_application"], True)
            self.assertEqual(restricted_record["status"], "restricted")
            self.assertEqual(restricted_record["proposed_answer"], "Yes")
            self.assertFalse(restricted_record["auto_reusable"])
            restricted_entry = copy.deepcopy(
                wf.load_workflow_state(root)["opportunities"][key]
            )
            restricted_bytes = state_path.read_bytes()
            for _ in range(2):
                reviewed = wf.review_question(root, key, restricted_question)
                self.assertEqual(reviewed["status"], "restricted")
                self.assertEqual(reviewed["proposed_answer"], "Yes")
                self.assertTrue(reviewed["application_answer_present"])
                self.assertFalse(reviewed["auto_reusable"])
                self.assertEqual(reviewed["record"], restricted_record)
                self.assertEqual(reviewed["suggestion"]["answer"], "No")
                self.assertEqual(reviewed["suggestion"]["status"], "restricted")
                self.assertTrue(reviewed["suggestion"]["read_only"])
                self.assertEqual(
                    wf.load_workflow_state(root)["opportunities"][key],
                    restricted_entry,
                )
                self.assertEqual(state_path.read_bytes(), restricted_bytes)

            self.assertEqual(bank_path.read_bytes(), bank_before)
            self.assertEqual(banks.list_answers(root=root), bank_entries_before)

    def test_legacy_answer_bank_records_fail_closed_after_stale_review(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            discovered = wf.discover_jobs(root, [posting()], today=TODAY)
            key = discovered["opportunities"][0]["workflow_key"]
            question = "Are you willing to relocate?"
            banks.add_question(question, "Yes", root=root)
            self.assertTrue(banks.approve_answer(question, root=root)["ok"])
            restricted_question = "Do you require visa sponsorship?"
            banks.add_question(restricted_question, "No", root=root)
            bank_path = profile_paths.answers_path(root)
            bank_before = bank_path.read_bytes()
            state_path = profile_paths.workflow_path(root)
            fingerprint = wf.inspect_opportunity(root, key)["jd_meta"]["fingerprint"]

            def persist(record):
                state = wf.load_workflow_state(root)
                state["opportunities"][key]["questions"] = [copy.deepcopy(record)]
                wf.save_workflow_state(state, root)

            def record():
                return copy.deepcopy(
                    wf.load_workflow_state(root)["opportunities"][key]
                    ["questions"][0]
                )

            cases = [
                ("confirmed_stale", question, {
                    "question": question,
                    "proposed_answer": "No",
                    "source": {"type": "answer_bank", "question": question,
                               "status": "approved", "score": 1.0},
                    "status": "approved",
                    "requires_user_confirmation": False,
                    "auto_reusable": False,
                    "sensitive": False,
                    "confirmed_for_job": True,
                    "confirmed_at": "2026-12-19T00:00:00",
                    "jd_fingerprint": "stale-fingerprint",
                }, "No", True),
                ("confirmed_status_flag_false", question, {
                    "question": question,
                    "proposed_answer": "No",
                    "source": {"type": "answer_bank", "question": question,
                               "status": "approved", "score": 1.0},
                    "status": "confirmed_for_job",
                    "requires_user_confirmation": False,
                    "auto_reusable": False,
                    "sensitive": False,
                    "confirmed_for_job": False,
                    "jd_fingerprint": fingerprint,
                }, "No", True),
                ("approved_without_auto_reuse", question, {
                    "question": question,
                    "proposed_answer": "No",
                    "source": {"type": "answer_bank", "question": question,
                               "status": "approved", "score": 1.0},
                    "status": "approved",
                    "requires_user_confirmation": False,
                    "auto_reusable": False,
                    "sensitive": False,
                    "confirmed_for_job": False,
                    "jd_fingerprint": fingerprint,
                }, "No", True),
                ("ambiguous_needs_review", question, {
                    "question": question,
                    "answer": "No",
                    "source": {"type": "answer_bank", "question": question,
                               "status": "approved", "score": 1.0},
                    "status": "needs_review",
                    "requires_user_confirmation": True,
                    "auto_reusable": False,
                    "sensitive": False,
                    "confirmed_for_job": False,
                }, "No", None),
                ("restricted_confirmed_stale", restricted_question, {
                    "question": restricted_question,
                    "proposed_answer": "Yes",
                    "source": {"type": "answer_bank", "question": restricted_question,
                               "status": "restricted", "score": 1.0},
                    "status": "confirmed_for_job",
                    "requires_user_confirmation": False,
                    "auto_reusable": False,
                    "sensitive": True,
                    "confirmed_for_job": True,
                    "confirmed_at": "2026-12-19T00:00:00",
                    "jd_fingerprint": "stale-fingerprint",
                }, "Yes", True),
            ]
            for label, q, original, expected_answer, expected_marker in cases:
                with self.subTest(case=label):
                    persist(original)
                    self.assertTrue(wf._record_has_application_answer(original))
                    first = wf.review_question(root, key, q)
                    self.assertEqual(first["proposed_answer"], expected_answer)
                    self.assertTrue(first["application_answer_present"])
                    self.assertFalse(first["auto_reusable"])
                    self.assertTrue(first["suggestion"]["read_only"])
                    first_record = record()
                    self.assertEqual(first_record["proposed_answer"]
                                     if first_record.get("proposed_answer") is not None
                                     else first_record.get("answer"),
                                     expected_answer)
                    if expected_marker is not None:
                        self.assertIs(
                            first_record["applied_to_application"], expected_marker
                        )
                    else:
                        self.assertNotIn("applied_to_application", first_record)
                    after_first_bytes = state_path.read_bytes()
                    second = wf.review_question(root, key, q)
                    self.assertEqual(second["proposed_answer"], expected_answer)
                    self.assertTrue(second["application_answer_present"])
                    self.assertFalse(second["auto_reusable"])
                    self.assertEqual(state_path.read_bytes(), after_first_bytes)
                    self.assertEqual(record(), first_record)
                    self.assertEqual(bank_path.read_bytes(), bank_before)

            # Legacy confirmed Answer Bank-origin record followed by JD change preserves
            # the applied answer and durable identity, not the global suggestion.
            legacy = {
                "question": question,
                "proposed_answer": "No",
                "source": {"type": "answer_bank", "question": question,
                           "status": "approved", "score": 1.0},
                "status": "approved",
                "requires_user_confirmation": False,
                "auto_reusable": False,
                "sensitive": False,
                "confirmed_for_job": True,
                "confirmed_at": "2026-12-19T00:00:00",
                "jd_fingerprint": fingerprint,
            }
            persist(legacy)
            changed = wf.attach_job_description(
                root, key,
                jd_text=STRONG_JD + "\nPreferred Qualifications:\n- C++ preferred\n",
            )
            self.assertTrue(changed["jd_changed"])
            invalidated = record()
            self.assertIs(invalidated["applied_to_application"], True)
            self.assertEqual(invalidated["proposed_answer"], "No")
            self.assertFalse(invalidated["confirmed_for_job"])
            bytes_after_jd = state_path.read_bytes()
            for _ in range(2):
                reviewed = wf.review_question(root, key, question)
                self.assertEqual(reviewed["proposed_answer"], "No")
                self.assertTrue(reviewed["application_answer_present"])
                self.assertFalse(reviewed["auto_reusable"])
                self.assertEqual(reviewed["record"], invalidated)
                self.assertEqual(state_path.read_bytes(), bytes_after_jd)
            self.assertEqual(bank_path.read_bytes(), bank_before)

    def test_legacy_unmarked_pure_suggestion_retains_refresh_behavior(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            discovered = wf.discover_jobs(root, [posting()], today=TODAY)
            key = discovered["opportunities"][0]["workflow_key"]
            question = "Are you willing to relocate?"
            banks.add_question(question, "Yes", root=root)
            self.assertTrue(banks.approve_answer(question, root=root)["ok"])
            fingerprint = wf.inspect_opportunity(root, key)["jd_meta"]["fingerprint"]
            legacy_pure = {
                "question": question,
                "proposed_answer": "Yes",
                "source": {"type": "answer_bank", "question": question,
                           "status": "approved", "score": 1.0},
                "status": "approved",
                "requires_user_confirmation": False,
                "auto_reusable": True,
                "sensitive": False,
                "confirmed_for_job": False,
                "jd_fingerprint": fingerprint,
            }
            state = wf.load_workflow_state(root)
            state["opportunities"][key]["questions"] = [copy.deepcopy(legacy_pure)]
            wf.save_workflow_state(state, root)
            self.assertFalse(wf._record_has_application_answer(legacy_pure))
            reviewed = wf.review_question(root, key, question)
            self.assertEqual(reviewed["status"], "approved")
            self.assertTrue(reviewed["auto_reusable"])
            self.assertFalse(reviewed["application_answer_present"])
            self.assertIs(
                reviewed["record"]["applied_to_application"], False
            )

            # A pure suggestion stays a suggestion across JD invalidation and can refresh.
            legacy_pure["proposed_answer"] = "Yes"
            legacy_pure["status"] = "approved"
            legacy_pure["requires_user_confirmation"] = False
            legacy_pure["auto_reusable"] = True
            legacy_pure["jd_fingerprint"] = (
                wf.inspect_opportunity(root, key)["jd_meta"]["fingerprint"]
            )
            state = wf.load_workflow_state(root)
            state["opportunities"][key]["questions"] = [copy.deepcopy(legacy_pure)]
            wf.save_workflow_state(state, root)
            changed = wf.attach_job_description(
                root, key,
                jd_text=STRONG_JD + "\nPreferred Qualifications:\n- C++ preferred\n",
            )
            self.assertTrue(changed["jd_changed"])
            invalidated = wf.load_workflow_state(root)["opportunities"][key][
                "questions"
            ][0]
            self.assertIs(invalidated["applied_to_application"], False)
            self.assertEqual(invalidated["status"], "needs_confirmation")
            self.assertFalse(invalidated["auto_reusable"])
            refreshed = wf.review_question(root, key, question)
            self.assertFalse(refreshed["application_answer_present"])
            self.assertEqual(refreshed["status"], "approved")
            self.assertTrue(refreshed["auto_reusable"])
            self.assertEqual(refreshed["record"]["proposed_answer"], "Yes")

    def test_review_normalizes_whitespace_proposed_answer_to_legacy_answer(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            discovered = wf.discover_jobs(root, [posting()], today=TODAY)
            key = discovered["opportunities"][0]["workflow_key"]
            question = "Are you willing to relocate?"
            banks.add_question(question, "Yes", root=root)
            self.assertTrue(banks.approve_answer(question, root=root)["ok"])
            legacy = {
                "question": question,
                "proposed_answer": "   ",
                "answer": "No",
                "source": {"type": "user_input", "status": "legacy"},
                "status": "needs_review",
                "requires_user_confirmation": True,
                "auto_reusable": False,
                "confirmed_for_job": False,
            }
            state = wf.load_workflow_state(root)
            state["opportunities"][key]["questions"] = [copy.deepcopy(legacy)]
            wf.save_workflow_state(state, root)
            entry_before = copy.deepcopy(
                wf.load_workflow_state(root)["opportunities"][key]
            )
            state_path = profile_paths.workflow_path(root)
            workflow_before = state_path.read_bytes()
            bank_path = profile_paths.answers_path(root)
            bank_before = bank_path.read_bytes()

            reviewed = wf.review_question(root, key, question)
            self.assertEqual(reviewed["proposed_answer"], "No")
            self.assertTrue(reviewed["application_answer_present"])
            self.assertTrue(reviewed["existing_application_answer"])
            self.assertEqual(reviewed["record"], legacy)
            self.assertEqual(reviewed["source"], legacy["source"])
            self.assertFalse(reviewed["auto_reusable"])
            self.assertEqual(reviewed["suggestion"]["answer"], "Yes")
            self.assertTrue(reviewed["suggestion"]["read_only"])
            repeated = wf.review_question(root, key, question)
            self.assertEqual(repeated["proposed_answer"], "No")
            self.assertEqual(repeated["record"], legacy)
            self.assertEqual(
                wf.load_workflow_state(root)["opportunities"][key], entry_before
            )
            self.assertEqual(state_path.read_bytes(), workflow_before)
            self.assertEqual(bank_path.read_bytes(), bank_before)
            confirmed = wf.confirm_question_for_job(
                root, key, question, approve=True
            )
            self.assertTrue(confirmed["ok"])
            self.assertEqual(confirmed["answer"], "No")
            self.assertEqual(confirmed["record"]["proposed_answer"], "No")
            self.assertIs(confirmed["record"]["applied_to_application"], True)

    def test_review_preserves_different_answers_across_opportunities(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            discovered = wf.discover_jobs(root, [
                posting(),
                posting(job_id="J2", url="https://example.com/job/2"),
            ], today=TODAY)
            keys = [item["workflow_key"] for item in discovered["opportunities"]]
            self.assertEqual(len(keys), 2)
            question = "Are you willing to relocate?"
            banks.add_question(question, "Yes", root=root)
            self.assertTrue(banks.approve_answer(question, root=root)["ok"])
            self.assertTrue(wf.save_question_answer(
                root, keys[0], question, "No"
            )["ok"])
            self.assertTrue(wf.save_question_answer(
                root, keys[1], question, "Sometimes"
            )["ok"])
            entry2_before = copy.deepcopy(
                wf.load_workflow_state(root)["opportunities"][keys[1]]
            )
            state_path = profile_paths.workflow_path(root)
            workflow_before = state_path.read_bytes()
            reviewed1 = wf.review_question(root, keys[0], question)
            self.assertEqual(reviewed1["proposed_answer"], "No")
            self.assertTrue(reviewed1["record"]["applied_to_application"])
            self.assertEqual(
                wf.load_workflow_state(root)["opportunities"][keys[1]],
                entry2_before,
            )
            self.assertEqual(state_path.read_bytes(), workflow_before)
            reviewed2 = wf.review_question(root, keys[1], question)
            self.assertEqual(reviewed2["proposed_answer"], "Sometimes")
            self.assertTrue(reviewed2["record"]["applied_to_application"])
            self.assertEqual(
                wf.load_workflow_state(root)["opportunities"][keys[0]]
                ["questions"][0]["proposed_answer"],
                "No",
            )


class SubmissionAndRecoveryTests(unittest.TestCase):
    def test_human_approval_is_required_and_tracker_is_idempotent(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root, key, _ = ready_for_submission(temp_dir)
            review = wf.submission_review(root, key)
            self.assertTrue(review["ready_for_submission"])
            self.assertTrue(review["requires_human_approval"])
            self.assertFalse(review["automatic_submission"])
            self.assertFalse(review["human_approved"])
            refused_approval = wf.approve_submission(root, key, approve=False)
            self.assertFalse(refused_approval["ok"])
            refused_record = wf.record_submission(root, key, confirm=False)
            self.assertFalse(refused_record["ok"])
            refused_unapproved = wf.record_submission(root, key, confirm=True)
            self.assertFalse(refused_unapproved["ok"])
            self.assertTrue(refused_unapproved["requires_human_approval"])
            self.assertEqual(tracker_service.summary(root)["total"], 0)

            approved = wf.approve_submission(root, key, approve=True, note="Looks good")
            self.assertTrue(approved["ok"])
            self.assertTrue(approved["human_approved"])
            self.assertFalse(approved["automatic_submission"])
            recorded = wf.record_submission(root, key, confirm=True, note="Submitted via portal")
            self.assertTrue(recorded["ok"])
            self.assertEqual(recorded["workflow_state"], "Submitted by user")
            self.assertTrue(recorded["tracker_recorded"])
            self.assertEqual(tracker_service.summary(root)["total"], 1)
            self.assertTrue(tracker_service.has_applied(
                "Fixture Motors", job_id="J1", root=root)["applied"])

            again = wf.record_submission(root, key, confirm=True)
            self.assertTrue(again["already_recorded"])
            self.assertEqual(tracker_service.summary(root)["total"], 1)
            complete = wf.follow_up(root, key, note="Recruiter screen booked")
            self.assertEqual(complete["workflow_state"], "Follow-up / completed")

    def test_tracker_unavailable_preserves_work_and_syncs_on_resume(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root, key, _ = ready_for_submission(temp_dir, tracker=False)
            self.assertFalse(profile_paths.tracker_path(root).exists())
            self.assertTrue(wf.approve_submission(root, key, approve=True)["ok"])
            recorded = wf.record_submission(root, key, confirm=True)
            self.assertTrue(recorded["ok"])
            self.assertEqual(recorded["workflow_state"], "Submitted by user")
            self.assertFalse(recorded["tracker_recorded"])
            self.assertTrue(recorded["recovery"])
            # Start tracker later and resync; completed workflow state must survive.
            tracker_service.initialize_tracker(root)
            synced = wf.record_submission(root, key, confirm=True)
            self.assertTrue(synced["already_recorded"])
            self.assertTrue(synced["tracker_recorded"])
            self.assertEqual(tracker_service.summary(root)["total"], 1)

    def test_unknown_legal_constraint_blocks_submission_until_explicit_confirmation(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            profile = copy.deepcopy(STRONG_PROFILE)
            profile.pop("work_authorization")
            jd = STRONG_JD + (
                "\nAuthorized to work in the United States without sponsorship.\n"
            )
            root, key, _ = ready_for_submission(temp_dir, profile=profile, jd_text=jd)
            review = wf.submission_review(root, key)
            self.assertFalse(review["ready_for_submission"])
            self.assertTrue(any("legal/eligibility confirmation required" in blocker
                                for blocker in review["blockers"]))
            refused = wf.confirm_legal_constraint(
                root, key, "work_authorization", approve=False
            )
            self.assertFalse(refused["ok"])
            self.assertTrue(wf.confirm_legal_constraint(
                root, key, "work_authorization", approve=True, note="Confirmed by fixture user"
            )["ok"])
            # The same line is also a sponsorship constraint; confirm that category too.
            self.assertTrue(wf.confirm_legal_constraint(
                root, key, "sponsorship", approve=True, note="Confirmed by fixture user"
            )["ok"])
            ready = wf.submission_review(root, key)
            self.assertTrue(ready["ready_for_submission"], ready["blockers"])

    def test_partial_failure_and_workflow_status_summary(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            result = wf.discover_jobs(
                root,
                [posting(), posting(job_id="NOJD", url="https://example.com/nojd",
                                    jd_text="")],
                today=TODAY,
            )
            status = wf.workflow_status(root)
            self.assertEqual(len(status["opportunities"]), 2)
            states = {item["url"]: item["state"] for item in status["opportunities"]}
            self.assertEqual(states["https://example.com/job/1"], "Ready for review")
            self.assertEqual(states["https://example.com/nojd"], "Discovered")
            self.assertTrue(result["ok"])


class WorkflowConcurrencyTests(unittest.TestCase):
    QUESTION = "Are you willing to relocate?"

    def _seeded(self, temp_dir):
        root = make_root(temp_dir)
        discovered = wf.discover_jobs(root, [posting()], today=TODAY)
        key = discovered["opportunities"][0]["workflow_key"]
        banks.add_question(self.QUESTION, "Yes", root=root)
        self.assertTrue(banks.approve_answer(self.QUESTION, root=root)["ok"])
        return root, key

    def _persist(self, root, key, record):
        state = wf.load_workflow_state(root)
        state["opportunities"][key]["questions"] = [copy.deepcopy(record)]
        wf.save_workflow_state(state, root)

    def _run_with_paused_workflow_write(self, root, paused_call, concurrent_call):
        state_path = profile_paths.workflow_path(root)
        original_write = wf.storage.write_json
        paused_at_write = threading.Event()
        release_write = threading.Event()
        concurrent_done = threading.Event()
        results = {}
        errors = []

        def wrapped_write(path, payload):
            if (
                Path(path) == state_path
                and threading.current_thread().name == "paused-thread"
                and not paused_at_write.is_set()
            ):
                paused_at_write.set()
                release_write.wait(10)
            return original_write(path, payload)

        def paused_worker():
            try:
                results["paused"] = paused_call()
            except Exception as error:  # pragma: no cover - failure diagnostic
                errors.append(error)

        def concurrent_worker():
            try:
                results["concurrent"] = concurrent_call()
            except Exception as error:  # pragma: no cover - failure diagnostic
                errors.append(error)
            finally:
                concurrent_done.set()

        with mock.patch.object(wf.storage, "write_json", side_effect=wrapped_write):
            paused = threading.Thread(target=paused_worker, name="paused-thread")
            paused.start()
            self.assertTrue(paused_at_write.wait(10))
            concurrent = threading.Thread(
                target=concurrent_worker, name="concurrent-thread"
            )
            concurrent.start()
            try:
                self.assertFalse(concurrent_done.wait(0.25))
            finally:
                release_write.set()
            paused.join(10)
            concurrent.join(10)
            self.assertFalse(paused.is_alive())
            self.assertFalse(concurrent.is_alive())
        self.assertEqual(errors, [])
        return results

    def test_concurrent_save_and_review_serialize_without_lost_update(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root, key = self._seeded(temp_dir)
            self._persist(root, key, {
                "question": self.QUESTION,
                "proposed_answer": "Old",
                "source": {"type": "user", "status": "approved",
                           "question": self.QUESTION},
                "status": "approved",
                "requires_user_confirmation": False,
                "auto_reusable": False,
                "confirmed_for_job": True,
                "confirmed_at": "2026-12-19T00:00:00",
                "jd_fingerprint": "stale-fingerprint",
            })
            results = self._run_with_paused_workflow_write(
                root,
                lambda: wf.review_question(root, key, self.QUESTION),
                lambda: wf.save_question_answer(root, key, self.QUESTION, "New"),
            )
            self.assertTrue(results["paused"]["ok"])
            self.assertTrue(results["concurrent"]["ok"])
            record = wf.load_workflow_state(root)["opportunities"][key]["questions"][0]
            self.assertEqual(record["proposed_answer"], "New")
            self.assertEqual(record["status"], "needs_review")
            self.assertIs(record["applied_to_application"], True)

    def test_concurrent_save_and_confirmation_serialize_without_lost_update(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root, key = self._seeded(temp_dir)
            results = self._run_with_paused_workflow_write(
                root,
                lambda: wf.save_question_answer(root, key, self.QUESTION, "New"),
                lambda: wf.confirm_question_for_job(
                    root, key, self.QUESTION, approve=True, answer="Confirmed"
                ),
            )
            self.assertTrue(results["paused"]["ok"])
            self.assertTrue(results["concurrent"]["ok"])
            record = wf.load_workflow_state(root)["opportunities"][key]["questions"][0]
            self.assertEqual(record["proposed_answer"], "Confirmed")
            self.assertEqual(record["status"], "confirmed_for_job")
            self.assertTrue(record["confirmed_for_job"])
            self.assertIs(record["applied_to_application"], True)

    def test_concurrent_review_and_jd_invalidation_serialize(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root, key = self._seeded(temp_dir)
            self._persist(root, key, {
                "question": self.QUESTION,
                "proposed_answer": "No",
                "source": {"type": "user", "status": "approved",
                           "question": self.QUESTION},
                "status": "approved",
                "requires_user_confirmation": False,
                "auto_reusable": False,
                "confirmed_for_job": True,
                "confirmed_at": "2026-12-19T00:00:00",
                "jd_fingerprint": "stale-fingerprint",
            })
            new_jd = STRONG_JD + "\nPreferred Qualifications:\n- C++ preferred\n"
            results = self._run_with_paused_workflow_write(
                root,
                lambda: wf.review_question(root, key, self.QUESTION),
                lambda: wf.attach_job_description(root, key, jd_text=new_jd),
            )
            self.assertTrue(results["paused"]["ok"])
            self.assertTrue(results["concurrent"]["ok"])
            self.assertTrue(results["concurrent"]["jd_changed"])
            entry = wf.load_workflow_state(root)["opportunities"][key]
            self.assertEqual(entry["jd_text"], new_jd)
            record = entry["questions"][0]
            self.assertEqual(record["proposed_answer"], "No")
            self.assertIs(record["applied_to_application"], True)
            self.assertFalse(record["confirmed_for_job"])

    def test_concurrent_saves_to_separate_questions_and_opportunities(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root, key = self._seeded(temp_dir)
            results = self._run_with_paused_workflow_write(
                root,
                lambda: wf.save_question_answer(root, key, "Question one?", "Answer A"),
                lambda: wf.save_question_answer(root, key, "Question two?", "Answer B"),
            )
            self.assertTrue(results["paused"]["ok"])
            self.assertTrue(results["concurrent"]["ok"])
            records = {
                record["question"]: record["proposed_answer"]
                for record in wf.load_workflow_state(root)["opportunities"][key]
                ["questions"]
            }
            self.assertEqual(records, {
                "Question one?": "Answer A",
                "Question two?": "Answer B",
            })
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            discovered = wf.discover_jobs(root, [
                posting(),
                posting(job_id="J2", url="https://example.com/job/2"),
            ], today=TODAY)
            key1, key2 = [item["workflow_key"] for item in
                          discovered["opportunities"]]
            results = self._run_with_paused_workflow_write(
                root,
                lambda: wf.save_question_answer(
                    root, key1, "Question one?", "Answer A"
                ),
                lambda: wf.save_question_answer(
                    root, key2, "Question one?", "Answer B"
                ),
            )
            self.assertTrue(results["paused"]["ok"])
            self.assertTrue(results["concurrent"]["ok"])
            state = wf.load_workflow_state(root)
            self.assertEqual(
                state["opportunities"][key1]["questions"][0]["proposed_answer"],
                "Answer A",
            )
            self.assertEqual(
                state["opportunities"][key2]["questions"][0]["proposed_answer"],
                "Answer B",
            )

    def test_cross_process_workflow_mutation_waits_for_workflow_lock(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root, key = self._seeded(temp_dir)
            ready = Path(temp_dir) / "child-ready"
            done = Path(temp_dir) / "child-done"
            script = (
                "import sys\n"
                "from pathlib import Path\n"
                "root, key, question, answer, ready, done, repo = sys.argv[1:8]\n"
                "sys.path[:0] = [str(Path(repo) / 'scripts'), "
                "str(Path(repo) / 'scripts' / 'runtime'), "
                "str(Path(repo) / 'scripts' / 'services')]\n"
                "from services import workflow_service as wf\n"
                "Path(ready).write_text('ready', encoding='utf-8')\n"
                "result = wf.save_question_answer(root, key, question, answer)\n"
                "if not result.get('ok'):\n"
                "    print(result)\n"
                "    raise SystemExit(2)\n"
                "Path(done).write_text('done', encoding='utf-8')\n"
            )
            env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
            with wf._workflow_mutation_lock(root):
                child = subprocess.Popen(
                    [sys.executable, "-B", "-c", script, str(root), key,
                     "Cross process question?", "Cross process answer",
                     str(ready), str(done), str(ROOT)],
                    cwd=str(ROOT), env=env, stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE, text=True,
                )
                deadline = time.monotonic() + 10
                while not ready.exists() and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertTrue(ready.exists())
                time.sleep(0.3)
                self.assertIsNone(child.poll())
                self.assertFalse(done.exists())
            stdout, stderr = child.communicate(timeout=30)
            self.assertEqual(child.returncode, 0, (stdout, stderr))
            self.assertTrue(done.exists())
            state = wf.load_workflow_state(root)
            record = next(
                item for item in state["opportunities"][key]["questions"]
                if item["question"] == "Cross process question?"
            )
            self.assertEqual(record["proposed_answer"], "Cross process answer")
            self.assertIs(record["applied_to_application"], True)


class TerminalWorkflowTests(unittest.TestCase):
    def test_cli_discover_review_inspect_select_and_isolation(self):
        default_profile_existed = (ROOT / "my_profile").exists()
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            postings_path = Path(temp_dir) / "postings.json"
            postings_path.write_text(json.dumps([posting()]), encoding="utf-8")
            env = {**os.environ, profile_paths.ENV_VAR: str(root),
                   "PYTHONDONTWRITEBYTECODE": "1"}
            discovered = run_cli(
                "workflow.py", "discover", "--postings", str(postings_path),
                "--today", TODAY.isoformat(), env=env,
            )
            self.assertEqual(discovered.returncode, 0, discovered.stderr)
            payload = json.loads(discovered.stdout)
            self.assertEqual(payload["counts"]["reviewed"], 1)
            key = payload["opportunities"][0]["workflow_key"]
            self.assertEqual(payload["opportunities"][0]["tier"], "A")

            text_review = run_cli("workflow.py", "review", "--text", env=env)
            self.assertEqual(text_review.returncode, 0, text_review.stderr)
            self.assertIn("ADAS Validation Engineer", text_review.stdout)
            self.assertIn("https://example.com/job/1", text_review.stdout)
            self.assertIn("Tier: A", text_review.stdout)
            self.assertNotIn(str(root), text_review.stdout)

            inspected = run_cli("workflow.py", "inspect", key, env=env)
            self.assertEqual(inspected.returncode, 0, inspected.stderr)
            self.assertEqual(json.loads(inspected.stdout)["match"]["tier"], "A")

            selected = run_cli("workflow.py", "select", key, env=env)
            self.assertEqual(selected.returncode, 0, selected.stderr)
            selected_payload = json.loads(selected.stdout)
            self.assertEqual(selected_payload["folder"], "[local path]")
            self.assertNotIn(str(root), selected.stdout)
            folders = [path for path in profile_paths.current_dir(root).iterdir()
                       if path.is_dir()]
            self.assertEqual(len(folders), 1)
            folder = folders[0]
            self.assertTrue(folder.is_dir())
            (folder / "tailoring.json").write_text(
                json.dumps(valid_tailoring_config(folder)), encoding="utf-8"
            )
            brief = run_cli("workflow.py", "prepare-resume", key, "--no-render", env=env)
            self.assertEqual(brief.returncode, 0, brief.stderr)
            self.assertTrue(json.loads(brief.stdout)["ok"])
            self.assertNotIn(str(root), brief.stdout)

            # Explicit approval/confirmation gates are visible in CLI behavior too.
            resume_approve = run_cli("workflow.py", "review-resume", key, env=env)
            self.assertEqual(resume_approve.returncode, 1)
            sub_approve = run_cli("workflow.py", "approve-submission", key, env=env)
            self.assertEqual(sub_approve.returncode, 1)
            record_refused = run_cli("workflow.py", "record-submission", key, env=env)
            self.assertEqual(record_refused.returncode, 1)
            self.assertEqual((ROOT / "my_profile").exists(), default_profile_existed)

    def test_cli_review_question_separates_existing_answer_from_suggestion(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            discovered = wf.discover_jobs(root, [posting()], today=TODAY)
            key = discovered["opportunities"][0]["workflow_key"]
            banks.add_question("Willing to relocate?", "Yes", root=root)
            self.assertTrue(banks.approve_answer("Willing to relocate?", root=root)["ok"])
            saved = wf.save_question_answer(
                root, key, "Are you willing to relocate?", "No"
            )
            self.assertTrue(saved["ok"])
            entry_before = copy.deepcopy(
                wf.load_workflow_state(root)["opportunities"][key]
            )
            bank_path = profile_paths.answers_path(root)
            bank_before = bank_path.read_bytes()
            env = {**os.environ, profile_paths.ENV_VAR: str(root),
                   "PYTHONDONTWRITEBYTECODE": "1"}
            reviewed = run_cli(
                "workflow.py", "review-question", key, "Are you willing to relocate?",
                env=env,
            )
            self.assertEqual(reviewed.returncode, 0, reviewed.stderr)
            payload = json.loads(reviewed.stdout)
            self.assertTrue(payload["application_answer_present"])
            self.assertEqual(payload["proposed_answer"], "No")
            self.assertEqual(payload["source"]["type"], "user")
            self.assertEqual(payload["status"], "needs_review")
            self.assertFalse(payload["auto_reusable"])
            self.assertTrue(payload["suggestion"]["read_only"])
            self.assertEqual(payload["suggestion"]["answer"], "Yes")
            self.assertTrue(payload["suggestion"]["requires_explicit_user_action"])
            self.assertEqual(
                wf.load_workflow_state(root)["opportunities"][key], entry_before
            )
            self.assertEqual(bank_path.read_bytes(), bank_before)

    def test_cli_review_question_preserves_legacy_user_input_answer(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            discovered = wf.discover_jobs(root, [posting()], today=TODAY)
            key = discovered["opportunities"][0]["workflow_key"]
            question = "Are you willing to relocate?"
            banks.add_question(question, "Yes", root=root)
            self.assertTrue(banks.approve_answer(question, root=root)["ok"])
            state = wf.load_workflow_state(root)
            record = {
                "question": question,
                "proposed_answer": "   ",
                "answer": "No",
                "source": {"type": "user_input", "status": "legacy"},
                "status": "needs_review",
                "requires_user_confirmation": True,
                "auto_reusable": False,
                "confirmed_for_job": False,
            }
            state["opportunities"][key]["questions"] = [copy.deepcopy(record)]
            wf.save_workflow_state(state, root)
            entry_before = copy.deepcopy(
                wf.load_workflow_state(root)["opportunities"][key]
            )
            state_path = profile_paths.workflow_path(root)
            workflow_before = state_path.read_bytes()
            bank_path = profile_paths.answers_path(root)
            bank_before = bank_path.read_bytes()
            env = {**os.environ, profile_paths.ENV_VAR: str(root),
                   "PYTHONDONTWRITEBYTECODE": "1"}
            reviewed = run_cli(
                "workflow.py", "review-question", key, question, env=env
            )
            self.assertEqual(reviewed.returncode, 0, reviewed.stderr)
            payload = json.loads(reviewed.stdout)
            self.assertTrue(payload["application_answer_present"])
            self.assertTrue(payload["existing_application_answer"])
            self.assertEqual(payload["proposed_answer"], "No")
            self.assertEqual(payload["source"], record["source"])
            self.assertEqual(payload["status"], "needs_review")
            self.assertTrue(payload["requires_user_confirmation"])
            self.assertFalse(payload["auto_reusable"])
            self.assertFalse(payload["confirmed_for_job"])
            self.assertEqual(payload["record"], record)
            self.assertTrue(payload["suggestion"]["read_only"])
            self.assertTrue(payload["suggestion"]["requires_explicit_user_action"])
            self.assertFalse(payload["suggestion"]["auto_reusable"])
            self.assertEqual(payload["suggestion"]["answer"], "Yes")
            self.assertEqual(payload["answer_bank_suggestion"], payload["suggestion"])
            self.assertEqual(
                wf.load_workflow_state(root)["opportunities"][key], entry_before
            )
            self.assertEqual(state_path.read_bytes(), workflow_before)
            self.assertEqual(bank_path.read_bytes(), bank_before)

    def test_cli_adapters_redact_local_paths(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            discovered = wf.discover_jobs(root, [posting()], today=TODAY)
            key = discovered["opportunities"][0]["workflow_key"]
            selected = wf.select_opportunity(root, key)
            folder = Path(selected["folder"])
            env = {**os.environ, profile_paths.ENV_VAR: str(root),
                   "PYTHONDONTWRITEBYTECODE": "1"}

            matched = run_cli(
                "match_job.py", "evaluate", "--job-folder", str(folder), env=env
            )
            self.assertEqual(matched.returncode, 0, matched.stderr)
            payload = json.loads(matched.stdout)
            self.assertEqual(payload["job"]["folder"], "[local path]")
            self.assertNotIn(str(folder), matched.stdout)
            self.assertNotIn(str(root), matched.stdout)

            source = Path(temp_dir) / "fixture_resume.md"
            source.write_text(
                "Fixture User\nfixture@example.com | 555-010-0100\n"
                "SKILLS\nPython, CANoe\n",
                encoding="utf-8",
            )
            resume = run_cli("onboarding.py", "resume", str(source), env=env)
            self.assertEqual(resume.returncode, 0, resume.stderr)
            resume_payload = json.loads(resume.stdout)
            self.assertEqual(resume_payload["artifact"], "[local path]")
            self.assertEqual(resume_payload["master_resume"], "[local path]")
            self.assertNotIn(str(root), resume.stdout)
            self.assertNotIn(str(source), resume.stdout)

            status_text = run_cli("onboarding.py", "status", "--text", env=env)
            self.assertEqual(status_text.returncode, 0, status_text.stderr)
            self.assertIn("Profile root:", status_text.stdout)
            self.assertNotIn(str(root), status_text.stdout)


if __name__ == "__main__":
    unittest.main()
