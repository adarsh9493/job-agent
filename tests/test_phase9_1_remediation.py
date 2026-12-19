"""Phase 9.1 audit-remediation regression tests.

All tests use temporary profile roots, injected fetchers/builders, and mocked network responses.
No real profile, legacy `data/`, or external network is used.
"""
from __future__ import annotations

import base64
import copy
import hashlib
import json
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
from datetime import date, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
for sub in ("scripts", "scripts/runtime", "scripts/scan", "scripts/tailoring"):
    path = str(ROOT / sub)
    if path not in sys.path:
        sys.path.insert(0, path)

import fresh_scan  # noqa: E402
import profile_paths  # noqa: E402
from services import (  # noqa: E402
    answer_bank_service as banks,
    job_normalization,
    profile_service,
    scanning_service,
    tracker_service,
    ui_api_service as ui,
    workflow_service as wf,
)

TODAY = date.today()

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

COMPANIES_FIXTURE = (
    "# Target Companies\n\n"
    "| # | Company | Sector | Careers URL | ATS |\n"
    "|---|---|---|---|---|\n"
    "| 1 | Fixture Motors | Automotive | https://example.com/jobs | Workday |\n"
)

COMPANIES_LUCID = (
    "# Target Companies\n\n"
    "| # | Company | Sector | Careers URL | ATS |\n"
    "|---|---|---|---|---|\n"
    "| 1 | Lucid Motors | Automotive | https://example.com | Greenhouse |\n"
)

TAILORING_BASE = {
    "PROJECTS": {},
    "EXPERIENCE": (
        "<p><strong>ADAS Validation Engineer</strong>, Fixture Motors (2020 - Present)</p>"
        "<ul><li>Developed HIL test plans and test automation for ADAS features.</li>"
        "<li>Analyzed requirements and logged defects.</li></ul>"
    ),
    "EDUCATION": "<p>B.S. Mechanical Engineering</p>",
}

TAILORING_CONFIG = {
    "summary": "ADAS validation engineer with Python, CANoe, HIL test and test automation.",
    "skills": [["Tools", "Python, CANoe"], ["Validation", "HIL, ADAS validation"]],
    "project_order": [],
    "cover_paras": ["Fixture cover letter based on verified ADAS validation experience."],
    "cover_company": "Fixture Motors",
    "cover_addr": "Detroit, MI",
}


def make_root(temp_dir: str, *, companies: str | None = COMPANIES_FIXTURE,
              tracker: bool = True, master_bytes: bytes | None = None,
              profile: dict | None = None) -> Path:
    root = Path(temp_dir) / "profile"
    profile_service.initialize_profile(root)
    saved = profile_service.save_profile(copy.deepcopy(profile or STRONG_PROFILE), root)
    assert saved["ok"], saved
    if companies is not None:
        (root / "career" / "preferences" / "companies.md").write_text(
            companies, encoding="utf-8"
        )
    if tracker:
        tracker_service.initialize_tracker(root)
    (profile_paths.resume_dir(root) / "tailoring-base.json").write_text(
        json.dumps(TAILORING_BASE), encoding="utf-8"
    )
    if master_bytes is not None:
        (profile_paths.resume_dir(root) / "master_resume.docx").write_bytes(master_bytes)
    return root


def posting(title="ADAS Validation Engineer", company="Fixture Motors",
            posted=TODAY.isoformat(), url="https://example.com/job/1",
            job_id="J1", jd_text=STRONG_JD, location="Detroit, MI", **extra) -> dict:
    item = {
        "title": title, "company": company, "location": location,
        "posted": posted, "url": url, "job_id": job_id,
        "source": "fixture-scanner", "jd_text": jd_text,
    }
    item.update(extra)
    return item


def fake_builder(folder, root, *, payload=b"%PDF-fixture-resume", fail=False):
    if fail:
        return {"ok": False, "error": "fixture renderer unavailable", "generated_files": []}
    folder = Path(folder)
    resume = folder / "Fixture_User_Resume.pdf"
    cover = folder / "Fixture_User_CoverLetter.pdf"
    resume.write_bytes(payload)
    cover.write_bytes(b"%PDF-fixture-cover")
    generated_resume = profile_paths.generated_resumes(root) / folder.name / resume.name
    generated_cover = profile_paths.generated_cover_letters(root) / folder.name / cover.name
    generated_resume.parent.mkdir(parents=True, exist_ok=True)
    generated_cover.parent.mkdir(parents=True, exist_ok=True)
    generated_resume.write_bytes(resume.read_bytes())
    generated_cover.write_bytes(cover.read_bytes())
    return {"ok": True, "generated_files": [
        str(resume), str(cover), str(generated_resume), str(generated_cover),
    ]}


def _fake_windows_path(*parts: str) -> str:
    return "C:" + chr(92) + chr(92).join(parts)


def call(root, method: str, path: str, payload=None, **kwargs):
    return ui.dispatch(method, path, payload, root=root, **kwargs)


def assert_ok(response):
    status, payload = response
    if status != 200 or not payload.get("ok"):
        raise AssertionError(f"expected ok response, got status={status} payload={payload}")
    return payload


def write_tailoring_config(root: Path, key: str) -> Path:
    selected = wf.select_opportunity(root, key)
    assert selected["ok"], selected
    folder = Path(selected["folder"])
    (folder / "tailoring.json").write_text(json.dumps(TAILORING_CONFIG), encoding="utf-8")
    return folder


def ready_submitted(temp_dir: str, *, tracker: bool = True, jd_text: str = STRONG_JD):
    root = make_root(temp_dir, tracker=tracker)
    discovered = wf.discover_jobs(root, [posting(jd_text=jd_text)], today=TODAY)
    assert discovered["ok"], discovered
    key = discovered["opportunities"][0]["workflow_key"]
    folder = write_tailoring_config(root, key)
    assert wf.prepare_resume(root, key, builder=fake_builder)["ok"]
    assert wf.approve_resume(root, key, approve=True)["ok"]
    assert wf.mark_questions_reviewed(root, key, confirm=True)["ok"]
    assert wf.approve_submission(root, key, approve=True)["ok"]
    recorded = wf.record_submission(root, key, confirm=True)
    assert recorded["ok"], recorded
    assert wf.inspect_opportunity(root, key)["workflow_state"] == "Submitted by user"
    return root, key, folder


