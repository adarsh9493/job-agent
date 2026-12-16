"""Phase 9.2 audit-remediation regression tests.

All tests use temporary profile roots, injected fetchers/builders, and mocked network responses.
No real profile, legacy `data/`, or external network is used.
"""
from __future__ import annotations

import copy
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import date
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
    privacy,
    profile_service,
    scanning_service,
    storage,
    tracker_service,
    ui_api_service as ui,
    workflow_service as wf,
)

TODAY = date.today()


def run_cli(script: str, *args: str, env: dict):
    return subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "runtime" / script), *args],
        cwd=ROOT, env=env, capture_output=True, text=True, check=False,
    )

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
              tracker: bool = True, profile: dict | None = None) -> Path:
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
    return {"ok": True, "generated_files": [
        str(resume), str(cover), str(generated_resume), str(generated_cover),
    ]}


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


def ready_submitted(temp_dir: str, *, tracker: bool = True):
    root = make_root(temp_dir, tracker=tracker)
    discovered = wf.discover_jobs(root, [posting()], today=TODAY)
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


def protected_pdf_bytes(root: Path, folder: Path) -> dict[str, bytes]:
    candidates = [
        folder / "Fixture_User_Resume.pdf",
        folder / "Fixture_User_CoverLetter.pdf",
        profile_paths.generated_resumes(root) / folder.name / "Fixture_User_Resume.pdf",
        profile_paths.generated_cover_letters(root) / folder.name
        / "Fixture_User_CoverLetter.pdf",
    ]
    return {str(path): path.read_bytes() for path in candidates if path.is_file()}


def _fake_windows_path(*parts: str) -> str:
    return "C:" + chr(92) + chr(92).join(parts)


def _fake_posix_user_path(*parts: str) -> str:
    return "/" + "Users" + "/" + "/".join(parts)


def _fake_posix_path(root: str, *parts: str) -> str:
    return "/" + root + "/" + "/".join(parts)