class H1IdentitySafetyTests(unittest.TestCase):
    def test_generic_careers_url_does_not_merge_distinct_jobs(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            postings = [
                posting(title="ADAS Validation Engineer", job_id="",
                        url="https://example.com/careers", jd_text=""),
                posting(title="ADAS Test Engineer", job_id="",
                        url="https://example.com/careers", jd_text=""),
            ]
            result = wf.discover_jobs(root, postings, today=TODAY)
            self.assertTrue(result["ok"])
            self.assertEqual(result["counts"]["reviewed"], 2)
            self.assertEqual(result["counts"]["filtered"], 0)
            state = wf.load_workflow_state(root)
            self.assertEqual(len(state["order"]), 2)
            titles = {entry["job"]["title"] for entry in state["opportunities"].values()}
            self.assertEqual(titles, {"ADAS Validation Engineer", "ADAS Test Engineer"})

    def test_generic_url_same_title_different_location_not_merged(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            result = wf.discover_jobs(root, [
                posting(job_id="", url="https://example.com/careers",
                        location="Detroit, MI", jd_text=""),
                posting(job_id="", url="https://example.com/careers",
                        location="Austin, TX", jd_text=""),
            ], today=TODAY)
            self.assertEqual(result["counts"]["reviewed"], 2)
            self.assertEqual(result["counts"]["filtered"], 0)

    def test_fragment_based_job_urls_not_merged(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            result = wf.discover_jobs(root, [
                posting(job_id="", url="https://example.com/careers#job-a", jd_text=""),
                posting(job_id="", url="https://example.com/careers#job-b", jd_text=""),
            ], today=TODAY)
            self.assertEqual(result["counts"]["reviewed"], 2)
            self.assertEqual(result["counts"]["filtered"], 0)
            self.assertFalse(job_normalization.jobs_identity_match(
                {"company": "Fixture Motors", "title": "ADAS Validation Engineer",
                 "url": "https://example.com/careers#job-a"},
                {"company": "Fixture Motors", "title": "ADAS Validation Engineer",
                 "url": "https://example.com/careers#job-b"},
            ))

    def test_tracking_parameter_url_variants_dedupe_and_rescan_same_entry(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            first_url = "https://example.com/job/123?utm_source=a&fbclid=fb"
            second_url = "https://www.example.com/job/123/?gclid=g"
            result = wf.discover_jobs(root, [
                posting(job_id="", url=first_url, jd_text="",
                        title="ADAS Validation Engineer"),
                posting(job_id="", url=second_url, jd_text="",
                        title="ADAS Validation Engineer"),
            ], today=TODAY)
            self.assertEqual(result["counts"]["reviewed"], 1)
            self.assertEqual(result["counts"]["filtered"], 1)
            self.assertTrue(any("duplicate" in item["reason"]
                                for item in result["filtered"]))
            rescanned = wf.discover_jobs(root, [posting(
                job_id="", url="https://example.com/job/123?utm_medium=email",
                jd_text="", title="ADAS Validation Engineer",
            )], today=TODAY)
            self.assertEqual(rescanned["counts"]["reviewed"], 1)
            state = wf.load_workflow_state(root)
            self.assertEqual(len(state["order"]), 1)

    def test_same_job_id_matches_url_variants(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            discovered = wf.discover_jobs(root, [posting(
                job_id="ID-1", url="https://example.com/job/1", jd_text=STRONG_JD,
            )], today=TODAY)
            key = discovered["opportunities"][0]["workflow_key"]
            attached = wf.attach_job_description(root, key, jd_text=STRONG_JD)
            self.assertTrue(attached["ok"])
            rescanned = wf.discover_jobs(root, [posting(
                job_id="id 1", url="https://example.com/other/path?utm_source=x",
                jd_text="",
            )], today=TODAY)
            self.assertEqual(rescanned["counts"]["reviewed"], 1)
            state = wf.load_workflow_state(root)
            self.assertEqual(len(state["order"]), 1)
            self.assertEqual(state["opportunities"][key]["jd_text"], STRONG_JD)

    def test_conflicting_job_ids_on_same_domain_not_merged(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            shared_url = "https://example.com/job/shared"
            result = wf.discover_jobs(root, [
                posting(job_id="A1", url=shared_url, jd_text=""),
                posting(job_id="A2", url=shared_url, jd_text=""),
            ], today=TODAY)
            self.assertEqual(result["counts"]["reviewed"], 2)
            self.assertEqual(result["counts"]["filtered"], 0)
            tracker_service.add_application(
                "Fixture Motors", "ADAS Validation Engineer", root=root,
                job_id="A1", url=shared_url, status="Applied",
            )
            with tempfile.TemporaryDirectory() as second_dir:
                root2 = make_root(second_dir)
                tracker_service.add_application(
                    "Fixture Motors", "ADAS Validation Engineer", root=root2,
                    job_id="A1", url=shared_url, status="Applied",
                )
                not_duplicate = wf.discover_jobs(root2, [posting(
                    job_id="A2", url=shared_url, jd_text="",
                )], today=TODAY)
                self.assertEqual(not_duplicate["counts"]["reviewed"], 1)
                self.assertEqual(not_duplicate["counts"]["filtered"], 0)

    def test_missing_ids_tracker_and_folder_safe_identity(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            tracker_service.add_application(
                "Fixture Motors", "ADAS Validation Engineer", root=root,
                job_id="", url="https://example.com/careers", status="Applied",
            )
            folder = profile_paths.current_dir(root) / "Role_A"
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "job.json").write_text(json.dumps({
                "company": "Fixture Motors", "title": "ADAS Validation Engineer",
                "url": "https://example.com/careers", "location": "Detroit, MI",
            }), encoding="utf-8")
            result = wf.discover_jobs(root, [posting(
                job_id="", title="ADAS Test Engineer",
                url="https://example.com/careers", jd_text="",
            )], today=TODAY)
            self.assertEqual(result["counts"]["reviewed"], 1)
            self.assertEqual(result["counts"]["filtered"], 0)
            dup = wf.discover_jobs(root, [posting(
                job_id="", title="ADAS Validation Engineer",
                url="https://example.com/careers", jd_text="",
            )], today=TODAY)
            self.assertEqual(dup["counts"]["filtered"], 1)
            self.assertTrue(any("duplicate" in item["reason"] for item in dup["filtered"]))


class H2SubmittedProtectionTests(unittest.TestCase):
    def test_submitted_opportunity_unchanged_jd_rescan_is_noop(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root, key, _folder = ready_submitted(temp_dir)
            before = wf.inspect_opportunity(root, key)
            rescanned = wf.discover_jobs(root, [posting()], today=TODAY)
            self.assertTrue(rescanned["ok"])
            after = wf.inspect_opportunity(root, key)
            self.assertEqual(after["workflow_state"], "Submitted by user")
            self.assertEqual(after["job"], before["job"])
            self.assertEqual(after["jd_text"], before["jd_text"])
            self.assertEqual(after["jd_meta"], before["jd_meta"])
            self.assertEqual(after["match"], before["match"])
            self.assertEqual(after["submission"], before["submission"])
            self.assertFalse(after.get("post_submission_changes"))
            self.assertEqual(tracker_service.summary(root)["total"], 1)

    def test_submitted_opportunity_changed_jd_rescan_flags_without_overwrite(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root, key, _folder = ready_submitted(temp_dir)
            before = wf.inspect_opportunity(root, key)
            changed_jd = STRONG_JD + "\nAdditional requirement: C++ preferred.\n"
            rescanned = wf.discover_jobs(root, [posting(jd_text=changed_jd)], today=TODAY)
            self.assertTrue(rescanned["ok"])
            after = wf.inspect_opportunity(root, key)
            self.assertEqual(after["workflow_state"], "Submitted by user")
            self.assertEqual(after["job"], before["job"])
            self.assertEqual(after["jd_text"], before["jd_text"])
            self.assertEqual(after["jd_meta"], before["jd_meta"])
            self.assertEqual(after["match"], before["match"])
            self.assertEqual(after["submission"], before["submission"])
            changes = after["post_submission_changes"]
            self.assertEqual(len(changes), 1)
            self.assertIn("job_description", changes[0]["changed_fields"])
            self.assertIn("C++ preferred", changes[0]["incoming_jd_text"])
            self.assertTrue(after["post_submission_review_required"])
            self.assertEqual(tracker_service.summary(root)["total"], 1)

            detail = assert_ok(call(root, "GET", f"/api/opportunities/{key}"))
            self.assertEqual(detail["workflow_state"], "Submitted by user")
            self.assertEqual(detail["jd_text"], before["jd_text"])
            self.assertTrue(detail["post_submission_review_required"])
            self.assertEqual(len(detail["post_submission_changes"]), 1)
            dashboard = assert_ok(call(root, "GET", "/api/dashboard"))
            self.assertTrue(any(item.get("kind") == "post_submission_change"
                                for item in dashboard.get("review_items", [])))

    def test_followup_opportunity_changed_jd_preserves_snapshot(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root, key, _folder = ready_submitted(temp_dir)
            self.assertTrue(wf.follow_up(root, key, note="Recruiter screen booked")["ok"])
            before = wf.inspect_opportunity(root, key)
            self.assertEqual(before["workflow_state"], "Follow-up / completed")
            wf.discover_jobs(root, [posting(
                jd_text=STRONG_JD + "\nDifferent requirement: Rust.\n"
            )], today=TODAY)
            after = wf.inspect_opportunity(root, key)
            self.assertEqual(after["workflow_state"], "Follow-up / completed")
            self.assertEqual(after["follow_up_note"], "Recruiter screen booked")
            self.assertEqual(after["job"], before["job"])
            self.assertEqual(after["jd_text"], before["jd_text"])
            self.assertEqual(after["match"], before["match"])
            self.assertEqual(len(after["post_submission_changes"]), 1)

    def test_submitted_tracker_unavailable_changed_jd_and_sync(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root, key, _folder = ready_submitted(temp_dir, tracker=False)
            before = wf.inspect_opportunity(root, key)
            self.assertFalse(before["submission"]["tracker_recorded"])
            changed_jd = STRONG_JD + "\nAdditional requirement: C++ preferred.\n"
            wf.discover_jobs(root, [posting(jd_text=changed_jd)], today=TODAY)
            after = wf.inspect_opportunity(root, key)
            self.assertEqual(after["workflow_state"], "Submitted by user")
            self.assertEqual(after["jd_text"], before["jd_text"])
            self.assertEqual(len(after["post_submission_changes"]), 1)
            self.assertFalse(profile_paths.tracker_path(root).exists())
            tracker_service.initialize_tracker(root)
            synced = wf.record_submission(root, key, confirm=True)
            self.assertTrue(synced["ok"])
            self.assertTrue(synced["already_recorded"])
            self.assertTrue(synced["tracker_recorded"])
            self.assertEqual(tracker_service.summary(root)["total"], 1)
            self.assertEqual(
                len(wf.inspect_opportunity(root, key)["post_submission_changes"]), 1
            )

    def test_manual_jd_attachment_to_submitted_opportunity_preserves_snapshot(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root, key, _folder = ready_submitted(temp_dir)
            before = wf.inspect_opportunity(root, key)
            changed_jd = STRONG_JD + "\nManual post-submission replacement attempt.\n"
            attached = wf.attach_job_description(root, key, jd_text=changed_jd,
                                                 filename="replacement.md")
            self.assertTrue(attached["ok"])
            self.assertTrue(attached["snapshot_preserved"])
            self.assertTrue(attached["jd_changed"])
            self.assertFalse(attached["approvals_invalidated"])
            after = wf.inspect_opportunity(root, key)
            self.assertEqual(after["workflow_state"], "Submitted by user")
            self.assertEqual(after["job"], before["job"])
            self.assertEqual(after["jd_text"], before["jd_text"])
            self.assertEqual(after["jd_meta"], before["jd_meta"])
            self.assertEqual(after["match"], before["match"])
            changes = after["post_submission_changes"]
            self.assertEqual(len(changes), 1)
            self.assertEqual(changes[0]["source"], "jd_attachment")
            self.assertIn("Manual post-submission", changes[0]["incoming_jd_text"])

            repeat = wf.attach_job_description(root, key, jd_text=changed_jd)
            self.assertTrue(repeat["ok"])
            self.assertTrue(repeat["snapshot_preserved"])
            self.assertIsNone(repeat["post_submission_change"])
            self.assertEqual(
                len(wf.inspect_opportunity(root, key)["post_submission_changes"]), 1
            )
            same = wf.attach_job_description(root, key, jd_text=STRONG_JD)
            self.assertTrue(same["ok"])
            self.assertFalse(same["jd_changed"])
            self.assertTrue(same["snapshot_preserved"])
            invalid_name = wf.attach_job_description(
                root, key, jd_text=changed_jd, filename="../outside.md"
            )
            self.assertFalse(invalid_name["ok"])
            self.assertEqual(wf.inspect_opportunity(root, key)["jd_text"],
                             before["jd_text"])

    def test_repeated_post_submission_scans_are_idempotent(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root, key, _folder = ready_submitted(temp_dir)
            before = wf.inspect_opportunity(root, key)
            changed_a = STRONG_JD + "\nAdditional requirement: C++ preferred.\n"
            changed_b = STRONG_JD + "\nAdditional requirement: Rust preferred.\n"
            for _ in range(3):
                wf.discover_jobs(root, [posting(jd_text=changed_a)], today=TODAY)
            after_a = wf.inspect_opportunity(root, key)
            self.assertEqual(after_a["workflow_state"], "Submitted by user")
            self.assertEqual(len(after_a["post_submission_changes"]), 1)
            wf.discover_jobs(root, [posting(jd_text=changed_b)], today=TODAY)
            after_b = wf.inspect_opportunity(root, key)
            self.assertEqual(after_b["workflow_state"], "Submitted by user")
            self.assertEqual(len(after_b["post_submission_changes"]), 2)
            self.assertEqual(after_b["job"], before["job"])
            self.assertEqual(after_b["jd_text"], before["jd_text"])
            self.assertEqual(after_b["match"], before["match"])
            self.assertEqual(tracker_service.summary(root)["total"], 1)


class H3ConfirmationInvalidationTests(unittest.TestCase):
    def test_jd_change_invalidates_question_and_legal_confirmations(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            profile = copy.deepcopy(STRONG_PROFILE)
            profile.pop("work_authorization")
            root = make_root(temp_dir, profile=profile, tracker=False)
            jd = STRONG_JD + (
                "\nAuthorized to work in the United States without sponsorship.\n"
            )
            discovered = wf.discover_jobs(root, [posting(jd_text=jd)], today=TODAY)
            key = discovered["opportunities"][0]["workflow_key"]
            detail = wf.inspect_opportunity(root, key)
            fp_before = detail["jd_meta"]["fingerprint"]
            self.assertTrue(fp_before)

            question = "Do you require visa sponsorship?"
            reviewed = wf.review_question(root, key, question)
            self.assertEqual(reviewed["status"], "restricted")
            confirmed = wf.confirm_question_for_job(
                root, key, question, approve=True, answer="No"
            )
            self.assertTrue(confirmed["ok"])
            self.assertEqual(confirmed["record"]["jd_fingerprint"], fp_before)
            self.assertTrue(wf.confirm_legal_constraint(
                root, key, "work_authorization", approve=True, note="fixture"
            )["ok"])
            self.assertTrue(wf.confirm_legal_constraint(
                root, key, "sponsorship", approve=True, note="fixture"
            )["ok"])
            self.assertTrue(wf.mark_questions_reviewed(root, key, confirm=True)["ok"])
            legal = wf.inspect_opportunity(root, key)["legal_confirmations"]
            self.assertEqual(legal["work_authorization"]["jd_fingerprint"], fp_before)

            changed = wf.attach_job_description(
                root, key, jd_text=jd + "\nAdditional preferred qualification: C++.\n"
            )
            self.assertTrue(changed["ok"])
            self.assertTrue(changed["jd_changed"])
            self.assertTrue(changed["approvals_invalidated"])
            after_change = wf.inspect_opportunity(root, key)
            fp_after = after_change["jd_meta"]["fingerprint"]
            self.assertNotEqual(fp_after, fp_before)
            self.assertEqual(after_change["legal_confirmations"], {})
            self.assertFalse(after_change["questions_reviewed"])
            question_record = next(
                record for record in after_change["questions"]
                if record["question"] == question
            )
            self.assertFalse(question_record["confirmed_for_job"])
            self.assertTrue(question_record["requires_user_confirmation"])
            self.assertFalse(question_record["auto_reusable"])
            self.assertEqual(question_record["status"], "restricted")

            stale_reviewed = wf.mark_questions_reviewed(root, key, confirm=True)
            self.assertFalse(stale_reviewed["ok"])
            self.assertIn(question, stale_reviewed["blockers"])
            blockers = wf.submission_review(root, key)["blockers"]
            self.assertTrue(any("question requires explicit confirmation" in blocker
                                for blocker in blockers))
            self.assertTrue(any("legal/eligibility confirmation required" in blocker
                                for blocker in blockers))

            fresh_question = wf.confirm_question_for_job(
                root, key, question, approve=True, answer="No"
            )
            self.assertTrue(fresh_question["ok"])
            self.assertEqual(fresh_question["record"]["jd_fingerprint"], fp_after)
            self.assertTrue(wf.confirm_legal_constraint(
                root, key, "work_authorization", approve=True
            )["ok"])
            self.assertTrue(wf.confirm_legal_constraint(
                root, key, "sponsorship", approve=True
            )["ok"])
            self.assertTrue(wf.mark_questions_reviewed(root, key, confirm=True)["ok"])
            blockers_after = wf.submission_review(root, key)["blockers"]
            self.assertFalse(any("question requires explicit confirmation" in blocker
                                 for blocker in blockers_after))
            self.assertFalse(any("legal/eligibility confirmation required" in blocker
                                 for blocker in blockers_after))
            # Workflow question confirmations never create global Answer Bank entries.
            self.assertFalse(any(
                item["question"] == question
                for item in banks.list_answers(root=root)
                if isinstance(item, dict)
            ))

    def test_rescan_jd_change_also_invalidates_confirmations(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir, tracker=False)
            discovered = wf.discover_jobs(root, [posting()], today=TODAY)
            key = discovered["opportunities"][0]["workflow_key"]
            wf.review_question(root, key, "Do you require visa sponsorship?")
            wf.confirm_question_for_job(
                root, key, "Do you require visa sponsorship?", approve=True, answer="No"
            )
            self.assertTrue(wf.mark_questions_reviewed(root, key, confirm=True)["ok"])
            wf.discover_jobs(root, [posting(
                jd_text=STRONG_JD + "\nAdditional requirement: Rust.\n"
            )], today=TODAY)
            info = wf.inspect_opportunity(root, key)
            self.assertFalse(info["questions_reviewed"])
            record = next(r for r in info["questions"]
                          if r["question"] == "Do you require visa sponsorship?")
            self.assertFalse(record["confirmed_for_job"])
            self.assertTrue(record["requires_user_confirmation"])
            self.assertFalse(wf.mark_questions_reviewed(root, key, confirm=True)["ok"])


class FakeResponse:
    def __init__(self, raw: bytes):
        self.raw = raw

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self, size=None):
        if size is None:
            return self.raw
        return self.raw[:size]


class M1ScanReportingTests(unittest.TestCase):
    def test_partial_pagination_detected_for_rivian_mcloud_hawksearch(self):
        # Rivian: known total 20, page 1 has 10, page 2 is prematurely empty.
        rivian_pages = [
            {"jobs": [{"title": "T", "full_location": "US",
                       "posted_date": TODAY.isoformat(), "req_id": str(i)}
                      for i in range(10)], "totalCount": 20},
            {"jobs": []},
        ]
        diag = {}
        with mock.patch.object(fresh_scan, "http_json", side_effect=rivian_pages):
            jobs = fresh_scan.fetch_board({"type": "rivian_api"}, diagnostics=diag)
        self.assertEqual(len(jobs), 10)
        self.assertTrue(diag["partial"])
        self.assertTrue(any("expected total" in warning for warning in diag["warnings"]))

        # m-cloud: totalHits says 20 but page 2 is empty.
        mcloud_pages = [
            {"searchResults": [{"job": {"title": "T", "id": str(i),
                                        "open_date": TODAY.isoformat(),
                                        "primary_city": "Detroit",
                                        "primary_state": "MI"}}
                               for i in range(10)], "totalHits": 20},
            {"searchResults": [], "totalHits": 20},
        ]
        diag = {}
        with mock.patch.object(fresh_scan, "http_json", side_effect=mcloud_pages):
            jobs = fresh_scan.fetch_board({
                "type": "mcloud", "host": "example.test", "org": "fixture",
                "base": "https://example.test",
            }, diagnostics=diag)
        self.assertEqual(len(jobs), 10)
        self.assertTrue(diag["partial"])
        self.assertTrue(any("expected total" in warning for warning in diag["warnings"]))

        # HawkSearch: NofPages says 2 but page 2 returns no results.
        hawk_pages = [
            {"Results": [{"Document": {"title": ["T"], "id": ["1"],
                                       "link": ["https://example.test/1"],
                                       "created_moment": [TODAY.isoformat()],
                                       "primarylocation": ["Detroit"]}}],
             "Pagination": {"NofPages": 2}},
            {"Results": [], "Pagination": {"NofPages": 2}},
        ]
        diag = {}
        with mock.patch.object(fresh_scan, "http_json", side_effect=hawk_pages):
            jobs = fresh_scan.fetch_board({
                "type": "hawksearch", "host": "example.test", "guid": "guide",
            }, diagnostics=diag)
        self.assertEqual(len(jobs), 1)
        self.assertTrue(diag["partial"])
        self.assertTrue(any("expected 2 page" in warning for warning in diag["warnings"]))

    def test_gm_markup_and_detail_failures_report_partial_and_propagate_warning(self):
        diag = {}
        with mock.patch.object(fresh_scan, "http_text",
                               return_value="<html>changed layout, no cards</html>"):
            jobs = fresh_scan.fetch_board({
                "type": "gm_html", "base": "https://search-careers.gm.test",
            }, diagnostics=diag)
        self.assertEqual(jobs, [])
        self.assertTrue(diag["partial"])
        self.assertTrue(any("no job cards" in warning for warning in diag["warnings"]))

        listing = (
            '<div class="card card-job"><a class="stretched-link" '
            'href="/en/jobs/jr-12345/adas-validation">ADAS Validation Engineer</a>'
            '<svg><use xlink:href="sprite.svg#map-marker"></use></svg>Detroit</div>'
        )
        diag = {}
        with mock.patch.object(fresh_scan, "http_text",
                               side_effect=[listing, "", None]):
            jobs = fresh_scan.fetch_board({
                "type": "gm_html", "base": "https://search-careers.gm.test",
            }, diagnostics=diag)
        self.assertEqual(len(jobs), 1)
        self.assertEqual(jobs[0]["posted"], "")
        self.assertTrue(diag["partial"])
        self.assertTrue(any("detail page" in warning for warning in diag["warnings"]))

        fake_scanner = SimpleNamespace(
            BOARDS={"lucid": [{"type": "gm_html", "base": "https://search-careers.gm.test"}]},
            BOARD_FIXES={},
            fetch_board=fresh_scan.fetch_board,
        )
        with mock.patch.object(fresh_scan, "http_text",
                               return_value="<html>changed layout, no cards</html>"):
            result = scanning_service.scan_approved_companies(
                companies=["Lucid Motors"], scanner=fake_scanner,
            )
        record = result["companies"][0]
        self.assertEqual(result["status"], "partial")
        self.assertEqual(record["scan_state"], "partial")
        self.assertTrue(any("no job cards" in warning for warning in record["warnings"]))
        self.assertTrue(any("no job cards" in warning for warning in result["warnings"]))

    def test_scan_outcomes_consistent_for_mixed_malformed_and_unsupported(self):
        def mixed_fetcher(spec):
            if spec.get("token") == "lucid":
                return [posting(company="Lucid Motors", url="https://example.com/1",
                                job_id="L1", jd_text="")]
            return []

        mixed = scanning_service.scan_approved_companies(
            companies=["Lucid Motors", "Motional"], fetcher=mixed_fetcher, root=None
        )
        self.assertEqual(mixed["status"], "success")
        self.assertTrue(mixed["outcome"]["success"])
        self.assertFalse(mixed["outcome"]["empty_scan"])
        self.assertEqual(mixed["outcomes"]["success"], 1)
        self.assertEqual(mixed["outcomes"]["empty"], 1)

        malformed = scanning_service.scan_approved_companies(
            companies=["Lucid Motors"], fetcher=lambda spec: [{"title": ""}], root=None
        )
        self.assertEqual(malformed["status"], "error")
        self.assertTrue(malformed["outcome"]["failed"])
        self.assertEqual(malformed["outcomes"]["malformed"], 1)
        self.assertEqual(malformed["outcomes"]["failed"], 0)

        unsupported = scanning_service.scan_approved_companies(
            companies=["Honda"], fetcher=lambda spec: [], root=None
        )
        self.assertEqual(unsupported["status"], "unsupported")
        self.assertTrue(unsupported["outcome"]["unsupported_only"])
        self.assertFalse(unsupported["outcome"]["success"])


class M2ResumeRecoveryTests(unittest.TestCase):
    def test_failed_regeneration_restores_every_overwritten_copy_and_removes_strays(self):
        master_bytes = b"confirmed-master-resume-bytes-v1"
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir, master_bytes=master_bytes)
            master = profile_paths.resume_dir(root) / "master_resume.docx"
            master_sha = hashlib.sha256(master.read_bytes()).hexdigest()
            discovered = wf.discover_jobs(root, [posting()], today=TODAY)
            key = discovered["opportunities"][0]["workflow_key"]
            folder = write_tailoring_config(root, key)
            first = wf.prepare_resume(
                root, key, builder=lambda f, r: fake_builder(f, r, payload=b"%PDF-v1")
            )
            self.assertTrue(first["ok"], first)
            self.assertTrue(wf.approve_resume(root, key, approve=True)["ok"])
            second = wf.prepare_resume(
                root, key, builder=lambda f, r: fake_builder(f, r, payload=b"%PDF-v2")
            )
            self.assertTrue(second["ok"], second)
            info = wf.inspect_opportunity(root, key)
            versions = info["resume"]["previous_versions"]
            self.assertTrue(versions)
            archive = folder / "versions" / versions[-1]["version"]
            self.assertIn("Fixture_User_Resume.pdf", versions[-1]["files"])
            self.assertTrue(any(entry.startswith("resumes/")
                                for entry in versions[-1]["files"]))
            self.assertEqual(
                (archive / "Fixture_User_Resume.pdf").read_bytes(), b"%PDF-v1"
            )
            generated_archive = next(
                path for path in archive.rglob("Fixture_User_Resume.pdf")
                if path.parent != archive
            )
            self.assertEqual(generated_archive.read_bytes(), b"%PDF-v1")
            self.assertTrue(wf.approve_resume(root, key, approve=True)["ok"])

            copies = [
                folder / "Fixture_User_Resume.pdf",
                folder / "Fixture_User_CoverLetter.pdf",
                profile_paths.generated_resumes(root) / folder.name / "Fixture_User_Resume.pdf",
                profile_paths.generated_cover_letters(root) / folder.name
                / "Fixture_User_CoverLetter.pdf",
            ]
            before_bytes = {path: path.read_bytes() for path in copies}
            stray_paths = [
                folder / "Stray_New.pdf",
                profile_paths.generated_resumes(root) / folder.name / "Stray_New.pdf",
            ]

            def damaging_builder(folder_arg, root_arg):
                folder_arg = Path(folder_arg)
                for name in ("Fixture_User_Resume.pdf", "Fixture_User_CoverLetter.pdf"):
                    (folder_arg / name).write_bytes(b"%PDF-CORRUPTED")
                gen_resume = (profile_paths.generated_resumes(root_arg) / folder_arg.name
                              / "Fixture_User_Resume.pdf")
                gen_cover = (profile_paths.generated_cover_letters(root_arg) / folder_arg.name
                             / "Fixture_User_CoverLetter.pdf")
                gen_resume.parent.mkdir(parents=True, exist_ok=True)
                gen_cover.parent.mkdir(parents=True, exist_ok=True)
                gen_resume.write_bytes(b"%PDF-CORRUPTED")
                gen_cover.write_bytes(b"%PDF-CORRUPTED")
                stray_paths[0].write_bytes(b"%PDF-STRAY")
                stray_paths[1].parent.mkdir(parents=True, exist_ok=True)
                stray_paths[1].write_bytes(b"%PDF-STRAY")
                return {"ok": False, "error": "simulated partial failure"}

            failed = wf.prepare_resume(root, key, builder=damaging_builder)
            self.assertFalse(failed["ok"])
            for path, expected in before_bytes.items():
                self.assertEqual(path.read_bytes(), expected, str(path))
            for path in stray_paths:
                self.assertFalse(path.exists(), str(path))
            after = wf.inspect_opportunity(root, key)
            self.assertTrue(after["resume"]["reviewed"])
            self.assertTrue(after["resume"]["prepared"])
            self.assertEqual(hashlib.sha256(master.read_bytes()).hexdigest(), master_sha)

    def test_concurrent_snapshot_archives_get_unique_names(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            discovered = wf.discover_jobs(root, [posting()], today=TODAY)
            key = discovered["opportunities"][0]["workflow_key"]
            folder = write_tailoring_config(root, key)
            assert wf.prepare_resume(
                root, key, builder=lambda f, r: fake_builder(f, r, payload=b"%PDF-v1")
            )["ok"]
            state = wf.load_workflow_state(root)
            entry = state["opportunities"][key]
            barrier = threading.Barrier(2)
            results = []
            errors = []

            def worker():
                try:
                    barrier.wait(timeout=5)
                    results.append(wf._snapshot_generated_documents(entry, folder, root))
                except Exception as error:  # pragma: no cover
                    errors.append(error)

            threads = [threading.Thread(target=worker) for _ in range(2)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=10)
            self.assertFalse(errors)
            self.assertEqual(len(results), 2)
            versions = [result[0]["version"] for result in results if result[0]]
            self.assertEqual(len(versions), 2)
            self.assertEqual(len(set(versions)), 2)
            for version in versions:
                self.assertTrue((folder / "versions" / version).is_dir())


class M3RedactionTests(unittest.TestCase):
    def test_api_and_persisted_scan_diagnostics_redact_paths_and_secrets(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir, companies=COMPANIES_LUCID, tracker=False)
            secret = "supersecret123"
            fake_path = _fake_windows_path("Users", "alice", "secret", "board.txt")

            def failing_fetcher(spec, diagnostics=None):
                raise RuntimeError(f"board failed at {fake_path} token={secret}")

            response = assert_ok(call(
                root, "POST", "/api/discovery/run", {}, scan_fetcher=failing_fetcher
            ))
            serialized = json.dumps(response)
            self.assertEqual(response["status"], "error")
            self.assertNotIn("alice", serialized)
            self.assertNotIn(fake_path.replace("\\", "\\\\"), serialized)
            self.assertNotIn(secret, serialized)
            stored = profile_paths.runtime_dir(root) / "scan_status.json"
            stored_text = stored.read_text(encoding="utf-8")
            self.assertNotIn("alice", stored_text)
            self.assertNotIn(secret, stored_text)
            config = assert_ok(call(root, "GET", "/api/discovery"))
            config_text = json.dumps(config)
            self.assertNotIn("alice", config_text)
            self.assertNotIn(secret, config_text)
            listing = assert_ok(call(root, "GET", "/api/opportunities"))
            listing_text = json.dumps(listing)
            self.assertNotIn("alice", listing_text)
            self.assertNotIn(secret, listing_text)

            def warning_fetcher(spec, diagnostics=None):
                diagnostics["warnings"] = [
                    f"layout warning at {fake_path} token={secret}"
                ]
                return []

            warning_result = assert_ok(call(
                root, "POST", "/api/discovery/run", {}, scan_fetcher=warning_fetcher
            ))
            warning_text = json.dumps(warning_result)
            self.assertEqual(warning_result["status"], "empty")
            self.assertNotIn("alice", warning_text)
            self.assertNotIn(secret, warning_text)
            stored_text = stored.read_text(encoding="utf-8")
            self.assertNotIn("alice", stored_text)
            self.assertNotIn(secret, stored_text)

    def test_jd_error_strings_are_redacted_before_persistence_and_api(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir, tracker=False)
            secret = "jdsecret999"
            fake_path = _fake_windows_path("Users", "bob", "private", "jd.txt")

            def failing_jd_fetcher(job):
                raise RuntimeError(f"JD portal failed at {fake_path} token={secret}")

            result = wf.discover_jobs(
                root, [posting(jd_text="")], today=TODAY, jd_fetcher=failing_jd_fetcher
            )
            self.assertTrue(result["ok"])
            combined = json.dumps(result)
            self.assertNotIn("bob", combined)
            self.assertNotIn(secret, combined)
            state_text = profile_paths.workflow_path(root).read_text(encoding="utf-8")
            self.assertNotIn("bob", state_text)
            self.assertNotIn(secret, state_text)
            key = result["opportunities"][0]["workflow_key"]
            with mock.patch.object(
                wf.matching_service, "evaluate_job",
                side_effect=RuntimeError(f"failed at {fake_path} token={secret}"),
            ):
                attached = wf.attach_job_description(root, key, jd_text=STRONG_JD)
            self.assertFalse(attached["ok"])
            self.assertNotIn("bob", json.dumps(attached))
            self.assertNotIn(secret, json.dumps(attached))


class M4ScanStatusTests(unittest.TestCase):
    def test_concurrent_scans_do_not_lose_company_history(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir, companies=None, tracker=False)
            barrier = threading.Barrier(2)
            results = []
            errors = []

            def run_scan(company, target_token):
                def fetcher(spec):
                    barrier.wait(timeout=5)
                    if spec.get("token") == target_token:
                        return [posting(company=company,
                                        url=f"https://example.com/{target_token}",
                                        job_id=target_token.upper(), jd_text="")]
                    return None

                return scanning_service.scan_approved_companies(
                    root, companies=[company], fetcher=fetcher
                )

            def worker(company, token):
                try:
                    results.append(run_scan(company, token))
                except Exception as error:  # pragma: no cover
                    errors.append(error)

            threads = [
                threading.Thread(target=worker, args=("Lucid Motors", "lucid")),
                threading.Thread(target=worker, args=("Motional", "motional")),
            ]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=15)
            self.assertFalse(errors)
            persisted = scanning_service.load_scan_status(root)
            self.assertIn("lucid", persisted["companies"])
            self.assertIn("motional", persisted["companies"])
            self.assertEqual(persisted["companies"]["lucid"]["last_success_state"], "success")
            self.assertEqual(persisted["companies"]["motional"]["last_success_state"],
                             "success")

    def test_corrupt_scan_status_is_preserved_then_replaced(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir, companies=None, tracker=False)
            status_path = profile_paths.runtime_dir(root) / "scan_status.json"
            status_path.parent.mkdir(parents=True, exist_ok=True)
            corrupt = b"{not valid json"
            status_path.write_bytes(corrupt)
            loaded = scanning_service.load_scan_status(root)
            self.assertEqual(loaded["companies"], {})
            backups = list(status_path.parent.glob("scan_status.corrupt-*.json"))
            self.assertEqual(len(backups), 1)
            self.assertEqual(backups[0].read_bytes(), corrupt)

            result = scanning_service.scan_approved_companies(
                root, companies=["Lucid Motors"],
                fetcher=lambda spec: [posting(company="Lucid Motors",
                                              url="https://example.com/l",
                                              job_id="L1", jd_text="")],
            )
            self.assertEqual(result["status"], "success")
            self.assertEqual(backups[0].read_bytes(), corrupt)
            reloaded = scanning_service.load_scan_status(root)
            self.assertEqual(reloaded["companies"]["lucid"]["last_success_state"], "success")

    def test_partial_scan_does_not_overwrite_last_full_success_timestamp(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir, companies=None, tracker=False)
            times = iter([
                "2026-01-01T00:00:01+00:00",
                "2026-01-01T00:00:02+00:00",
                "2026-01-01T00:00:03+00:00",
            ])
            healthy = lambda spec: [posting(
                company="Lucid Motors", url="https://example.com/l", job_id="L1",
                jd_text="",
            )]
            with mock.patch.object(scanning_service, "_now", side_effect=lambda: next(times)):
                first = scanning_service.scan_approved_companies(
                    root, companies=["Lucid Motors"], fetcher=healthy
                )
            lucid = first["companies"][0]
            self.assertEqual(lucid["last_success_at"], "2026-01-01T00:00:01+00:00")

            def partial_fetcher(spec, diagnostics=None):
                diagnostics["partial"] = True
                diagnostics["warnings"] = ["partial page failure"]
                return healthy(spec)

            with mock.patch.object(scanning_service, "_now", side_effect=lambda: next(times)):
                second = scanning_service.scan_approved_companies(
                    root, companies=["Lucid Motors"], fetcher=partial_fetcher
                )
            lucid = second["companies"][0]
            self.assertEqual(second["status"], "partial")
            self.assertEqual(lucid["last_success_at"], "2026-01-01T00:00:01+00:00")
            self.assertEqual(lucid["last_partial_at"], "2026-01-01T00:00:02+00:00")
            persisted = scanning_service.load_scan_status(root)["companies"]["lucid"]
            self.assertEqual(persisted["last_success_at"], "2026-01-01T00:00:01+00:00")
            self.assertEqual(persisted["last_partial_at"], "2026-01-01T00:00:02+00:00")
            source = persisted["sources"]["greenhouse:lucid"]
            self.assertEqual(source["last_success_at"], "2026-01-01T00:00:01+00:00")
            self.assertEqual(source["last_partial_at"], "2026-01-01T00:00:02+00:00")

            with mock.patch.object(scanning_service, "_now", side_effect=lambda: next(times)):
                third = scanning_service.scan_approved_companies(
                    root, companies=["Lucid Motors"],
                    fetcher=lambda spec: None,
                )
            failed = third["companies"][0]
            self.assertEqual(failed["last_success_at"], "2026-01-01T00:00:01+00:00")
            self.assertEqual(failed["last_partial_at"], "2026-01-01T00:00:02+00:00")


class M5WorkflowStateValidationTests(unittest.TestCase):
    def test_malformed_workflow_structures_preserved_and_readers_safe(self):
        cases = [
            b'{"opportunities": {}, "order": null}',
            b'{"opportunities": {}, "order": 5}',
            b'{"opportunities": {}, "order": "abc"}',
            b'{"opportunities": {}, "order": ["a", 3]}',
            b'{"opportunities": {"bad": "not-a-dict"}, "order": ["bad"]}',
            b'{"opportunities": {"bad": {"job": "not-a-dict"}}, "order": ["bad"]}',
            b'{"opportunities": {"bad": {"questions": {}}}, "order": ["bad"]}',
            b'{"opportunities": {"bad": {"history": "oops"}}, "order": ["bad"]}',
            b'{"opportunities": {}, "filtered": "not-a-list"}',
        ]
        for index, payload in enumerate(cases):
            with self.subTest(index=index):
                with tempfile.TemporaryDirectory() as temp_dir:
                    root = make_root(temp_dir, tracker=False)
                    path = profile_paths.workflow_path(root)
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(payload)
                    loaded = wf.load_workflow_state(root)
                    self.assertEqual(loaded["opportunities"], {})
                    backups = list(path.parent.glob("workflow.corrupt-*.json"))
                    self.assertEqual(len(backups), 1)
                    self.assertEqual(backups[0].read_bytes(), payload)
                    status, listing = call(root, "GET", "/api/opportunities")
                    self.assertEqual(status, 200)
                    self.assertTrue(listing["ok"])
                    status, dashboard = call(root, "GET", "/api/dashboard")
                    self.assertEqual(status, 200)
                    self.assertTrue(dashboard["ok"])

    def test_concurrent_corrupt_workflow_preservation_has_no_collision(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir, tracker=False)
            path = profile_paths.workflow_path(root)
            path.parent.mkdir(parents=True, exist_ok=True)
            corrupt = b"{broken workflow"
            path.write_bytes(corrupt)
            barrier = threading.Barrier(2)
            results = []
            errors = []

            def worker():
                try:
                    barrier.wait(timeout=5)
                    results.append(wf.load_workflow_state(root))
                except Exception as error:  # pragma: no cover
                    errors.append(error)

            threads = [threading.Thread(target=worker) for _ in range(2)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=10)
            self.assertFalse(errors)
            self.assertEqual(len(results), 2)
            self.assertTrue(all(item["opportunities"] == {} for item in results))
            backups = list(path.parent.glob("workflow.corrupt-*.json"))
            self.assertEqual(len(backups), 1)
            self.assertEqual(backups[0].read_bytes(), corrupt)
            self.assertEqual(list(path.parent.glob("*.corrupt.tmp")), [])


class LowFindingsTests(unittest.TestCase):
    def test_workday_fallback_clears_stale_final_error_diagnostics(self):
        workday_spec = {
            "type": "workday", "host": "example.wd5.myworkdayjobs.com",
            "tenant": "example", "site": "External",
        }
        responses = [
            urllib.error.HTTPError("https://example.test", 400, "limit too large", {}, None),
            FakeResponse(b'{"jobPostings": []}'),
        ]
        diag = {}
        with mock.patch.object(fresh_scan.urllib.request, "urlopen",
                               side_effect=responses):
            jobs = fresh_scan.fetch_board(workday_spec, diagnostics=diag,
                                          timeout=1, retries=0)
        self.assertEqual(jobs, [])
        self.assertIsNone(diag["last_error"])
        self.assertEqual(diag["request_count"], 2)
        self.assertTrue(any(issue.get("error_type") == "http_400"
                            for issue in diag["issues"]))

        responses = [
            urllib.error.HTTPError("https://example.test", 400, "limit too large", {}, None),
            FakeResponse(b'{"jobPostings": []}'),
        ]
        scanner = SimpleNamespace(
            BOARDS={"lucid": [workday_spec]}, BOARD_FIXES={},
            fetch_board=fresh_scan.fetch_board,
        )
        with mock.patch.object(fresh_scan.urllib.request, "urlopen",
                               side_effect=responses):
            result = scanning_service.scan_approved_companies(
                companies=["Lucid Motors"], scanner=scanner,
            )
        attempt = result["companies"][0]["attempts"][0]
        self.assertIn(attempt["status"], ("success", "empty"))
        self.assertEqual(attempt["error_type"], "")
        self.assertEqual(attempt["error"], "")

    def test_multi_request_adapter_clears_final_error_while_preserving_partial_warning(self):
        def card(job_id, title):
            return (
                '<div class="card card-job"><a class="stretched-link" '
                f'href="/en/jobs/{job_id}/role">{title}</a>'
                '<svg><use xlink:href="sprite.svg#map-marker"></use></svg>Detroit</div>'
            )
        listing = card("jr-1", "ADAS Validation Engineer") + card("jr-2", "ADAS Test Engineer")
        detail_ok = '{"datePosted": "2026-12-15"}'
        diag = {}
        with mock.patch.object(
            fresh_scan, "http_text",
            side_effect=[listing, "", None, detail_ok],
        ):
            jobs = fresh_scan.fetch_board({
                "type": "gm_html", "base": "https://search-careers.gm.test",
            }, diagnostics=diag)
        self.assertEqual(len(jobs), 2)
        self.assertTrue(diag["partial"])
        self.assertIsNone(diag["last_error"])
        self.assertTrue(any("detail page" in warning for warning in diag["warnings"]))
        self.assertEqual({job["posted"] for job in jobs}, {"", "2026-12-15"})

    def test_retries_budget_response_size_and_overall_scan_budget(self):
        sleeps = []
        with mock.patch.object(fresh_scan.time, "sleep", side_effect=sleeps.append), \
                mock.patch.object(fresh_scan.urllib.request, "urlopen",
                                  side_effect=TimeoutError("slow")):
            diag = {}
            self.assertIsNone(fresh_scan.http_text(
                "https://example.test", diagnostics=diag, timeout=1, retries=100
            ))
            self.assertEqual(diag["request_count"], fresh_scan.HTTP_MAX_RETRIES + 1)
            self.assertEqual(diag["retry_count"], fresh_scan.HTTP_MAX_RETRIES)
            self.assertEqual(diag["last_error"]["attempts"],
                             fresh_scan.HTTP_MAX_RETRIES + 1)

        with mock.patch.object(fresh_scan.urllib.request, "urlopen") as urlopen:
            diag = {"request_budget": 0}
            self.assertIsNone(fresh_scan.http_json(
                "https://example.test", diagnostics=diag, timeout=1, retries=0
            ))
            urlopen.assert_not_called()
            self.assertEqual(diag["last_error"]["error_type"], "budget_exceeded")

        with mock.patch.object(fresh_scan.urllib.request, "urlopen") as urlopen:
            diag = {"deadline": time.monotonic() - 1}
            self.assertIsNone(fresh_scan.http_text(
                "https://example.test", diagnostics=diag, timeout=1, retries=0
            ))
            urlopen.assert_not_called()
            self.assertIn("time budget", diag["last_error"]["message"])

        with mock.patch.object(fresh_scan, "HTTP_MAX_RESPONSE_BYTES", 10), \
                mock.patch.object(fresh_scan.urllib.request, "urlopen",
                                  return_value=FakeResponse(b"x" * 11)):
            diag = {}
            self.assertIsNone(fresh_scan.http_text(
                "https://example.test", diagnostics=diag, timeout=1, retries=2
            ))
            self.assertEqual(diag["last_error"]["error_type"], "response_too_large")
            self.assertEqual(diag["request_count"], 1)

        called = []
        with mock.patch.object(scanning_service, "SCAN_TIME_BUDGET_SECONDS", -1):
            result = scanning_service.scan_approved_companies(
                companies=["Lucid Motors"],
                fetcher=lambda spec: called.append(spec),
            )
        self.assertEqual(called, [])
        self.assertEqual(result["status"], "error")
        self.assertIn("time budget", result["companies"][0]["last_error"])

    def test_freshness_edge_cases_and_ambiguous_dates(self):
        tomorrow = TODAY + timedelta(days=1)
        future = job_normalization.freshness(
            {"posted": tomorrow.isoformat()}, today=TODAY
        )
        self.assertEqual(future["status"], "unknown")
        self.assertEqual(future["age_days"], -1)
        self.assertIn("future", future["message"])
        self.assertEqual(job_normalization.normalize_date("03/04/2026"), "")
        self.assertEqual(job_normalization.normalize_date("12/14/2026"), "2026-12-14")
        self.assertEqual(job_normalization.normalize_date("14/12/2026"), "2026-12-14")
        self.assertEqual(job_normalization.normalize_date("2026/12/14"), "2026-12-14")
        self.assertEqual(job_normalization.normalize_date("13/40/2026"), "")
        ambiguous = job_normalization.freshness(
            {"posted": "03/04/2026"}, today=date(2026, 3, 10)
        )
        self.assertEqual(ambiguous["status"], "unknown")

    def test_service_level_filename_and_snapshot_path_validation(self):
        master_bytes = b"unique-master-resume-bytes-never-copy"
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir, master_bytes=master_bytes)
            discovered = wf.discover_jobs(root, [posting(jd_text="")], today=TODAY)
            key = discovered["opportunities"][0]["workflow_key"]
            bad_win_name = _fake_windows_path("Users", "alice", "evil.md")
            for bad_name in ("../evil.md", bad_win_name, "bad.exe"):
                result = wf.attach_job_description(
                    root, key, jd_text=STRONG_JD, filename=bad_name
                )
                self.assertFalse(result["ok"], bad_name)
                self.assertEqual(wf.inspect_opportunity(root, key)["jd_text"], "")
            good = wf.attach_job_description(
                root, key, jd_text=STRONG_JD, filename="role.md"
            )
            self.assertTrue(good["ok"])
            self.assertEqual(good["jd_meta"]["filename"], "role.md")

            folder = write_tailoring_config(root, key)
            allowed = folder / "Fixture_User_Resume.pdf"
            allowed.write_bytes(b"%PDF-allowed")
            outside = Path(temp_dir) / "outside_secret.pdf"
            outside.write_bytes(b"%PDF-outside-secret")
            master = profile_paths.resume_dir(root) / "master_resume.docx"
            state = wf.load_workflow_state(root)
            entry = state["opportunities"][key]
            entry["resume"]["generated_files"] = [str(outside), str(master)]
            wf.save_workflow_state(state, root)
            meta, pairs, existing = wf._snapshot_generated_documents(entry, folder, root)
            self.assertTrue(meta)
            archived_bytes = [
                backup.read_bytes() for _original, backup in pairs
            ]
            self.assertIn(b"%PDF-allowed", archived_bytes)
            self.assertNotIn(b"%PDF-outside-secret", archived_bytes)
            self.assertNotIn(master_bytes, archived_bytes)
            originals = {str(original.resolve()) for original, _backup in pairs}
            self.assertIn(str(allowed.resolve()), originals)
            self.assertNotIn(str(outside.resolve()), originals)
            self.assertNotIn(str(master.resolve()), originals)


if __name__ == "__main__":
    unittest.main()