class H2LockedRecordTests(unittest.TestCase):
    def _make_record(self, temp_dir: str, state: str):
        root, key, folder = ready_submitted(temp_dir, tracker=False)
        if state == "followup":
            result = wf.follow_up(root, key, note="Recruiter screen booked")
            self.assertTrue(result["ok"], result)
        return root, key, folder

    def test_service_mutations_are_locked_and_preserve_state_and_pdfs(self):
        for state in ("submitted", "followup"):
            with self.subTest(state=state), tempfile.TemporaryDirectory() as temp_dir:
                root, key, folder = self._make_record(temp_dir, state)
                state_path = profile_paths.workflow_path(root)
                before_raw = state_path.read_bytes()
                before_pdf = protected_pdf_bytes(root, folder)
                before_entry = copy.deepcopy(
                    wf.load_workflow_state(root)["opportunities"][key]
                )
                builder_calls = []

                def forbidden_builder(folder_arg, root_arg):
                    builder_calls.append(str(folder_arg))
                    raise AssertionError("builder must not run for locked record")

                mutations = [
                    ("select", lambda: wf.select_opportunity(root, key)),
                    ("prepare_resume", lambda: wf.prepare_resume(
                        root, key, builder=forbidden_builder
                    )),
                    ("approve_resume", lambda: wf.approve_resume(
                        root, key, approve=True
                    )),
                    ("reject_resume", lambda: wf.reject_resume(root, key, note="x")),
                    ("ensure_brief", lambda: wf.ensure_tailoring_brief(root, key)),
                    ("save_config", lambda: wf.save_tailoring_config(
                        root, key, TAILORING_CONFIG
                    )),
                    ("review_question", lambda: wf.review_question(
                        root, key, "Do you require visa sponsorship?"
                    )),
                    ("save_question", lambda: wf.save_question_answer(
                        root, key, "Do you require visa sponsorship?", "No"
                    )),
                    ("confirm_question", lambda: wf.confirm_question_for_job(
                        root, key, "Do you require visa sponsorship?", approve=True,
                        answer="No",
                    )),
                    ("approve_question", lambda: wf.approve_question_answer(
                        root, key, "Do you require visa sponsorship?", approve=True
                    )),
                    ("edit_question", lambda: wf.edit_question_answer(
                        root, key, "Do you require visa sponsorship?", "Yes"
                    )),
                    ("mark_questions", lambda: wf.mark_questions_reviewed(
                        root, key, confirm=True
                    )),
                    ("confirm_legal", lambda: wf.confirm_legal_constraint(
                        root, key, "work_authorization", approve=True
                    )),
                    ("approve_submission", lambda: wf.approve_submission(
                        root, key, approve=True
                    )),
                ]
                for name, action in mutations:
                    result = action()
                    self.assertFalse(result["ok"], name)
                    self.assertTrue(result.get("locked"), name)
                    self.assertEqual(result.get("code"), "submission_locked", name)
                    self.assertEqual(state_path.read_bytes(), before_raw, name)
                    self.assertEqual(protected_pdf_bytes(root, folder), before_pdf, name)
                    self.assertEqual(
                        wf.load_workflow_state(root)["opportunities"][key],
                        before_entry,
                        name,
                    )
                self.assertEqual(builder_calls, [])

    def test_api_mutations_return_409_and_preserve_state_and_pdfs(self):
        for state in ("submitted", "followup"):
            with self.subTest(state=state), tempfile.TemporaryDirectory() as temp_dir:
                root, key, folder = self._make_record(temp_dir, state)
                state_path = profile_paths.workflow_path(root)
                before_raw = state_path.read_bytes()
                before_pdf = protected_pdf_bytes(root, folder)
                builder_calls = []

                def forbidden_builder(folder_arg, root_arg):
                    builder_calls.append(str(folder_arg))
                    raise AssertionError("builder must not run for locked record")

                requests = [
                    ("POST", f"/api/opportunities/{key}/select", {}),
                    ("POST", f"/api/opportunities/{key}/jd",
                     {"jd_text": STRONG_JD}),
                    ("POST", f"/api/opportunities/{key}/tailoring/brief", {}),
                    ("POST", f"/api/opportunities/{key}/tailoring/config",
                     {"config": TAILORING_CONFIG}),
                    ("POST", f"/api/opportunities/{key}/tailoring/generate", {}),
                    ("POST", f"/api/opportunities/{key}/tailoring/approve",
                     {"approve": True}),
                    ("POST", f"/api/opportunities/{key}/tailoring/reject", {}),
                    ("POST", f"/api/opportunities/{key}/questions/review",
                     {"question": "Do you require visa sponsorship?"}),
                    ("POST", f"/api/opportunities/{key}/questions/answer",
                     {"question": "Do you require visa sponsorship?", "answer": "No"}),
                    ("POST", f"/api/opportunities/{key}/questions/edit",
                     {"question": "Do you require visa sponsorship?", "answer": "Yes"}),
                    ("POST", f"/api/opportunities/{key}/questions/approve",
                     {"question": "Do you require visa sponsorship?", "approve": True}),
                    ("POST", f"/api/opportunities/{key}/questions/confirm",
                     {"question": "Do you require visa sponsorship?", "approve": True}),
                    ("POST", f"/api/opportunities/{key}/questions/reviewed",
                     {"confirm": True}),
                    ("POST", f"/api/opportunities/{key}/legal/confirm",
                     {"category": "work_authorization", "approve": True}),
                    ("POST", f"/api/opportunities/{key}/submission/approve",
                     {"approve": True}),
                ]
                for method, path, payload in requests:
                    status, response = call(
                        root, method, path, payload, resume_builder=forbidden_builder
                    )
                    if path.endswith("/jd"):
                        # Post-submission JD attachment records an incoming change only; the
                        # submitted snapshot stays intact (covered by Phase 9.1 tests).
                        self.assertEqual(status, 200, path)
                        self.assertTrue(response.get("snapshot_preserved"), path)
                        self.assertFalse(response.get("jd_changed"), path)
                        self.assertEqual(protected_pdf_bytes(root, folder), before_pdf)
                        continue
                    self.assertEqual(status, 409, f"{path}: {response}")
                    self.assertFalse(response.get("ok"), path)
                    self.assertEqual(response.get("code"), "submission_locked", path)
                    self.assertEqual(state_path.read_bytes(), before_raw, path)
                    self.assertEqual(protected_pdf_bytes(root, folder), before_pdf, path)
                self.assertEqual(builder_calls, [])

    def test_followup_note_and_tracker_sync_remain_allowed(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root, key, folder = ready_submitted(temp_dir, tracker=False)
            before_pdf = protected_pdf_bytes(root, folder)
            followed = wf.follow_up(root, key, note="Phone screen scheduled")
            self.assertTrue(followed["ok"])
            self.assertEqual(followed["workflow_state"], "Follow-up / completed")
            tracker_service.initialize_tracker(root)
            synced = wf.record_submission(root, key, confirm=True)
            self.assertTrue(synced["ok"])
            self.assertTrue(synced.get("already_recorded"))
            self.assertTrue(synced.get("tracker_recorded"))
            after = wf.inspect_opportunity(root, key)
            self.assertEqual(after["workflow_state"], "Follow-up / completed")
            self.assertEqual(after["follow_up_note"], "Phone screen scheduled")
            self.assertEqual(tracker_service.summary(root)["total"], 1)
            self.assertEqual(protected_pdf_bytes(root, folder), before_pdf)

    def test_selecting_other_opportunity_does_not_touch_submitted_record(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            discovered = wf.discover_jobs(root, [
                posting(job_id="J1", url="https://example.com/job/1"),
                posting(job_id="J2", url="https://example.com/job/2",
                        location="Austin, TX"),
            ], today=TODAY)
            self.assertEqual(len(discovered["opportunities"]), 2)
            key1 = next(item["workflow_key"] for item in discovered["opportunities"]
                        if item["job"]["job_id"] == "J1")
            key2 = next(item["workflow_key"] for item in discovered["opportunities"]
                        if item["job"]["job_id"] == "J2")
            folder = write_tailoring_config(root, key1)
            self.assertTrue(wf.prepare_resume(root, key1, builder=fake_builder)["ok"])
            self.assertTrue(wf.approve_resume(root, key1, approve=True)["ok"])
            self.assertTrue(wf.mark_questions_reviewed(root, key1, confirm=True)["ok"])
            self.assertTrue(wf.approve_submission(root, key1, approve=True)["ok"])
            self.assertTrue(wf.record_submission(root, key1, confirm=True)["ok"])
            before = copy.deepcopy(
                wf.load_workflow_state(root)["opportunities"][key1]
            )
            before_pdf = protected_pdf_bytes(root, folder)
            selected = wf.select_opportunity(root, key2)
            self.assertTrue(selected["ok"], selected)
            after = wf.load_workflow_state(root)["opportunities"][key1]
            self.assertEqual(after, before)
            self.assertEqual(protected_pdf_bytes(root, folder), before_pdf)

    def test_submission_review_blocks_inconsistent_protected_record_transition(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root, key, folder = ready_submitted(temp_dir, tracker=False)
            state = wf.load_workflow_state(root)
            entry = state["opportunities"][key]
            entry["state"] = wf.STAGE_READY_REVIEW
            wf.save_workflow_state(state, root)
            path = profile_paths.workflow_path(root)
            before_raw = path.read_bytes()
            before_pdf = protected_pdf_bytes(root, folder)

            review = wf.submission_review(root, key)
            self.assertTrue(review["ok"], review)
            self.assertEqual(review["workflow_state"], wf.STAGE_READY_REVIEW)
            self.assertEqual(path.read_bytes(), before_raw)
            self.assertEqual(protected_pdf_bytes(root, folder), before_pdf)
            entry = wf.load_workflow_state(root)["opportunities"][key]
            self.assertTrue(wf.is_submission_protected(entry))
            self.assertNotEqual(entry["state"], wf.STAGE_READY_SUBMISSION)
            self.assertTrue(wf.approve_submission(root, key, approve=True)["locked"])

            status, detail = call(root, "GET", f"/api/opportunities/{key}/submission")
            self.assertEqual(status, 200, detail)
            self.assertEqual(detail["workflow_state"], wf.STAGE_READY_REVIEW)
            self.assertEqual(path.read_bytes(), before_raw)

            followed = wf.follow_up(root, key, note="Inconsistent state screen")
            self.assertTrue(followed["ok"], followed)
            self.assertEqual(followed["workflow_state"], wf.STAGE_FOLLOW_UP)
            tracker_service.initialize_tracker(root)
            synced = wf.record_submission(root, key, confirm=True)
            self.assertTrue(synced["ok"], synced)
            self.assertTrue(synced.get("already_recorded"))
            self.assertTrue(synced.get("tracker_recorded"))
            self.assertEqual(
                wf.inspect_opportunity(root, key)["workflow_state"], wf.STAGE_FOLLOW_UP
            )
            self.assertEqual(protected_pdf_bytes(root, folder), before_pdf)


class H3ConfirmationLifecycleTests(unittest.TestCase):
    def _seed_pre_jd_gates(self, root: Path, key: str) -> None:
        self.assertTrue(wf.confirm_legal_constraint(
            root, key, "work_authorization", approve=True, note="pre-jd"
        )["ok"])
        wf.review_question(root, key, "Do you require visa sponsorship?")
        self.assertTrue(wf.confirm_question_for_job(
            root, key, "Do you require visa sponsorship?", approve=True, answer="No"
        )["ok"])
        state = wf.load_workflow_state(root)
        entry = state["opportunities"][key]
        entry["resume"]["prepared"] = True
        entry["resume"]["reviewed"] = True
        entry["questions_reviewed"] = True
        entry["submission"]["approved"] = True
        entry["submission"]["approved_at"] = wf._now()
        wf.save_workflow_state(state, root)

    def _assert_gates_invalidated(self, info: dict):
        self.assertFalse(info["resume"]["prepared"])
        self.assertFalse(info["resume"]["reviewed"])
        self.assertTrue(info["resume"].get("invalidated_reason"))
        self.assertFalse(info["questions_reviewed"])
        self.assertEqual(info["legal_confirmations"], {})
        self.assertFalse(info["submission"]["approved"])
        record = next(record for record in info["questions"]
                      if record["question"] == "Do you require visa sponsorship?")
        self.assertFalse(record["confirmed_for_job"])
        self.assertTrue(record["requires_user_confirmation"])
        self.assertFalse(record["auto_reusable"])
        self.assertEqual(record["jd_fingerprint"], "")
        self.assertEqual(record["status"], "restricted")

    def test_first_jd_attachment_invalidates_pre_jd_gates(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir, tracker=False)
            discovered = wf.discover_jobs(
                root, [posting(jd_text="")], today=TODAY
            )
            key = discovered["opportunities"][0]["workflow_key"]
            self.assertEqual(wf.inspect_opportunity(root, key)["jd_text"], "")
            self._seed_pre_jd_gates(root, key)
            attached = wf.attach_job_description(root, key, jd_text=STRONG_JD)
            self.assertTrue(attached["ok"], attached)
            self.assertTrue(attached["jd_changed"])
            self.assertTrue(attached["approvals_invalidated"])
            info = wf.inspect_opportunity(root, key)
            self._assert_gates_invalidated(info)
            self.assertEqual(info["jd_text"], STRONG_JD)
            self.assertTrue(info["jd_meta"]["fingerprint"])
            self.assertEqual(info["workflow_state"], "Ready for review")
            self.assertFalse(wf.mark_questions_reviewed(root, key, confirm=True)["ok"])

    def test_first_jd_rescan_invalidates_pre_jd_gates(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir, tracker=False)
            discovered = wf.discover_jobs(
                root, [posting(jd_text="")], today=TODAY
            )
            key = discovered["opportunities"][0]["workflow_key"]
            self._seed_pre_jd_gates(root, key)
            rescanned = wf.discover_jobs(
                root, [posting(jd_text=STRONG_JD)], today=TODAY
            )
            self.assertTrue(rescanned["ok"])
            info = wf.inspect_opportunity(root, key)
            self._assert_gates_invalidated(info)
            self.assertEqual(info["jd_text"], STRONG_JD)
            self.assertTrue(info["jd_meta"]["fingerprint"])
            self.assertEqual(info["workflow_state"], "Ready for review")

    def test_stale_or_mutated_restricted_confirmation_is_rejected(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir, tracker=False)
            discovered = wf.discover_jobs(root, [posting()], today=TODAY)
            key = discovered["opportunities"][0]["workflow_key"]
            question = "Do you require visa sponsorship?"
            fp_current = wf.inspect_opportunity(root, key)["jd_meta"]["fingerprint"]
            wf.review_question(root, key, question)
            confirmed = wf.confirm_question_for_job(
                root, key, question, approve=True, answer="No"
            )
            self.assertTrue(confirmed["ok"])
            entry = wf.load_workflow_state(root)["opportunities"][key]
            record = next(item for item in entry["questions"]
                          if item["question"] == question)
            self.assertTrue(wf.question_confirmation_valid(entry, record))
            self.assertFalse(wf.question_record_unresolved(entry, record))

            # A restricted confirmation with auto-reuse or a missing per-use requirement is
            # never valid even when its fingerprint matches.
            mutated = copy.deepcopy(record)
            mutated["auto_reusable"] = True
            self.assertFalse(wf.question_confirmation_valid(entry, mutated))
            self.assertTrue(wf.question_record_unresolved(entry, mutated))
            mutated = copy.deepcopy(record)
            mutated["requires_user_confirmation"] = True
            self.assertFalse(wf.question_confirmation_valid(entry, mutated))
            self.assertTrue(wf.question_record_unresolved(entry, mutated))

            # Stale confirmed_for_job=True + requires_user_confirmation=False must still block
            # mark-reviewed and submission until fresh confirmation.
            state = wf.load_workflow_state(root)
            stale = next(item for item in state["opportunities"][key]["questions"]
                         if item["question"] == question)
            stale.update({
                "status": "confirmed_for_job",
                "confirmed_for_job": True,
                "requires_user_confirmation": False,
                "auto_reusable": False,
                "jd_fingerprint": "stale-fingerprint",
            })
            wf.save_workflow_state(state, root)
            entry = wf.load_workflow_state(root)["opportunities"][key]
            stale = next(item for item in entry["questions"]
                         if item["question"] == question)
            self.assertFalse(wf.question_confirmation_valid(entry, stale))
            self.assertTrue(wf.question_record_unresolved(entry, stale))
            blocked = wf.mark_questions_reviewed(root, key, confirm=True)
            self.assertFalse(blocked["ok"])
            self.assertIn(question, blocked.get("blockers", []))

            # Re-reviewing a sensitive question must clear the stale confirmation and must not
            # write the current fingerprint as if confirmation had been re-established.
            reviewed = wf.review_question(root, key, question)
            self.assertEqual(reviewed["status"], "restricted")
            self.assertTrue(reviewed["requires_user_confirmation"])
            self.assertFalse(reviewed["auto_reusable"])
            info = wf.inspect_opportunity(root, key)
            record = next(item for item in info["questions"]
                          if item["question"] == question)
            self.assertFalse(record["confirmed_for_job"])
            self.assertTrue(record["requires_user_confirmation"])
            self.assertEqual(record["jd_fingerprint"], "")
            self.assertNotEqual(record.get("jd_fingerprint"), fp_current)
            entry = wf.load_workflow_state(root)["opportunities"][key]
            self.assertTrue(wf.question_record_unresolved(entry, record))
            self.assertFalse(wf.mark_questions_reviewed(root, key, confirm=True)["ok"])
            blockers = wf.submission_review(root, key)["blockers"]
            self.assertTrue(any(
                "question requires explicit confirmation" in blocker
                for blocker in blockers
            ))

    def test_approved_reuse_and_legal_confirmations_require_current_fingerprint(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir, tracker=False)
            discovered = wf.discover_jobs(root, [posting()], today=TODAY)
            key = discovered["opportunities"][0]["workflow_key"]
            banks.add_question("Willing to relocate?", "Yes", root=root)
            banks.approve_answer("Willing to relocate?", root=root)
            reviewed = wf.review_question(root, key, "Are you willing to relocate?")
            self.assertEqual(reviewed["status"], "approved")
            entry = wf.load_workflow_state(root)["opportunities"][key]
            record = next(item for item in entry["questions"]
                          if item["question"] == "Are you willing to relocate?")
            self.assertFalse(wf.question_record_unresolved(entry, record))
            stale = copy.deepcopy(record)
            stale["jd_fingerprint"] = "old-fingerprint"
            self.assertTrue(wf.question_record_unresolved(entry, stale))

            self.assertTrue(wf.confirm_legal_constraint(
                root, key, "work_authorization", approve=True
            )["ok"])
            entry = wf.load_workflow_state(root)["opportunities"][key]
            legal = entry["legal_confirmations"]["work_authorization"]
            self.assertTrue(wf._legal_confirmation_valid(entry, legal))
            stale_legal = copy.deepcopy(legal)
            stale_legal["jd_fingerprint"] = "old-fingerprint"
            self.assertFalse(wf._legal_confirmation_valid(entry, stale_legal))


class M5StrictWorkflowValidationTests(unittest.TestCase):
    def _base_state(self, root: Path) -> tuple[dict, str]:
        discovered = wf.discover_jobs(root, [
            posting(job_id="J1", url="https://example.com/job/1"),
            posting(job_id="J2", url="https://example.com/job/2",
                    location="Austin, TX"),
        ], today=TODAY)
        key = discovered["opportunities"][0]["workflow_key"]
        state = wf.load_workflow_state(root)
        return state, key

    def test_malformed_nested_entry_is_salvaged_preserving_valid_sibling_history(self):
        mutations = [
            lambda entry: entry.__setitem__("resume", None),
            lambda entry: entry.__setitem__("questions", None),
            lambda entry: entry.__setitem__("history", None),
            lambda entry: entry.__setitem__("legal_confirmations", {"x": None}),
            lambda entry: entry["resume"].__setitem__("generated_files", "not-a-list"),
            lambda entry: entry["resume"].__setitem__("previous_versions", None),
            lambda entry: entry["submission"].__setitem__("approved", "yes"),
            lambda entry: entry.__setitem__("questions", [{"question": 123}]),
            lambda entry: entry.__setitem__("questions", [{
                "question": "Q", "confirmed_for_job": "yes", "status": "restricted",
            }]),
            lambda entry: entry.__setitem__("history", [{"stage": 5}]),
            lambda entry: entry.__setitem__("jd_meta", {"fingerprint": 123}),
            lambda entry: entry.__setitem__("match", {"constraint_evaluations": "bad"}),
            lambda entry: entry.__setitem__(
                "post_submission_changes", [{"changed_fields": "job_description"}]
            ),
            lambda entry: entry.__setitem__("post_submission_changes", {"a": 1}),
            lambda entry: entry.__setitem__("selected", "yes"),
            lambda entry: entry.__setitem__("jd_text", None),
        ]
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir, tracker=False)
            base_state, good_key = self._base_state(root)
            good_history = copy.deepcopy(
                base_state["opportunities"][good_key]["history"]
            )
            path = profile_paths.workflow_path(root)
            for index, mutate in enumerate(mutations):
                with self.subTest(index=index):
                    raw = copy.deepcopy(base_state)
                    bad_key = f"bad-{index}"
                    bad_entry = copy.deepcopy(base_state["opportunities"][good_key])
                    bad_entry["key"] = bad_key
                    mutate(bad_entry)
                    raw["opportunities"][bad_key] = bad_entry
                    raw["order"] = [good_key, bad_key]
                    tampered = json.dumps(raw).encode("utf-8")
                    path.write_bytes(tampered)

                    loaded = wf.load_workflow_state(root)
                    self.assertIn(good_key, loaded["opportunities"])
                    self.assertNotIn(bad_key, loaded["opportunities"])
                    self.assertIn(good_key, loaded["order"])
                    self.assertNotIn(bad_key, loaded["order"])
                    self.assertEqual(
                        set(loaded["opportunities"]),
                        set(base_state["opportunities"]),
                    )
                    self.assertEqual(
                        loaded["opportunities"][good_key]["history"], good_history
                    )
                    backups = list(path.parent.glob("workflow.corrupt-*.json"))
                    self.assertTrue(any(
                        backup.read_bytes() == tampered for backup in backups
                    ))
                    self.assertFalse(wf._valid_workflow_state(raw))

                    detail = assert_ok(call(root, "GET", f"/api/opportunities/{good_key}"))
                    self.assertEqual(detail["workflow_key"], good_key)
                    self.assertEqual(detail["history"], good_history)
                    status, bad_detail = call(
                        root, "GET", f"/api/opportunities/{bad_key}"
                    )
                    self.assertEqual(status, 404)
                    self.assertFalse(bad_detail.get("ok"))
                    self.assertEqual(bad_detail.get("code"), "not_found")
                    listing = assert_ok(call(root, "GET", "/api/opportunities"))
                    self.assertTrue(listing["ok"])
                    dashboard = assert_ok(call(root, "GET", "/api/dashboard"))
                    self.assertTrue(dashboard["ok"])
                    self.assertTrue(wf.workflow_status(root)["ok"])
                    unknown = wf.review_question(root, bad_key, "Any question?")
                    self.assertFalse(unknown["ok"])
                    self.assertIn("unknown opportunity", unknown["error"])


class H1IdentityMatchingTests(unittest.TestCase):
    def test_location_conflicts_and_one_sided_reliable_ids_do_not_merge(self):
        base = {
            "company": "Fixture Motors", "title": "ADAS Validation Engineer",
            "location": "Detroit, MI", "url": "https://example.com/job/1",
            "job_id": "",
        }
        other_location = dict(base, location="Austin, TX")
        self.assertEqual(job_normalization.identity_match_kind(base, other_location), "")
        self.assertEqual(job_normalization.identity_match_kind(
            base, dict(base, location="Detroit, MI")
        ), "url")

        id_record = {
            "company": "Fixture Motors", "title": "ADAS Validation Engineer",
            "location": "Detroit, MI", "url": "https://example.com/careers",
            "job_id": "REQ-1",
        }
        missing_record = {
            "company": "Fixture Motors", "title": "ADAS Validation Engineer",
            "location": "Detroit, MI", "url": "https://example.com/careers",
            "job_id": "",
        }
        self.assertEqual(
            job_normalization.identity_match_kind(id_record, missing_record), ""
        )
        self.assertEqual(
            job_normalization.identity_match_kind(missing_record, id_record), ""
        )
        no_url_missing = dict(missing_record, url="")
        self.assertEqual(
            job_normalization.identity_match_kind(id_record, no_url_missing), ""
        )
        same_specific_url = dict(
            id_record, url="https://example.com/job/specific"
        )
        missing_with_same_url = dict(
            missing_record, url="https://example.com/job/specific"
        )
        self.assertEqual(
            job_normalization.identity_match_kind(
                same_specific_url, missing_with_same_url
            ),
            "url",
        )
        self.assertEqual(
            job_normalization.identity_match_kind(
                missing_with_same_url, same_specific_url
            ),
            "url",
        )

    def test_discovery_respects_location_conflicts_and_one_sided_ids(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            url = "https://example.com/job/shared/1"
            result = wf.discover_jobs(root, [
                posting(job_id="", url=url, location="Detroit, MI", jd_text=""),
                posting(job_id="", url=url, location="Austin, TX", jd_text=""),
            ], today=TODAY)
            self.assertEqual(result["counts"]["reviewed"], 2)
            self.assertEqual(result["counts"]["filtered"], 0)
            state = wf.load_workflow_state(root)
            self.assertEqual(len(state["order"]), 2)

            rescanned = wf.discover_jobs(root, [
                posting(job_id="", url=url, location="Detroit, MI", jd_text=""),
            ], today=TODAY)
            self.assertEqual(rescanned["counts"]["reviewed"], 1)
            state = wf.load_workflow_state(root)
            self.assertEqual(len(state["order"]), 2)

        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            tracker_service.add_application(
                "Fixture Motors", "ADAS Validation Engineer", root=root,
                job_id="REQ-1", url="https://example.com/careers", status="Applied",
            )
            one_sided = wf.discover_jobs(root, [
                posting(job_id="", url="https://example.com/careers", jd_text=""),
            ], today=TODAY)
            self.assertEqual(one_sided["counts"]["reviewed"], 1)
            self.assertEqual(one_sided["counts"]["filtered"], 0)


class M1PaginationCapTests(unittest.TestCase):
    def test_pagination_caps_and_reduced_expected_pages_are_partial(self):
        rivian_pages = [
            {"jobs": [{"title": "T", "full_location": "US",
                       "posted_date": TODAY.isoformat(), "req_id": f"R{i}"}
                      for i in range(10)], "totalCount": 650}
            for _ in range(60)
        ]
        diag = {}
        with mock.patch.object(fresh_scan, "http_json",
                               side_effect=rivian_pages) as request:
            jobs = fresh_scan.fetch_board({"type": "rivian_api"}, diagnostics=diag)
        self.assertEqual(len(jobs), 600)
        self.assertEqual(request.call_count, 60)
        self.assertTrue(diag["partial"])
        self.assertTrue(any(
            "page cap" in warning and "650" in warning
            for warning in diag["warnings"]
        ))

        mcloud_pages = [
            {"searchResults": [{
                "job": {"title": "T", "id": f"M{page}-{i}",
                        "open_date": TODAY.isoformat(), "primary_city": "Detroit",
                        "primary_state": "MI"}
            } for i in range(100)], "totalHits": 1500}
            for page in range(10)
        ]
        diag = {}
        with mock.patch.object(fresh_scan, "http_json",
                               side_effect=mcloud_pages) as request:
            jobs = fresh_scan.fetch_board({
                "type": "mcloud", "host": "example.test", "org": "fixture",
                "base": "https://example.test",
            }, diagnostics=diag)
        self.assertEqual(len(jobs), 1000)
        self.assertEqual(request.call_count, 10)
        self.assertTrue(diag["partial"])
        self.assertTrue(any(
            "page cap" in warning and "1500" in warning
            for warning in diag["warnings"]
        ))

        hawk_pages = [
            {"Results": [{"Document": {
                "title": ["T"], "id": ["1"], "link": ["https://example.test/1"],
                "created_moment": [TODAY.isoformat()],
                "primarylocation": ["Detroit"],
            }}], "Pagination": {"NofPages": 3}},
            {"Results": [{"Document": {
                "title": ["T2"], "id": ["2"], "link": ["https://example.test/2"],
                "created_moment": [TODAY.isoformat()],
                "primarylocation": ["Detroit"],
            }}], "Pagination": {"NofPages": 1}},
            {"Results": [], "Pagination": {"NofPages": 1}},
        ]
        diag = {}
        with mock.patch.object(fresh_scan, "http_json",
                               side_effect=hawk_pages) as request:
            jobs = fresh_scan.fetch_board({
                "type": "hawksearch", "host": "example.test", "guid": "guide",
            }, diagnostics=diag)
        self.assertEqual(len(jobs), 2)
        self.assertEqual(request.call_count, 2)
        self.assertTrue(diag["partial"])
        self.assertTrue(any(
            "expected 3 page" in warning for warning in diag["warnings"]
        ))

    def test_pagination_cap_partial_propagates_to_scan_status(self):
        mcloud_pages = [
            {"searchResults": [{
                "job": {"title": "T", "id": f"M{page}-{i}",
                        "open_date": TODAY.isoformat(), "primary_city": "Detroit",
                        "primary_state": "MI"}
            } for i in range(100)], "totalHits": 1500}
            for page in range(10)
        ]
        scanner = SimpleNamespace(
            BOARDS={"lucid": [{
                "type": "mcloud", "host": "example.test", "org": "fixture",
                "base": "https://example.test",
            }]},
            BOARD_FIXES={},
            fetch_board=fresh_scan.fetch_board,
        )
        with mock.patch.object(fresh_scan, "http_json", side_effect=mcloud_pages):
            result = scanning_service.scan_approved_companies(
                companies=["Lucid Motors"], scanner=scanner,
            )
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["companies"][0]["scan_state"], "partial")
        self.assertTrue(any(
            "page cap" in warning for warning in result["warnings"]
        ))


class M3RedactionTests(unittest.TestCase):
    def test_redaction_covers_posix_windows_paths_queries_and_suffix_text(self):
        posix = privacy.redact_text("/var/tmp/secret/board.txt permission denied")
        self.assertIn("[local path]", posix)
        self.assertIn("permission denied", posix)
        self.assertNotIn("secret", posix)

        windows_path = _fake_windows_path("Users", "alice", "secret", "board.txt")
        windows = privacy.redact_text(f"failed at {windows_path} permission denied")
        self.assertIn("[local path]", windows)
        self.assertIn("permission denied", windows)
        self.assertNotIn("alice", windows)
        self.assertNotIn("secret", windows)

        spaced_path = _fake_windows_path("Program Files", "Fixture App", "board.txt")
        spaced = privacy.redact_text(f"failed at {spaced_path} permission denied")
        self.assertIn("permission denied", spaced)
        self.assertNotIn("Program Files", spaced)
        self.assertNotIn("Fixture App", spaced)

        query = privacy.redact_text(
            "https://example.com/api?key=hiddenvalue&job=42&api_key=zzz&token=abc"
        )
        self.assertIn("job=42", query)
        self.assertNotIn("hiddenvalue", query)
        self.assertNotIn("zzz", query)
        self.assertNotIn("abc", query)

        legal = {"work_authorization": {
            "confirmed": True, "at": "2026-01-01T00:00:00+00:00",
            "note": "fixture", "jd_fingerprint": "abc123",
        }}
        self.assertEqual(privacy.redact_secrets(legal), legal)
        self.assertEqual(privacy.redact_sensitive(legal), legal)
        self.assertEqual(privacy.redact_secrets({"password": "x"})["password"],
                         privacy.REDACTED)

    def test_caller_supplied_scan_warnings_are_redacted_before_persist_and_response(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir, tracker=False)
            secret = "callersecret777"
            posix_path = "/var/tmp/private/board.log"
            scan_report = {
                "status": "partial",
                "warnings": [
                    f"layout warning at {posix_path}?key={secret}",
                    f"board token={secret} at {posix_path} permission denied",
                ],
                "companies": [{"company": "Fixture Motors",
                               "warnings": [f"detail at {posix_path}?key={secret}"]}],
            }
            result = wf.discover_jobs(
                root, [posting(jd_text="")], today=TODAY, scan_report=scan_report
            )
            self.assertTrue(result["ok"], result)
            combined = json.dumps(result)
            self.assertNotIn(secret, combined)
            self.assertNotIn("private/board.log", combined)
            self.assertTrue(any("[local path]" in warning
                                for warning in result["warnings"]))
            persisted = profile_paths.workflow_path(root).read_text(encoding="utf-8")
            self.assertNotIn(secret, persisted)
            self.assertNotIn("private/board.log", persisted)


class M4CrossProcessLockTests(unittest.TestCase):
    def test_file_lock_serializes_across_processes(self):
        env = dict(os.environ)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        script = (
            "import sys, time\n"
            "from pathlib import Path\n"
            "sys.path[:0] = sys.argv[1:4]\n"
            "from services import storage\n"
            "target = Path(sys.argv[4])\n"
            "marker = Path(sys.argv[5])\n"
            "data = Path(sys.argv[6])\n"
            "with storage.file_lock(target):\n"
            "    marker.write_text('locked', encoding='utf-8')\n"
            "    time.sleep(0.8)\n"
            "    data.write_text('child-done', encoding='utf-8')\n"
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            temp = Path(temp_dir)
            target = temp / "runtime" / "scan_status.json"
            marker = temp / "locked.marker"
            data = temp / "data.txt"
            proc = subprocess.Popen(
                [
                    sys.executable, "-B", "-c", script,
                    str(ROOT / "scripts"), str(ROOT / "scripts" / "runtime"),
                    str(ROOT), str(target), str(marker), str(data),
                ],
                env=env,
            )
            try:
                deadline = time.monotonic() + 15
                while not marker.exists() and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertTrue(marker.exists(), "child process never acquired lock")
                started = time.monotonic()
                with storage.file_lock(target):
                    elapsed = time.monotonic() - started
                    content = data.read_text(encoding="utf-8")
                self.assertEqual(content, "child-done")
                self.assertGreaterEqual(elapsed, 0.35)
                self.assertEqual(proc.wait(timeout=15), 0)
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=10)

    def test_cross_process_scan_status_merge_keeps_both_companies(self):
        env = dict(os.environ)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        script = (
            "import sys, time\n"
            "from pathlib import Path\n"
            "sys.path[:0] = sys.argv[1:4]\n"
            "from datetime import date\n"
            "from services import scanning_service\n"
            "root = sys.argv[4]\n"
            "company = sys.argv[5]\n"
            "token = sys.argv[6]\n"
            "start = Path(sys.argv[7])\n"
            "def fetcher(spec, diagnostics=None):\n"
            "    while not start.exists():\n"
            "        time.sleep(0.01)\n"
            "    time.sleep(0.5)\n"
            "    return [{'title': 'ADAS Validation Engineer', 'company': company,\n"
            "             'location': 'Detroit, MI', 'posted': date.today().isoformat(),\n"
            "             'url': f'https://example.com/{token}', 'job_id': token.upper(),\n"
            "             'source': 'fixture'}]\n"
            "result = scanning_service.scan_approved_companies(\n"
            "    root, companies=[company], fetcher=fetcher\n"
            ")\n"
            "sys.exit(0 if result['status'] == 'success' else 1)\n"
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "profile"
            root.mkdir(parents=True, exist_ok=True)
            start = Path(temp_dir) / "start.signal"
            processes = []
            for company, token in (("Lucid Motors", "lucid"),
                                   ("Motional", "motional")):
                processes.append(subprocess.Popen(
                    [
                        sys.executable, "-B", "-c", script,
                        str(ROOT / "scripts"), str(ROOT / "scripts" / "runtime"),
                        str(ROOT / "scripts" / "scan"), str(root), company, token,
                        str(start),
                    ],
                    env=env,
                ))
            try:
                start.write_text("go", encoding="utf-8")
                for process in processes:
                    self.assertEqual(process.wait(timeout=30), 0)
            finally:
                for process in processes:
                    if process.poll() is None:
                        process.kill()
                        process.wait(timeout=10)
            persisted = scanning_service.load_scan_status(root)
            self.assertIn("lucid", persisted["companies"])
            self.assertIn("motional", persisted["companies"])
            self.assertEqual(
                persisted["companies"]["lucid"]["last_success_state"], "success"
            )
            self.assertEqual(
                persisted["companies"]["motional"]["last_success_state"], "success"
            )


class M5Phase93StrictNestedStateTests(unittest.TestCase):
    def _base_state(self, root):
        discovered = wf.discover_jobs(root, [
            posting(job_id="J1", url="https://example.com/job/1"),
            posting(job_id="J2", url="https://example.com/job/2",
                    location="Austin, TX"),
        ], today=TODAY)
        self.assertTrue(discovered["ok"], discovered)
        state = wf.load_workflow_state(root)
        self.assertEqual(len(state["order"]), 2)
        return state, state["order"][0], state["order"][1]

    def _assert_recovered_state(self, root, path, tampered, expected_order,
                                good_keys, histories, bad_key=None):
        path.write_bytes(tampered)
        loaded = wf.load_workflow_state(root)
        self.assertEqual(loaded["order"], list(expected_order))
        for key in good_keys:
            self.assertIn(key, loaded["opportunities"])
            self.assertEqual(loaded["opportunities"][key]["history"], histories[key])
        if bad_key:
            self.assertNotIn(bad_key, loaded["opportunities"])
            self.assertNotIn(bad_key, loaded["order"])

        backups = list(path.parent.glob("workflow.corrupt-*.json"))
        self.assertTrue(any(backup.read_bytes() == tampered for backup in backups))
        backup_count = len(backups)
        loaded_again = wf.load_workflow_state(root)
        self.assertEqual(loaded_again, loaded)
        self.assertEqual(
            len(list(path.parent.glob("workflow.corrupt-*.json"))), backup_count
        )
        self.assertEqual(path.read_bytes(), tampered)

        status, listing = call(root, "GET", "/api/opportunities")
        self.assertEqual(status, 200, listing)
        self.assertTrue(listing["ok"])
        ranked_keys = {item.get("workflow_key") for item in listing.get("ranked", [])}
        for key in good_keys:
            self.assertIn(key, ranked_keys)
        status, dashboard = call(root, "GET", "/api/dashboard")
        self.assertEqual(status, 200, dashboard)
        self.assertTrue(dashboard["ok"])
        for key in good_keys:
            status, detail = call(root, "GET", f"/api/opportunities/{key}")
            self.assertEqual(status, 200, detail)
            self.assertEqual(detail["workflow_key"], key)
            self.assertEqual(detail["history"], histories[key])
        if bad_key:
            status, detail = call(root, "GET", f"/api/opportunities/{bad_key}")
            self.assertEqual(status, 404, detail)
            self.assertEqual(detail.get("code"), "not_found")
            unknown = wf.review_question(root, bad_key, "Do you require visa sponsorship?")
            self.assertFalse(unknown["ok"])
            self.assertIn("unknown opportunity", unknown["error"])
            status, detail = call(
                root, "GET", f"/api/opportunities/{bad_key}/submission"
            )
            self.assertEqual(status, 404, detail)
            self.assertEqual(detail.get("code"), "not_found")
        self.assertTrue(wf.workflow_status(root)["ok"])
        review = wf.review_opportunities(root)
        self.assertTrue(review["ok"])
        self.assertTrue({item["workflow_key"] for item in review["ranked"]}
                        >= set(good_keys))

    def test_malformed_top_level_and_entry_structures_recover_safely(self):
        top_level_mutations = [
            ("filtered_string_item", lambda r: r.__setitem__("filtered", ["bad"])),
            ("filtered_int_item", lambda r: r.__setitem__("filtered", [1])),
            ("filtered_bad_job", lambda r: r.__setitem__(
                "filtered", [{"job": "not-a-dict", "reason": "bad"}]
            )),
            ("filtered_bad_reason", lambda r: r.__setitem__(
                "filtered", [{"job": {}, "reason": ["bad"]}]
            )),
            ("omitted_non_dict_item", lambda r: r.__setitem__("omitted", ["bad"])),
            ("omitted_bad_job", lambda r: r.__setitem__("omitted", [{"job": []}])),
            ("last_filters_str", lambda r: r["last_discovery"].__setitem__("filters", "bad")),
            ("last_filters_list", lambda r: r["last_discovery"].__setitem__("filters", [1])),
            ("last_filters_max_days_str", lambda r: r["last_discovery"].__setitem__(
                "filters", {"max_days": "seven"}
            )),
            ("last_warnings_str", lambda r: r["last_discovery"].__setitem__("warnings", "bad")),
            ("last_warnings_item_int", lambda r: r["last_discovery"].__setitem__(
                "warnings", [1]
            )),
            ("last_quality_str", lambda r: r["last_discovery"].__setitem__("quality", "bad")),
            ("last_quality_issues_item", lambda r: r["last_discovery"].__setitem__(
                "quality", {"issues": [1]}
            )),
            ("last_scan_report_list", lambda r: r["last_discovery"].__setitem__(
                "scan_report", []
            )),
            ("last_scan_report_warnings_str", lambda r: r["last_discovery"].__setitem__(
                "scan_report", {"warnings": "bad"}
            )),
            ("last_scan_report_companies_bad", lambda r: r["last_discovery"].__setitem__(
                "scan_report", {"companies": ["bad"]}
            )),
            ("last_scan_report_outcomes_bad", lambda r: r["last_discovery"].__setitem__(
                "scan_report", {"outcomes": {"success": "yes"}}
            )),
            ("last_reviewed_str", lambda r: r["last_discovery"].__setitem__(
                "reviewed", "bad"
            )),
            ("last_reviewed_bool", lambda r: r["last_discovery"].__setitem__(
                "reviewed", True
            )),
            ("order_null", lambda r: r.__setitem__("order", None)),
        ]
        match_mutations = [
            ("match_empty", lambda e: e.__setitem__("match", {})),
            ("missing_job", lambda e: e["match"].pop("job")),
            ("missing_tier", lambda e: e["match"].pop("tier")),
            ("missing_match_score", lambda e: e["match"].pop("match_score")),
            ("missing_preference_mismatches", lambda e: e["match"].pop(
                "preference_mismatches"
            )),
            ("job_company_list", lambda e: e["match"]["job"].__setitem__(
                "company", ["x"]
            )),
            ("job_title_int", lambda e: e["match"]["job"].__setitem__("title", 5)),
            ("job_url_dict", lambda e: e["match"]["job"].__setitem__(
                "url", {"x": 1}
            )),
            ("tier_list", lambda e: e["match"].__setitem__("tier", ["A"])),
            ("match_score_str", lambda e: e["match"].__setitem__("match_score", "90")),
            ("preference_mismatches_none", lambda e: e["match"].__setitem__(
                "preference_mismatches", None
            )),
            ("preference_mismatches_str", lambda e: e["match"].__setitem__(
                "preference_mismatches", "bad"
            )),
            ("constraint_eval_bad_inner", lambda e: e["match"].__setitem__(
                "constraint_evaluations", [{"status": ["bad"]}]
            )),
            ("ranking_bad_inner", lambda e: e["match"].__setitem__(
                "ranking", {"tier_rank": "1"}
            )),
            ("score_breakdown_list", lambda e: e["match"].__setitem__(
                "score_breakdown", []
            )),
            ("jd_analysis_str", lambda e: e["match"].__setitem__("jd_analysis", "bad")),
            ("candidate_warnings_str", lambda e: e["match"].__setitem__(
                "candidate_warnings", "bad"
            )),
        ]
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir, tracker=False)
            base_state, good_one, good_two = self._base_state(root)
            good_keys = [good_one, good_two]
            histories = {
                key: copy.deepcopy(base_state["opportunities"][key]["history"])
                for key in good_keys
            }
            path = profile_paths.workflow_path(root)
            for index, (name, mutate) in enumerate(top_level_mutations):
                with self.subTest(kind="top-level", name=name):
                    raw = copy.deepcopy(base_state)
                    raw["audit_case"] = f"top-{index}"
                    mutate(raw)
                    tampered = json.dumps(raw).encode("utf-8")
                    self.assertFalse(wf._valid_workflow_state(raw))
                    self._assert_recovered_state(
                        root, path, tampered, good_keys, good_keys, histories
                    )
            for index, (name, mutate) in enumerate(match_mutations):
                with self.subTest(kind="match", name=name):
                    raw = copy.deepcopy(base_state)
                    raw["audit_case"] = f"entry-{index}"
                    bad_key = f"bad-match-{index}"
                    bad_entry = copy.deepcopy(raw["opportunities"][good_one])
                    bad_entry["key"] = bad_key
                    mutate(bad_entry)
                    raw["opportunities"][bad_key] = bad_entry
                    raw["order"] = [good_one, bad_key, good_two]
                    tampered = json.dumps(raw).encode("utf-8")
                    self.assertFalse(wf._valid_workflow_state(raw))
                    self._assert_recovered_state(
                        root, path, tampered, good_keys, good_keys, histories,
                        bad_key=bad_key,
                    )


class M3Phase93RedactionTests(unittest.TestCase):
    def test_redaction_edges_for_paths_queries_and_credentials(self):
        posix_path = _fake_posix_user_path("alice", "My Documents", "board.txt")
        posix = privacy.redact_text(f"{posix_path} permission denied")
        self.assertIn("[local path]", posix)
        self.assertIn("permission denied", posix)
        self.assertNotIn("alice", posix)
        self.assertNotIn("My Documents", posix)
        self.assertNotIn("board.txt", posix)

        for param in ("token", "secret", "password", "api_key", "key"):
            with self.subTest(param=param):
                out = privacy.redact_text(
                    f"https://example.com/job?{param}=hiddenvalue&job=7"
                )
                self.assertIn(f"{param}=[REDACTED]", out)
                self.assertIn("&job=7", out)
                self.assertNotIn("hiddenvalue", out)

        quoted = privacy.redact_text('password = "two words"')
        self.assertIn("[REDACTED]", quoted)
        self.assertNotIn("two", quoted)
        self.assertNotIn("words", quoted)
        single_quoted = privacy.redact_text("secret: 'three four five'")
        self.assertIn("[REDACTED]", single_quoted)
        self.assertNotIn("three", single_quoted)
        self.assertNotIn("four", single_quoted)

        plain_key = privacy.redact_text("plain key=hiddenvalue done")
        self.assertIn("key=[REDACTED]", plain_key)
        self.assertIn("done", plain_key)
        self.assertNotIn("hiddenvalue", plain_key)

        auth = privacy.redact_text("Authorization: Token abc123 more")
        self.assertIn("[REDACTED]", auth)
        self.assertIn("more", auth)
        self.assertNotIn("abc123", auth)
        self.assertNotIn("Token", auth)

        payload = privacy.redact_secrets({
            "work_authorization": {"status": "US citizen"},
            "text": 'password = "two words"',
            "query": "?token=abc&job=7",
            "auth": "Authorization: Token abc123 more",
        })
        self.assertEqual(payload["work_authorization"], {"status": "US citizen"})
        self.assertNotIn("two", payload["text"])
        self.assertNotIn("abc", payload["query"])
        self.assertIn("&job=7", payload["query"])
        self.assertNotIn("abc123", payload["auth"])

    def test_nested_scan_warning_redaction_preserves_diagnostics(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir, tracker=False)
            posix_path = _fake_posix_user_path("alice", "My Documents", "board.txt")
            scan_report = {
                "status": "partial",
                "warnings": [
                    f"{posix_path} permission denied",
                    "https://example.com/job?token=abc123&job=7",
                    'password = "two words"',
                    "Authorization: Token auth123",
                ],
                "companies": [{
                    "company": "Fixture Motors",
                    "warnings": [
                        f"nested {posix_path} permission denied",
                    ],
                }],
            }
            result = wf.discover_jobs(
                root, [posting(jd_text="")], today=TODAY, scan_report=scan_report
            )
            self.assertTrue(result["ok"], result)
            combined = json.dumps(result, ensure_ascii=False)
            persisted = profile_paths.workflow_path(root).read_text(encoding="utf-8")
            for text in (combined, persisted):
                self.assertNotIn("My Documents", text)
                self.assertNotIn("board.txt", text)
                self.assertNotIn("abc123", text)
                self.assertNotIn("two words", text)
                self.assertNotIn("auth123", text)
                self.assertIn("permission denied", text)
                self.assertIn("&job=7", text)


class M3Phase94RedactionBoundaryTests(unittest.TestCase):
    def test_path_boundaries_remove_entire_paths_and_preserve_context(self):
        user_docs = _fake_posix_user_path("alice", "My Documents")
        board = _fake_posix_user_path("alice", "My Documents", "board.txt")
        var_dir = _fake_posix_path("var", "tmp", "secret") + "/"
        var_other = _fake_posix_path("var", "tmp", "other.txt")
        windows_dir = _fake_windows_path("Program Files", "My App")
        windows_one = _fake_windows_path("Program Files", "A", "one.txt")
        windows_two = _fake_windows_path("Users", "bob", "two.txt")

        exact_cases = [
            (f"{user_docs}/ permission denied", "[local path] permission denied",
             ("alice", "My Documents", "Documents", "folder")),
            (f"{user_docs} permission denied", "[local path]",
             ("alice", "My Documents", "Documents")),
            (f"{user_docs}/", "[local path]", ("alice", "My Documents", "Documents")),
            (f"{var_dir} permission denied", "[local path] permission denied",
             ("var", "tmp", "secret")),
            (f"{board} permission denied", "[local path] permission denied",
             ("alice", "My Documents", "board.txt")),
            (f"{board} failed and {var_other}", "[local path] failed and [local path]",
             ("alice", "My Documents", "board.txt", "other.txt")),
            (
                f"{_fake_posix_user_path('alice', 'My Documents', 'a.txt')} copied to "
                f"{_fake_posix_user_path('alice', 'My Documents', 'b.txt')}",
                "[local path] copied to [local path]",
                ("alice", "My Documents", "a.txt", "b.txt"),
            ),
            (
                f"{_fake_posix_user_path('alice', 'board.txt')}; next {var_other} failed",
                "[local path]; next [local path] failed",
                ("alice", "board.txt", "other.txt"),
            ),
            (
                f"{board}?token=hidden123&job=7",
                "[local path]?token=[REDACTED]&job=7",
                ("alice", "board.txt", "hidden123"),
            ),
            (f"{windows_one} failed and {windows_two}",
             "[local path] failed and [local path]",
             ("Program Files", "one.txt", "bob", "two.txt")),
            (f"{windows_dir}\\ permission denied",
             "[local path] permission denied", ("Program Files", "My App", "App\\")),
            (f"{windows_dir} permission denied",
             "[local path]", ("Program Files", "My App", "App")),
            (
                f"{windows_dir}\\out.txt?token=hidden123&job=7",
                "[local path]?token=[REDACTED]&job=7",
                ("Program Files", "My App", "out.txt", "hidden123"),
            ),
            (f"{_fake_posix_user_path('alice', 'my documents', 'board.txt')} permission denied",
             "[local path] permission denied",
             ("alice", "my documents", "board.txt")),
        ]
        for raw, expected, fragments in exact_cases:
            with self.subTest(raw=raw):
                output = privacy.redact_text(raw)
                self.assertEqual(output, expected)
                for fragment in fragments:
                    self.assertNotIn(fragment, output)
                self.assertEqual(privacy.redact_text(output), output)

        punctuation_cases = [
            (f"failed at {board}, retry", "failed at [local path], retry", ", retry"),
            (f"({board}); next", "([local path]); next", "); next"),
            (f"{board} (permission denied)", "[local path] (permission denied)",
             "(permission denied)"),
            (f"{windows_one}; retry", "[local path]; retry", "; retry"),
        ]
        for raw, expected, suffix in punctuation_cases:
            with self.subTest(raw=raw):
                output = privacy.redact_text(raw)
                self.assertEqual(output, expected)
                self.assertIn(suffix, output)
                for fragment in ("alice", "My Documents", "board.txt", "Program Files",
                                 "one.txt"):
                    self.assertNotIn(fragment, output)

        ordinary = "My Documents failed and copied to My App, permission denied"
        self.assertEqual(privacy.redact_text(ordinary), ordinary)
        url = f"https://example.com{_fake_posix_user_path('alice', 'file.html')}"
        self.assertEqual(privacy.redact_text(f"{url}?token=abc&job=7"),
                         f"{url}?token=[REDACTED]&job=7")

    def test_credential_boundaries_remove_values_and_preserve_context(self):
        exact_cases = [
            (r'password = "two \"quoted\" words" trailing',
             "password = [REDACTED] trailing", ("quoted", "words")),
            ('password = "two words trailing', "password = [REDACTED]",
             ("two", "words", "trailing")),
            ("password = 'two words trailing", "password = [REDACTED]",
             ("two", "words", "trailing")),
            ('password = "two words"', "password = [REDACTED]",
             ("two", "words")),
            ("password = 'three four five'", "password = [REDACTED]",
             ("three", "four", "five")),
            ("password=abc123 more", "password=[REDACTED] more", ("abc123",)),
            ("token=abc123 password=\"two words\" trailing",
             "token=[REDACTED] password=[REDACTED] trailing",
             ("abc123", "two", "words")),
            ("password=\"two words\", token=abc123; secret=xyz789.",
             "password=[REDACTED], token=[REDACTED]; secret=[REDACTED].",
             ("two", "words", "abc123", "xyz789")),
            ("(password=abc123) token=abc123, secret=abc123; api_key=abc123.",
             "(password=[REDACTED]) token=[REDACTED], secret=[REDACTED]; "
             "api_key=[REDACTED].",
             ("abc123",)),
        ]
        for raw, expected, fragments in exact_cases:
            with self.subTest(raw=raw):
                output = privacy.redact_text(raw)
                self.assertEqual(output, expected)
                for fragment in fragments:
                    self.assertNotIn(fragment, output)
                self.assertEqual(privacy.redact_text(output), output)
                self.assertEqual(privacy.redact_secrets({"text": raw})["text"],
                                 privacy.redact_text(raw))

        for name in ("token", "secret", "api_key", "key"):
            with self.subTest(name=name):
                escaped = f'{name} = "two \\"quoted\\" words" trailing'
                self.assertEqual(privacy.redact_text(escaped),
                                 f"{name} = [REDACTED] trailing")
                quoted = f"{name} = 'three four five' trailing"
                self.assertEqual(privacy.redact_text(quoted),
                                 f"{name} = [REDACTED] trailing")
                unquoted = f"{name}=abc123 more"
                self.assertEqual(privacy.redact_text(unquoted),
                                 f"{name}=[REDACTED] more")
                unterminated = f'{name} = "two words trailing'
                self.assertEqual(privacy.redact_text(unterminated),
                                 f"{name} = [REDACTED]")
                self.assertNotIn("words", privacy.redact_text(unterminated))

        auth_cases = [
            ("Authorization: Token abc123 more",
             "Authorization: [REDACTED] more", ("abc123", "Token")),
            ("Authorization: Bearer abc.def trailing",
             "Authorization: [REDACTED] trailing", ("abc.def", "Bearer")),
            ("Authorization: Basic dXNlcjpwYXNz more",
             "Authorization: [REDACTED] more", ("dXNlcjpwYXNz", "Basic")),
            ('Authorization = "two words" trailing',
             "Authorization = [REDACTED] trailing", ("two", "words")),
            ('Authorization: Token "two words" trailing',
             "Authorization: [REDACTED] trailing", ("two", "words")),
            ("Authorization: Custom abc123 more",
             "Authorization: [REDACTED] more", ("abc123", "Custom")),
        ]
        for raw, expected, fragments in auth_cases:
            with self.subTest(raw=raw):
                output = privacy.redact_text(raw)
                self.assertEqual(output, expected)
                for fragment in fragments:
                    self.assertNotIn(fragment, output)
                self.assertEqual(privacy.redact_text(output), output)

        legitimate = [
            'work_authorization = "authorized to work"',
            "work_authorization: US citizen",
            "My Documents failed and copied to My App, permission denied",
        ]
        for raw in legitimate:
            self.assertEqual(privacy.redact_text(raw), raw)
        payload = {
            "work_authorization": {"status": "US citizen"},
            "nested": {"api_token": "FIXTURE_SECRET"},
        }
        redacted = privacy.redact_secrets(payload)
        self.assertEqual(redacted["work_authorization"], payload["work_authorization"])
        self.assertEqual(redacted["nested"]["api_token"], privacy.REDACTED)

    def test_boundary_cases_through_api_and_persisted_diagnostics(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            companies = (
                "# Target Companies\n\n"
                "| # | Company | Sector | Careers URL | ATS |\n"
                "|---|---|---|---|---|\n"
                "| 1 | Lucid Motors | Automotive | https://example.com | Greenhouse |\n"
            )
            root = make_root(temp_dir, companies=companies, tracker=False)
            board = _fake_posix_user_path("alice", "My Documents", "board.txt")
            other = _fake_posix_path("var", "tmp", "other.txt")

            def failing_fetcher(spec, diagnostics=None):
                raise RuntimeError(
                    f"failed at {board}?token=SECRETTOKEN123&job=7 permission denied; "
                    r'password = "two \"quoted\" words" trailing'
                )

            status, response = call(
                root, "POST", "/api/discovery/run", {}, scan_fetcher=failing_fetcher
            )
            self.assertEqual(status, 200, response)
            api_text = json.dumps(response, ensure_ascii=False)
            scan_file = profile_paths.runtime_dir(root) / "scan_status.json"
            persisted = scan_file.read_text(encoding="utf-8")
            for text in (api_text, persisted):
                for fragment in ("alice", "My Documents", "board.txt",
                                 "SECRETTOKEN123", "quoted", "words"):
                    self.assertNotIn(fragment, text)
                self.assertIn("permission denied", text)
                self.assertIn("&job=7", text)
                self.assertIn("trailing", text)

        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir, tracker=False)
            board = _fake_posix_user_path("alice", "My Documents", "board.txt")
            other = _fake_posix_path("var", "tmp", "other.txt")
            warnings = [
                f"{board} failed and {other}",
                'secret = "unterminated secret value',
            ]
            result = wf.discover_jobs(
                root, [posting(jd_text="")], today=TODAY,
                scan_report={"status": "partial", "warnings": warnings,
                             "companies": [{"company": "Fixture Motors",
                                            "warnings": list(warnings)}]},
            )
            self.assertTrue(result["ok"], result)
            combined = json.dumps(result, ensure_ascii=False)
            persisted = profile_paths.workflow_path(root).read_text(encoding="utf-8")
            for text in (combined, persisted):
                for fragment in ("alice", "My Documents", "board.txt", "other.txt",
                                 "unterminated", "secret value"):
                    self.assertNotIn(fragment, text)
                self.assertIn("[local path] failed and [local path]", text)
                self.assertIn("secret = [REDACTED]", text)


class M3Phase95RedactionBoundaryTests(unittest.TestCase):
    def test_lowercase_mixed_case_and_repeated_space_paths(self):
        lower_docs = _fake_posix_user_path("alice", "my documents")
        other = _fake_posix_path("var", "tmp", "other.txt")
        lower_win_dir = _fake_windows_path("Program Files", "my app")
        lower_win_other = _fake_windows_path("Users", "bob", "two.txt")
        exact_cases = [
            (f"{lower_docs} permission denied", "[local path]",
             ("alice", "my documents", "documents")),
            (f"{lower_docs} failed and {other}", "[local path] [local path]",
             ("alice", "my documents", "documents")),
            (f"{_fake_posix_user_path('alice', 'my  documents')} permission denied",
             "[local path]",
             ("alice", "my  documents", "documents")),
            (f"{lower_win_dir} permission denied", "[local path]",
             ("Program Files", "my app", "app")),
            (f"{lower_win_dir} failed and {lower_win_other}",
             "[local path] [local path]",
             ("my app", "app", "bob", "two.txt")),
            (f"{_fake_posix_user_path('alice', 'my Documents')} permission denied",
             "[local path]",
             ("alice", "my Documents", "Documents")),
            (f"{_fake_posix_user_path('alice', 'MY DOCUMENTS')} permission denied",
             "[local path]",
             ("alice", "MY DOCUMENTS", "DOCUMENTS")),
            (f"{_fake_posix_user_path('alice', 'my documents')}/ permission denied",
             "[local path] permission denied",
             ("alice", "my documents", "documents")),
            (f"{_fake_posix_user_path('alice', 'my documents', 'board.txt')} permission denied",
             "[local path] permission denied",
             ("alice", "my documents", "board.txt")),
            (f"{_fake_posix_user_path('alice', 'my documents')}?token=abc&job=7",
             "[local path]?token=[REDACTED]&job=7",
             ("alice", "my documents", "abc")),
            (f"{_fake_posix_user_path('alice', 'my documents', 'board.txt')}#section failed",
             "[local path]#section failed",
             ("alice", "board.txt")),
        ]
        for raw, expected, fragments in exact_cases:
            with self.subTest(raw=raw):
                output = privacy.redact_text(raw)
                self.assertEqual(output, expected)
                for fragment in fragments:
                    self.assertNotIn(fragment, output)
                self.assertEqual(privacy.redact_text(output), output)
        ordinary = "my documents failed and copied to my app"
        self.assertEqual(privacy.redact_text(ordinary), ordinary)
        self.assertEqual(
            privacy.redact_text(f"error:{lower_docs} permission denied"),
            "error:[local path]",
        )

    def test_local_file_urls_and_remote_url_boundaries(self):
        posix = _fake_posix_user_path("alice", "My Documents", "board.txt")
        posix_lower = _fake_posix_user_path("alice", "my documents", "board.txt")
        win_url_path = _fake_windows_path("Program Files", "My App", "out.txt") \
            .replace(chr(92), "/")
        win_lower_url = _fake_windows_path("Program Files", "my app", "out.txt") \
            .replace(chr(92), "/")
        cases = [
            (f"file://{posix} permission denied",
             "file:///[local path] permission denied",
             ("alice", "My Documents", "board.txt")),
            (f"file://{posix_lower} permission denied",
             "file:///[local path] permission denied",
             ("alice", "my documents", "board.txt")),
            (f"file://{posix}?token=secret&job=7",
             "file:///[local path]?token=[REDACTED]&job=7",
             ("alice", "board.txt", "secret")),
            (f"file://{posix}#section permission denied",
             "file:///[local path]#section permission denied",
             ("alice", "board.txt")),
            (f"file://localhost{posix} permission denied",
             "file:///[local path] permission denied",
             ("alice", "board.txt")),
            (f"file:///{win_url_path} permission denied",
             "file:///[local path] permission denied",
             ("Program Files", "My App", "out.txt")),
            (f"file:///{win_lower_url}?token=secret&job=7",
             "file:///[local path]?token=[REDACTED]&job=7",
             ("Program Files", "my app", "out.txt", "secret")),
        ]
        for raw, expected, fragments in cases:
            with self.subTest(raw=raw):
                output = privacy.redact_text(raw)
                self.assertEqual(output, expected)
                for fragment in fragments:
                    self.assertNotIn(fragment, output)
                self.assertEqual(privacy.redact_text(output), output)

        remote = f"https://example.com{_fake_posix_user_path('alice', 'file.txt')}"
        expected_remote = f"{remote}?token=[REDACTED]&job=7"
        self.assertEqual(privacy.redact_text(f"{remote}?token=secret&job=7"),
                         expected_remote)
        remote_win = (f"https://example.com/"
                      f"{_fake_windows_path('Users', 'alice', 'file.txt').replace(chr(92), '/')}"
                      "?token=secret&job=7")
        self.assertEqual(
            privacy.redact_text(remote_win),
            remote_win.replace("secret", "[REDACTED]"),
        )

    def test_authorization_multi_parameter_headers(self):
        digest = (
            'Authorization: Digest username="user", realm="test", nonce="NONCE123", '
            'uri="/protected", response="RESPONSE123", opaque="OPAQUE123"'
        )
        self.assertEqual(privacy.redact_text(digest), "Authorization: [REDACTED]")
        escaped = (
            r'Authorization: Digest username="us\"er", '
            r'response="SECRET\"RESPONSE", nonce="NONCE123" trailing'
        )
        escaped_out = privacy.redact_text(escaped)
        self.assertEqual(escaped_out, "Authorization: [REDACTED] trailing")
        for fragment in ("SECRET", "RESPONSE", "NONCE123", "us\\"):
            self.assertNotIn(fragment, escaped_out)

        unterminated = 'Authorization: Digest username="user", response="SECRETTRAIL trailing'
        unterminated_out = privacy.redact_text(unterminated)
        self.assertEqual(unterminated_out, "Authorization: [REDACTED]")
        self.assertNotIn("SECRETTRAIL", unterminated_out)
        self.assertNotIn("trailing", unterminated_out)

        empty_values = (
            'Authorization: Digest username="", nonce="", opaque=, '
            'response="RESPONSE123", uri="/p"'
        )
        self.assertEqual(privacy.redact_text(empty_values), "Authorization: [REDACTED]")
        mixed_case = (
            'AUTHORIZATION: dIgEsT UserName="u", Response="RESP123", Nonce="NONCE123"'
        )
        self.assertEqual(privacy.redact_text(mixed_case), "AUTHORIZATION: [REDACTED]")
        followed = (
            'Authorization: Digest username="user", response="RESPONSE123" '
            "trailing diagnostic"
        )
        followed_out = privacy.redact_text(followed)
        self.assertEqual(followed_out, "Authorization: [REDACTED] trailing diagnostic")
        self.assertNotIn("RESPONSE123", followed_out)

        multiple = (
            'Authorization: Digest username="u", response="RESP123" then '
            "Authorization: Token TOKEN123 trailing"
        )
        multiple_out = privacy.redact_text(multiple)
        self.assertEqual(
            multiple_out,
            "Authorization: [REDACTED] then Authorization: [REDACTED] trailing",
        )
        for fragment in ("RESP123", "TOKEN123"):
            self.assertNotIn(fragment, multiple_out)

        custom_multi = (
            'Authorization: Custom token="TOKEN123", signature="SIG123" trailing'
        )
        custom_out = privacy.redact_text(custom_multi)
        self.assertEqual(custom_out, "Authorization: [REDACTED] trailing")
        for fragment in ("TOKEN123", "SIG123"):
            self.assertNotIn(fragment, custom_out)

        for raw, expected in (
            ("Authorization: Bearer abc.def trailing", "Authorization: [REDACTED] trailing"),
            ("Authorization: Basic dXNlcjpwYXNz more", "Authorization: [REDACTED] more"),
            ("Authorization: Token abc123 more", "Authorization: [REDACTED] more"),
            ("Authorization: Custom abc123 more", "Authorization: [REDACTED] more"),
        ):
            with self.subTest(raw=raw):
                output = privacy.redact_text(raw)
                self.assertEqual(output, expected)
                self.assertEqual(privacy.redact_text(output), output)

    def test_trailing_punctuation_and_space_before_separator(self):
        file_posix = _fake_posix_user_path("alice", "My Documents", "board.txt")
        win_path = _fake_windows_path("Program Files", "My App", "out.txt")
        punctuation_cases = [
            (f"failed at {file_posix}. Next step", "failed at [local path]. Next step",
             ". Next step"),
            (f"failed at {file_posix}... next", "failed at [local path]... next",
             "... next"),
            (f"failed at {file_posix}, retry", "failed at [local path], retry",
             ", retry"),
            (f"failed at {file_posix}; next", "failed at [local path]; next",
             "; next"),
            (f"failed at ({file_posix}) next", "failed at ([local path]) next",
             ") next"),
            (f"failed at [{file_posix}] next", "failed at [[local path]] next",
             "] next"),
            (f'failed at "{file_posix}" next', 'failed at "[local path]" next',
             '" next'),
            (f"{win_path}. Next", "[local path]. Next", ". Next"),
        ]
        for raw, expected, suffix in punctuation_cases:
            with self.subTest(raw=raw):
                output = privacy.redact_text(raw)
                self.assertEqual(output, expected)
                self.assertIn(suffix, output)
                self.assertNotIn("alice", output)
                self.assertNotIn("board.txt", output)
                self.assertNotIn("Program Files", output)
                self.assertNotIn("out.txt", output)

        space_before_sep = f"{_fake_posix_user_path('alice', 'My Documents')} " \
                          "/board.txt permission denied"
        output = privacy.redact_text(space_before_sep)
        self.assertEqual(output, "[local path] permission denied")
        self.assertNotIn("/board.txt", output)

        win_space_before_sep = f"{_fake_windows_path('Program Files', 'My App')} " \
                               "\\out.txt permission denied"
        output = privacy.redact_text(win_space_before_sep)
        self.assertEqual(output, "[local path] permission denied")
        self.assertNotIn("out.txt", output)

    def test_phase95_cases_through_api_and_persisted_diagnostics(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            companies = (
                "# Target Companies\n\n"
                "| # | Company | Sector | Careers URL | ATS |\n"
                "|---|---|---|---|---|\n"
                "| 1 | Lucid Motors | Automotive | https://example.com | Greenhouse |\n"
            )
            root = make_root(temp_dir, companies=companies, tracker=False)
            lower_path = _fake_posix_user_path("alice", "my documents")
            other = _fake_posix_path("var", "tmp", "other.txt")
            board_file = _fake_posix_user_path("alice", "My Documents", "board.txt")

            def failing_fetcher(spec, diagnostics=None):
                raise RuntimeError(
                    f"failed at {lower_path} failed and {other}; "
                    'Authorization: Digest username="user", response="SECRETRESP", '
                    'nonce="NONCE123" permission denied'
                )

            status, response = call(
                root, "POST", "/api/discovery/run", {}, scan_fetcher=failing_fetcher
            )
            self.assertEqual(status, 200, response)
            api_text = json.dumps(response, ensure_ascii=False)
            scan_file = profile_paths.runtime_dir(root) / "scan_status.json"
            persisted = scan_file.read_text(encoding="utf-8")
            for text in (api_text, persisted):
                for fragment in ("alice", "my documents", "documents", "other.txt",
                                 "SECRETRESP", "NONCE123"):
                    self.assertNotIn(fragment, text)
                self.assertIn("[local path] [local path]; Authorization: [REDACTED]",
                              text)
                self.assertIn("permission denied", text)

        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir, tracker=False)
            board = _fake_posix_user_path("alice", "My Documents", "board.txt")
            lower = _fake_posix_user_path("alice", "my documents")
            warnings = [
                f"{lower} failed and {_fake_posix_path('var', 'tmp', 'other.txt')}",
                f"file://{board} permission denied",
                'Authorization: Digest username="u", response="RESPONSE123", '
                'nonce="NONCE123" trailing',
            ]
            result = wf.discover_jobs(
                root, [posting(jd_text="")], today=TODAY,
                scan_report={"status": "partial", "warnings": warnings,
                             "companies": [{"company": "Fixture Motors",
                                            "warnings": list(warnings)}]},
            )
            self.assertTrue(result["ok"], result)
            combined = json.dumps(result, ensure_ascii=False)
            persisted = profile_paths.workflow_path(root).read_text(encoding="utf-8")
            for text in (combined, persisted):
                for fragment in ("alice", "my documents", "documents", "board.txt",
                                 "other.txt", "RESPONSE123", "NONCE123"):
                    self.assertNotIn(fragment, text)
                self.assertIn("[local path] [local path]", text)
                self.assertIn("file:///[local path] permission denied", text)
                self.assertIn("Authorization: [REDACTED] trailing", text)


class M3Phase96PrivacyBoundaryTests(unittest.TestCase):
    def test_structural_path_spans_and_unquoted_ambiguity(self):
        win_sep = chr(92)
        cases = [
            (f"{_fake_posix_user_path('alice', 'my failed project')} permission denied",
             "[local path]", ("alice", "my failed project")),
            (_fake_posix_user_path("alice", "failed projects archive"),
             "[local path]", ("alice", "failed projects archive")),
            (_fake_posix_user_path("alice", "permission denied documents"),
             "[local path]", ("alice", "permission denied documents")),
            (_fake_posix_user_path("alice", "copied to archive"),
             "[local path]", ("alice", "copied to archive")),
            (_fake_posix_user_path("alice", "and another folder"),
             "[local path]", ("alice", "and another folder")),
            (_fake_windows_path("Users", "alice", "my failed project", "resume.pdf"),
             "[local path]", ("alice", "my failed project", "resume.pdf")),
            (_fake_windows_path("Users", "alice", "permission denied documents",
                                "resume.pdf"),
             "[local path]", ("alice", "permission denied documents", "resume.pdf")),
            (_fake_windows_path("Users", "alice", "next generation tools", "resume.pdf"),
             "[local path]", ("alice", "next generation tools", "resume.pdf")),
            (f"file://{_fake_posix_user_path('alice', 'my failed project', 'board.txt')} "
             "permission denied",
             "file:///[local path] permission denied",
             ("alice", "my failed project", "board.txt")),
            ("file:///"
             + _fake_windows_path("Users", "alice", "my failed project", "resume.pdf")
             .replace(win_sep, "/") + " permission denied",
             "file:///[local path] permission denied",
             ("alice", "my failed project", "resume.pdf")),
            (f'"{_fake_posix_user_path("alice", "My Documents", "board.txt")}" '
             "permission denied",
             '"[local path]" permission denied',
             ("alice", "My Documents", "board.txt")),
            (f"Could not open {_fake_posix_user_path('alice', 'My Documents')}: "
             "permission denied",
             "Could not open [local path]: permission denied",
             ("alice", "My Documents")),
            (f"failed at {_fake_posix_user_path('alice', 'My Documents', 'board.txt')}. "
             "Next step",
             "failed at [local path]. Next step", ("alice", "board.txt")),
            (f"{_fake_posix_user_path('alice', 'my  repeated  spaces_2')} and "
             f"{_fake_posix_path('var', 'tmp', 'another-folder', 'v3.txt')} failed",
             "[local path] [local path] failed",
             ("alice", "repeated", "spaces_2", "another-folder", "v3.txt")),
            (f"error: {_fake_windows_path('Users', 'alice', 'Fixture Folder', 'resume_v2.pdf')}"
             "; retry",
             "error: [local path]; retry",
             ("alice", "Fixture Folder", "resume_v2.pdf")),
            (f"file: {_fake_posix_user_path('alice', 'My Documents', 'report.txt')} "
             "(permission denied)",
             "file: [local path] (permission denied)",
             ("alice", "My Documents", "report.txt")),
        ]
        for raw, expected, fragments in cases:
            with self.subTest(raw=raw):
                output = privacy.redact_text(raw)
                self.assertEqual(output, expected)
                for fragment in fragments:
                    self.assertNotIn(fragment, output)
                self.assertEqual(privacy.redact_text(output), output)

        # With unquoted whitespace after a directory-like path and no structural
        # delimiter, the scanner cannot know whether remaining words are directories
        # or prose; it consumes them (privacy over prose) rather than guessing.
        for raw, expected in (
            (f"Path {_fake_posix_user_path('alice', 'My Documents')} caused an exception",
             "Path [local path]"),
            (f"Could not open {_fake_posix_user_path('alice', 'My Documents')} today",
             "Could not open [local path]"),
            (f"Path {_fake_posix_user_path('alice', 'My Documents')} needs attention",
             "Path [local path]"),
            (f"{_fake_posix_user_path('alice', 'My Documents')} permission denied",
             "[local path]"),
            (f"{_fake_windows_path('Program Files', 'My App')} permission denied",
             "[local path]"),
            (f"{_fake_posix_user_path('alice', 'my documents')} permission denied",
             "[local path]"),
        ):
            with self.subTest(ambiguous=raw):
                output = privacy.redact_text(raw)
                self.assertEqual(output, expected)
                for fragment in ("alice", "My Documents", "my documents", "Program Files",
                                 "My App"):
                    self.assertNotIn(fragment, output)
                self.assertEqual(privacy.redact_text(output), output)

        # A trailing separator or a file-like final component is a reliable
        # boundary, so following diagnostic prose is preserved.
        for raw, expected in (
            (f"{_fake_posix_user_path('alice', 'My Documents')}/ permission denied",
             "[local path] permission denied"),
            (f"{_fake_windows_path('Program Files', 'My App')}{win_sep} permission denied",
             "[local path] permission denied"),
            (f"{_fake_posix_user_path('alice', 'My Documents', 'board.txt')} permission denied",
             "[local path] permission denied"),
        ):
            with self.subTest(delimited=raw):
                output = privacy.redact_text(raw)
                self.assertEqual(output, expected)
                self.assertEqual(privacy.redact_text(output), output)

    def test_remote_file_urls_unc_and_https_boundary(self):
        win_sep = chr(92)
        unc_path = win_sep * 2 + win_sep.join(
            ("server", "share", "Users", "alice", "file.txt")
        )
        https_path = ("https://example.com"
                      f"{_fake_posix_user_path('alice', 'file.txt')}"
                      "?token=secret&job=7")
        expected_https = ("https://example.com"
                          f"{_fake_posix_user_path('alice', 'file.txt')}"
                          "?token=[REDACTED]&job=7")
        cases = [
            (f"file://server/share{_fake_posix_user_path('alice', 'file.txt')} "
             "permission denied",
             "file://[remote]/[local path] permission denied",
             ("server", "share", "alice", "file.txt")),
            ('"file://nas.example/private share/department/resume.pdf" failed',
             '"file://[remote]/[local path]" failed',
             ("nas.example", "private share", "department", "resume.pdf")),
            (f"{unc_path} permission denied",
             "[local path] permission denied",
             ("server", "share", "alice", "file.txt")),
            (https_path, expected_https, ("secret",)),
        ]
        for raw, expected, fragments in cases:
            with self.subTest(raw=raw):
                output = privacy.redact_text(raw)
                self.assertEqual(output, expected)
                for fragment in fragments:
                    self.assertNotIn(fragment, output)
                self.assertEqual(privacy.redact_text(output), output)
        for already_redacted in ("file://[remote]/[local path] permission denied",
                                 "file:///[local path] permission denied"):
            self.assertEqual(privacy.redact_text(already_redacted), already_redacted)

    def test_submission_tracker_errors_redacted_before_persistence_and_api(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            discovered = wf.discover_jobs(root, [posting()], today=TODAY)
            key = discovered["opportunities"][0]["workflow_key"]
            folder = write_tailoring_config(root, key)
            self.assertTrue(wf.prepare_resume(root, key, builder=fake_builder)["ok"])
            self.assertTrue(wf.approve_resume(root, key, approve=True)["ok"])
            self.assertTrue(wf.mark_questions_reviewed(root, key, confirm=True)["ok"])
            self.assertTrue(wf.approve_submission(root, key, approve=True)["ok"])

            tracker_file = _fake_posix_user_path("alice", "My Documents", "tracker.xlsx")
            error = (
                "PermissionError: [Errno 13] Permission denied: "
                f"'{tracker_file}'; token=TRACKER_SECRET"
            )
            with mock.patch.object(
                tracker_service, "add_application",
                return_value={"ok": False, "error": error,
                              "details": [{"message": error}]},
            ):
                status, response = call(
                    root, "POST", f"/api/opportunities/{key}/submission/record",
                    {"confirm": True},
                )
            self.assertEqual(status, 200, response)
            response_text = json.dumps(response, ensure_ascii=False)
            persisted_text = profile_paths.workflow_path(root).read_text(encoding="utf-8")
            for text in (response_text, persisted_text):
                for fragment in ("alice", "My Documents", "tracker.xlsx", "TRACKER_SECRET"):
                    self.assertNotIn(fragment, text)
                self.assertIn("PermissionError", text)
                self.assertIn("Permission denied", text)
                self.assertIn("[local path]", text)
                self.assertIn("[REDACTED]", text)
            self.assertEqual(response["tracker_warning"],
                             "PermissionError: [Errno 13] Permission denied: "
                             "'[local path]'; token=[REDACTED]")
            state = wf.load_workflow_state(root)
            entry = state["opportunities"][key]
            self.assertEqual(entry["submission"]["tracker_error"],
                             response["tracker_warning"])
            self.assertFalse(any(fragment in str(entry["submission"].get("tracker", ""))
                                 for fragment in ("alice", "TRACKER_SECRET")))
            self.assertTrue(folder.is_dir())
            self.assertEqual(
                privacy.redact_sensitive({
                    "work_authorization": {"status": "US citizen"},
                    "errors": [{"message": error}, error],
                })["work_authorization"],
                {"status": "US citizen"},
            )

    def test_cli_text_adapters_redact_paths_and_preserve_useful_output(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir, tracker=True)
            marker = _fake_posix_user_path("alice", "My Documents", "private marker")
            unsafe_title = f"ADAS Validation Engineer {marker}"
            discovered = wf.discover_jobs(
                root, [posting(title=unsafe_title)], today=TODAY
            )
            self.assertTrue(discovered["ok"], discovered)
            folder = Path(wf.select_opportunity(
                root, discovered["opportunities"][0]["workflow_key"]
            )["folder"])
            env = {**os.environ, profile_paths.ENV_VAR: str(root),
                   "PYTHONDONTWRITEBYTECODE": "1"}

            review = run_cli("workflow.py", "review", "--text", env=env)
            self.assertEqual(review.returncode, 0, review.stderr)
            self.assertIn("ADAS Validation Engineer", review.stdout)
            self.assertIn("Tier: A", review.stdout)
            self.assertNotIn(marker, review.stdout)
            self.assertNotIn(_fake_posix_path("Users", "alice"), review.stdout)
            self.assertIn("[local path]", review.stdout)

            ranked = run_cli(
                "match_job.py", "rank", "--job-folder", str(folder), "--text", env=env
            )
            self.assertEqual(ranked.returncode, 0, ranked.stderr)
            self.assertNotIn(marker, ranked.stdout)
            self.assertNotIn(str(root), ranked.stdout)

            status = run_cli("onboarding.py", "status", "--text", env=env)
            self.assertEqual(status.returncode, 0, status.stderr)
            self.assertIn("Profile root:", status.stdout)
            self.assertIn("Overall:", status.stdout)
            self.assertNotIn(str(root), status.stdout)
            self.assertNotIn("alice", status.stdout)

            structured = run_cli("onboarding.py", "status", env=env)
            self.assertEqual(structured.returncode, 0, structured.stderr)
            self.assertNotIn(str(root), structured.stdout)


if __name__ == "__main__":
    unittest.main()
