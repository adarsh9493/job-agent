"""Optional real-browser smoke tests for the local UI (skips when Chromium is unavailable)."""
from __future__ import annotations

import copy
import json
import os
import sys
import tempfile
import threading
import unittest
import zipfile
from datetime import date
from pathlib import Path
from xml.sax.saxutils import escape

ROOT = Path(__file__).resolve().parents[1]
for sub in ("scripts", "scripts/runtime", "scripts/scan", "scripts/tailoring"):
    path = str(ROOT / sub)
    if path not in sys.path:
        sys.path.insert(0, path)

import profile_paths  # noqa: E402
import ui_server  # noqa: E402
from services import (  # noqa: E402
    answer_bank_service as banks,
    profile_service,
    resume_service,
    tracker_service,
    workflow_service as wf,
)

STRONG_PROFILE = {
    "schema_version": 1,
    "identity": {
        "legal_name": "Fixture User",
        "email": "fixture@example.com",
        "phone": "555-010-0100",
    },
    "work_authorization": {"status": "authorized to work in the US"},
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

COMPANIES_MD = (
    "# Target Companies\n\n"
    "| # | Company | Sector | Careers URL | ATS |\n"
    "|---|---|---|---|---|\n"
    "| 1 | Fixture Motors | Automotive | https://example.com/jobs | Workday |\n"
)

RESUME_TEXT = """Fixture User
fixture@example.com | 555-010-0100 | Detroit, MI
SKILLS
Python, CANoe, HIL, ADAS validation, test automation, requirements analysis
EXPERIENCE
ADAS Validation Engineer
Fixture Motors | 2020 - Present
Developed HIL test plans and test automation for ADAS features
Analyzed requirements and logged defects
EDUCATION
B.S. Mechanical Engineering
"""

TAILORING_BASE = {
    "PROJECTS": {},
    "EXPERIENCE": (
        "<p><strong>ADAS Validation Engineer</strong>, Fixture Motors (2020 - Present)</p>"
        "<ul><li>Developed HIL test plans and test automation for ADAS features.</li>"
        "<li>Analyzed requirements and logged defects.</li></ul>"
    ),
    "EDUCATION": "<p>B.S. Mechanical Engineering</p>",
}


def _docx(path: Path) -> Path:
    lines = [
        "FIXTURE USER",
        "fixture@example.com | 555-010-0100 | Detroit, MI",
        "SKILLS", "Python, CANoe",
        "EXPERIENCE", "ADAS Validation Engineer",
        "Fixture Motors | Jan 2022 - Present", "Ran HIL tests",
        "EDUCATION", "B.S. Mechanical Engineering, Example University, 2021",
    ]
    paragraphs = "".join(f"<w:p><w:r><w:t>{escape(line)}</w:t></w:r></w:p>" for line in lines)
    document = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{paragraphs}</w:body></w:document>"
    )
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("word/document.xml", document)
    return path


def _accept_modal(page):
    page.wait_for_selector("dialog.confirm-dialog[open]", timeout=10000)
    page.locator("dialog.confirm-dialog button.confirm-primary").click()
    page.wait_for_selector("dialog.confirm-dialog[open]", state="detached", timeout=10000)


def _cancel_modal(page):
    page.wait_for_selector("dialog.confirm-dialog[open]", timeout=10000)
    page.locator("dialog.confirm-dialog .confirm-actions button.button-secondary").click()
    page.wait_for_selector("dialog.confirm-dialog[open]", state="detached", timeout=10000)


def _seeded_profile(temp_dir: str) -> tuple[Path, str]:
    root = Path(temp_dir) / "profile"
    profile_service.initialize_profile(root)
    assert profile_service.save_profile(copy.deepcopy(STRONG_PROFILE), root)["ok"]
    (root / "career" / "preferences" / "companies.md").write_text(
        COMPANIES_MD, encoding="utf-8"
    )
    banks.initialize(root=root)
    assert banks.add_question("What is your preferred office snack?", "Fruit", root=root)["ok"]
    assert banks.approve_answer("What is your preferred office snack?", root=root)["ok"]
    tracker_service.initialize_tracker(root)
    (profile_paths.resume_dir(root) / "tailoring-base.json").write_text(
        json.dumps(TAILORING_BASE), encoding="utf-8"
    )
    source = Path(temp_dir) / "fixture_resume.md"
    source.write_text(RESUME_TEXT, encoding="utf-8")
    assert resume_service.create_review_artifact(source, root=root)["ok"]
    assert resume_service.confirm_review(root=root, approve=True)["ok"]
    assert profile_service.save_profile(copy.deepcopy(STRONG_PROFILE), root)["ok"]
    today = date.today().isoformat()
    discovered = wf.discover_jobs(root, [
        {"title": "ADAS Validation Engineer", "company": "Fixture Motors",
         "location": "Detroit, MI", "posted": today, "url": "https://example.com/job/1",
         "job_id": "J1", "source": "fixture-scanner", "jd_text": STRONG_JD},
        {"title": "ADAS Test Engineer", "company": "Fixture Motors",
         "location": "Detroit, MI", "posted": today, "url": "https://example.com/job/2",
         "job_id": "J2", "source": "fixture-scanner"},
    ], today=today)
    assert discovered["ok"], discovered
    return root, discovered["opportunities"][0]["workflow_key"]


class BrowserSmokeTests(unittest.TestCase):
    def test_onboarding_to_main_shell_in_browser(self):
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            self.skipTest("playwright is not installed")
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "profile"
            resume = _docx(Path(temp_dir) / "resume.docx")
            server = ui_server.create_server(root=root, port=0)
            port = server.server_address[1]
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with sync_playwright() as playwright:
                    try:
                        browser = playwright.chromium.launch(headless=True)
                    except Exception:
                        self.skipTest("Chromium is not available for browser smoke test")
                    page = browser.new_page()
                    errors = []
                    page.on("pageerror", lambda error: errors.append(str(error)))
                    page.goto(f"http://127.0.0.1:{port}/", wait_until="networkidle")
                    self.assertIn("Welcome to Job Agent", page.content())
                    page.get_by_role("button", name="Create local profile & continue").click()
                    page.wait_for_selector("text=Add your master resume")
                    page.set_input_files("input[type=file]", str(resume))
                    page.get_by_role("button", name="Upload resume").click()
                    page.wait_for_selector("text=Review extracted information", timeout=10000)
                    contact = page.locator(".card", has_text="Contact information").first
                    contact.locator("input").nth(0).fill("Fixture Reviewed")
                    page.get_by_role("button", name="Confirm profile details").click()
                    page.wait_for_selector("text=Questionnaire progress", timeout=10000)
                    preferred_card = page.locator(
                        "[data-question-id='personal.preferred_name']"
                    )
                    preferred_card.locator("input[type='text']").fill("Fixture Reviewed")
                    preferred_card.get_by_role("button", name="Save", exact=True).click()
                    page.wait_for_selector(
                        "[data-question-id='personal.preferred_name']"
                        "[data-status='answered_needs_review']",
                        timeout=10000,
                    )
                    preferred_card = page.locator(
                        "[data-question-id='personal.preferred_name']"
                    )
                    preferred_card.get_by_role("button", name="Approve", exact=True).click()
                    page.wait_for_selector(
                        "[data-question-id='personal.preferred_name']"
                        "[data-status='answered_approved']",
                        timeout=10000,
                    )
                    page.get_by_role("button", name="Continue to preferences").click()
                    page.wait_for_selector("text=Target job titles", timeout=10000)
                    page.get_by_role("button", name="Continue to readiness").click()
                    page.wait_for_selector("text=Profile readiness", timeout=10000)
                    page.wait_for_selector("text=Enter Job Agent", timeout=10000)
                    page.get_by_role("button", name="Enter Job Agent").click()
                    page.wait_for_selector("text=Dashboard", timeout=5000)
                    page.wait_for_selector("text=Discovered opportunities", timeout=10000)
                    self.assertIn("No applications yet", page.content())
                    self.assertNotIn("planned for Phase 8", page.content())
                    page.get_by_role("button", name="Answer Bank").click()
                    page.wait_for_selector(
                        "text=What name would you prefer to be called?"
                    )
                    page.get_by_role("button", name="Profile Settings").click()
                    page.wait_for_selector("text=Work authorization")
                    self.assertEqual(errors, [])
                    self.assertTrue((root / "profile.json").is_file())
                    self.assertTrue((root / "career" / "resume" / "resume.docx").is_file())
                    browser.close()
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)

    def test_review_existing_application_answer_shows_separate_suggestion_in_browser(self):
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            self.skipTest("playwright is not installed")
        with tempfile.TemporaryDirectory() as temp_dir:
            root, key = _seeded_profile(temp_dir)
            self.assertTrue(banks.add_question(
                "Are you willing to relocate?", "Yes", root=root
            )["ok"])
            self.assertTrue(banks.approve_answer(
                "Are you willing to relocate?", root=root
            )["ok"])
            saved = wf.save_question_answer(
                root, key, "Are you willing to relocate?", "No"
            )
            self.assertTrue(saved["ok"], saved)
            # Legacy/incomplete source metadata with a saved application answer must still
            # be displayed and preserved as the application answer, not a pure suggestion.
            state = wf.load_workflow_state(root)
            legacy_record = next(
                record for record in state["opportunities"][key]["questions"]
                if record["question"] == "Are you willing to relocate?"
            )
            legacy_record["source"] = {"type": "user_input", "status": "legacy"}
            legacy_record["proposed_answer"] = "   "
            legacy_record["answer"] = "No"
            wf.save_workflow_state(state, root)
            entry_before = copy.deepcopy(
                wf.load_workflow_state(root)["opportunities"][key]
            )
            bank_path = profile_paths.answers_path(root)
            bank_before = bank_path.read_bytes()
            server = ui_server.create_server(root=root, port=0)
            port = server.server_address[1]
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with sync_playwright() as playwright:
                    try:
                        browser = playwright.chromium.launch(headless=True)
                    except Exception:
                        self.skipTest("Chromium is not available for browser smoke test")
                    page = browser.new_page()
                    errors = []
                    page.on("pageerror", lambda error: errors.append(str(error)))
                    page.on("console", lambda message: errors.append(message.text)
                            if message.type == "error" else None)
                    page.set_default_timeout(20000)
                    page.goto(f"http://127.0.0.1:{port}/", wait_until="networkidle")
                    page.wait_for_selector("text=Discovered opportunities")
                    page.get_by_role("button", name="Find Jobs", exact=True).click()
                    page.wait_for_selector("text=Run job discovery")
                    page.wait_for_selector("text=ADAS Validation Engineer")
                    page.locator(
                        ".opportunity-card", has_text="ADAS Validation Engineer"
                    ).first.get_by_role("button", name="Open opportunity").click()
                    page.wait_for_selector("text=Opportunity workspace")
                    page.wait_for_selector("text=Application questions")
                    card = page.locator(
                        ".question-card", has_text="Are you willing to relocate?"
                    ).first
                    self.assertEqual(card.locator("textarea").input_value(), "No")
                    page.locator(
                        "input[aria-label='New application question']"
                    ).fill("Are you willing to relocate?")
                    page.get_by_role("button", name="Check Answer Bank").click()
                    page.wait_for_selector(".answer-bank-review-notice", timeout=15000)
                    notice = page.locator(".answer-bank-review-notice")
                    notice_text = notice.inner_text()
                    self.assertIn("Existing application answer preserved", notice_text)
                    self.assertIn("No", notice_text)
                    self.assertIn("Read-only Answer Bank suggestion (not applied)",
                                  notice_text)
                    self.assertIn("Yes", notice_text)
                    self.assertIn("explicit save/confirmation", notice_text)
                    self.assertEqual(notice.locator("button").count(), 0)
                    card = page.locator(
                        ".question-card", has_text="Are you willing to relocate?"
                    ).first
                    self.assertEqual(card.locator("textarea").input_value(), "No")
                    self.assertEqual(
                        wf.load_workflow_state(root)["opportunities"][key],
                        entry_before,
                    )
                    self.assertEqual(bank_path.read_bytes(), bank_before)
                    self.assertEqual(errors, [])
                    browser.close()
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)

    def test_discovery_tailoring_questions_submission_tracker_flow_in_browser(self):
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            self.skipTest("playwright is not installed")
        with tempfile.TemporaryDirectory() as temp_dir:
            root, _key = _seeded_profile(temp_dir)
            master = resume_service.list_master_resumes(root)
            self.assertEqual(len(master), 1)
            master_bytes = master[0].read_bytes()
            server = ui_server.create_server(root=root, port=0)
            port = server.server_address[1]
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with sync_playwright() as playwright:
                    try:
                        browser = playwright.chromium.launch(headless=True)
                    except Exception:
                        self.skipTest("Chromium is not available for browser smoke test")
                    page = browser.new_page()
                    errors = []
                    page.on("pageerror", lambda error: errors.append(str(error)))
                    page.on("console", lambda message: errors.append(message.text)
                            if message.type == "error" else None)
                    page.set_default_timeout(20000)
                    page.goto(f"http://127.0.0.1:{port}/", wait_until="networkidle")
                    page.wait_for_selector("text=Discovered opportunities")
                    self.assertIn("Tier A", page.content())

                    page.get_by_role("button", name="Find Jobs", exact=True).click()
                    page.wait_for_selector("text=Run job discovery")
                    page.wait_for_selector("text=ADAS Validation Engineer")
                    self.assertIn("Approved companies", page.content())
                    self.assertIn("Fixture Motors", page.content())
                    # Filter to incomplete opportunities via the tier select.
                    tier_select = page.locator("select[aria-label='Filter by tier']")
                    tier_select.select_option("Incomplete")
                    page.wait_for_timeout(150)
                    self.assertEqual(
                        page.locator(".opportunity-card").count(), 1
                    )
                    self.assertIn("ADAS Test Engineer",
                                  page.locator(".opportunity-card").inner_text())
                    tier_select.select_option("all")
                    page.wait_for_timeout(150)

                    # Attach/paste a JD for the incomplete opportunity and re-evaluate.
                    page.locator(".opportunity-card", has_text="ADAS Test Engineer") \
                        .get_by_role("button", name="Open opportunity").click()
                    page.wait_for_selector("text=JD missing")
                    page.locator("textarea[aria-label='Paste job description']").fill(STRONG_JD)
                    page.get_by_role("button", name="Attach job description & re-evaluate").click()
                    page.wait_for_selector("text=Complete JD", timeout=20000)
                    page.get_by_role("button", name="Back to opportunities").click()
                    page.wait_for_selector("text=Run job discovery")

                    # Open the strong opportunity workspace.
                    page.locator(".opportunity-card", has_text="ADAS Validation Engineer") \
                        .first.get_by_role("button", name="Open opportunity").click()
                    page.wait_for_selector("text=Opportunity workspace")
                    page.wait_for_selector("text=Match analysis")
                    self.assertIn("Strong matching qualifications", page.content())
                    self.assertIn("Unconfirmed resume review data is never used", page.content())

                    # Tailoring brief -> reviewable config form -> generate -> approve.
                    page.get_by_role("button", name="Generate tailoring brief").click()
                    page.wait_for_selector("text=Tailoring configuration")
                    self.assertIn("Do not add (no verified evidence)", page.content())
                    page.locator("textarea[aria-label='Tailoring summary']").fill(
                        "ADAS validation engineer with Python, CANoe, HIL test and test automation."
                    )
                    page.get_by_role("button", name="Add skill group").click()
                    page.locator("input[aria-label='Skill group label']").fill("Tools")
                    page.locator("input[aria-label='Skill group content']").fill("Python, CANoe")
                    page.locator("textarea[aria-label='Cover letter paragraphs']").fill(
                        "Fixture cover letter based on verified ADAS validation experience."
                    )
                    page.get_by_role("button", name="Generate tailored documents").click()
                    page.wait_for_function(
                        "() => document.body.innerText.includes('Resume.pdf')"
                        " || document.body.innerText.includes('Last generation error')",
                        timeout=60000,
                    )
                    body_text = page.locator("body").inner_text()
                    self.assertNotIn("Last generation error", body_text)
                    self.assertIn("Resume.pdf", body_text)
                    # Cancelling the custom confirmation modal preserves the approval gate.
                    page.get_by_role("button", name="Approve tailored resume").click()
                    _cancel_modal(page)
                    self.assertTrue(page.get_by_role("button", name="Approve tailored resume").count() == 1)
                    page.get_by_role("button", name="Approve tailored resume").click()
                    _accept_modal(page)
                    page.wait_for_selector("text=Approved for this application", timeout=15000)

                    # Restricted question requires per-application confirmation.
                    page.locator("input[aria-label='New application question']").fill(
                        "Do you require visa sponsorship?"
                    )
                    page.get_by_role("button", name="Check Answer Bank").click()
                    page.wait_for_timeout(800)
                    question_card = page.locator(
                        ".question-card", has_text="Do you require visa sponsorship?"
                    ).last
                    question_card.locator("textarea").fill("No")
                    question_card.get_by_role(
                        "button", name="Confirm for this application only"
                    ).click()
                    _accept_modal(page)
                    page.wait_for_selector("text=Confirmed for this application only.",
                                           timeout=15000)
                    page.get_by_role("button", name="Mark application questions reviewed").click()
                    _accept_modal(page)
                    page.wait_for_selector("text=Questions marked reviewed", timeout=15000)

                    # Explicit submission approval then explicit record-submission.
                    if page.get_by_role("button", name="Check submission readiness").count():
                        page.get_by_role("button", name="Check submission readiness").click()
                    page.wait_for_selector("text=Ready for explicit human approval", timeout=15000)
                    page.get_by_role(
                        "button", name="Approve submission (I will submit manually)"
                    ).click()
                    _accept_modal(page)
                    page.wait_for_selector("text=I submitted this application myself",
                                           timeout=15000)
                    page.locator("button", has_text="I submitted this application myself").click()
                    _accept_modal(page)
                    page.wait_for_selector("text=Application submitted by you", timeout=15000)

                    # My Applications shows merged tracker/workflow record and updates status.
                    page.get_by_role("button", name="My Applications", exact=True).click()
                    page.wait_for_selector(".application-card")
                    card = page.locator(".application-card").first
                    self.assertIn("Fixture Motors", card.inner_text())
                    self.assertIn("Submitted", card.inner_text())
                    card.locator("select[aria-label='Tracker status']").select_option("Interview")
                    card.locator("button", has_text="Update tracker").click()
                    page.wait_for_function(
                        "() => document.body.innerText.includes('Tracker: Interview')",
                        timeout=15000,
                    )

                    # My Resume distinguishes master vs tailored documents.
                    page.get_by_role("button", name="My Resume", exact=True).click()
                    page.wait_for_selector("text=Tailored resumes")
                    self.assertIn("Master — never overwritten", page.content())
                    self.assertIn("Resume.pdf", page.content())
                    self.assertGreater(page.locator("a", has_text="Preview").count(), 0)
                    self.assertGreater(page.locator("a", has_text="Download").count(), 0)

                    # Dashboard reflects real stored data.
                    page.get_by_role("button", name="Dashboard", exact=True).click()
                    page.wait_for_selector("text=Recent workflow activity")
                    self.assertIn("Items requiring your review", page.content())
                    self.assertEqual(errors, [])
                    browser.close()
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)
            self.assertEqual(master[0].read_bytes(), master_bytes)
            rows = tracker_service.list_applications(root)["applications"]
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["status"], "Interview")

    def test_submitted_workspace_locks_mutations_and_stale_legal_ui(self):
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            self.skipTest("playwright is not installed")
        with tempfile.TemporaryDirectory() as temp_dir:
            root, key = _seeded_profile(temp_dir)
            selected = wf.select_opportunity(root, key)
            self.assertTrue(selected["ok"], selected)
            folder = Path(selected["folder"])
            (folder / "tailoring.json").write_text(json.dumps({
                "summary": "ADAS validation engineer with Python, CANoe and HIL testing.",
                "skills": [["Tools", "Python, CANoe"]],
                "project_order": [],
                "cover_paras": ["Fixture cover letter based on verified experience."],
                "cover_company": "Fixture Motors",
                "cover_addr": "Detroit, MI",
            }), encoding="utf-8")

            def builder(folder_arg, root_arg):
                folder_arg = Path(folder_arg)
                resume = folder_arg / "Fixture_User_Resume.pdf"
                cover = folder_arg / "Fixture_User_CoverLetter.pdf"
                resume.write_bytes(b"%PDF-browser-resume")
                cover.write_bytes(b"%PDF-browser-cover")
                return {"ok": True, "generated_files": [str(resume), str(cover)]}

            self.assertTrue(wf.prepare_resume(root, key, builder=builder)["ok"])
            self.assertTrue(wf.approve_resume(root, key, approve=True)["ok"])
            self.assertTrue(wf.mark_questions_reviewed(root, key, confirm=True)["ok"])
            self.assertTrue(wf.approve_submission(root, key, approve=True)["ok"])
            self.assertTrue(wf.record_submission(root, key, confirm=True)["ok"])
            before_pdfs = {path.name: path.read_bytes() for path in folder.glob("*.pdf")}

            state = wf.load_workflow_state(root)
            other_key = next(order_key for order_key in state["order"]
                             if order_key != key)
            attached = wf.attach_job_description(root, other_key, jd_text=STRONG_JD)
            self.assertTrue(attached["ok"], attached)
            state = wf.load_workflow_state(root)
            other = state["opportunities"][other_key]
            other["match"].setdefault("constraint_evaluations", []).append({
                "category": "work_authorization",
                "section": "required",
                "requirement": "Authorized to work in the US without sponsorship",
                "status": "needs_confirmation",
                "reason": "profile does not declare work authorization",
            })
            other["legal_confirmations"] = {
                "work_authorization": {
                    "confirmed": True,
                    "at": "2020-01-01T00:00:00+00:00",
                    "note": "old confirmation",
                    "jd_fingerprint": "stale-fingerprint",
                }
            }
            wf.save_workflow_state(state, root)

            server = ui_server.create_server(root=root, port=0)
            port = server.server_address[1]
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with sync_playwright() as playwright:
                    try:
                        browser = playwright.chromium.launch(headless=True)
                    except Exception:
                        self.skipTest("Chromium is not available for browser smoke test")
                    page = browser.new_page()
                    errors = []
                    page.on("pageerror", lambda error: errors.append(str(error)))
                    page.on("console", lambda message: errors.append(message.text)
                            if message.type == "error" else None)
                    page.set_default_timeout(20000)
                    page.goto(f"http://127.0.0.1:{port}/", wait_until="networkidle")
                    page.wait_for_selector("text=Discovered opportunities")
                    page.get_by_role("button", name="Find Jobs", exact=True).click()
                    page.wait_for_selector("text=ADAS Test Engineer")
                    page.locator(".opportunity-card", has_text="ADAS Test Engineer") \
                        .first.get_by_role("button", name="Open opportunity").click()
                    page.wait_for_selector("text=Match analysis")
                    self.assertIn(
                        "Previous confirmation was invalidated because the job description changed.",
                        page.content(),
                    )
                    confirm_button = page.get_by_role(
                        "button", name="Confirm for this application"
                    )
                    self.assertEqual(confirm_button.count(), 1)
                    confirm_button.click()
                    _accept_modal(page)
                    page.wait_for_function(
                        "() => !document.body.innerText.includes("
                        "'Previous confirmation was invalidated')",
                        timeout=15000,
                    )
                    state = wf.load_workflow_state(root)
                    legal = state["opportunities"][other_key]["legal_confirmations"][
                        "work_authorization"
                    ]
                    self.assertEqual(
                        legal["jd_fingerprint"],
                        state["opportunities"][other_key]["jd_meta"]["fingerprint"],
                    )
                    self.assertNotEqual(legal["jd_fingerprint"], "stale-fingerprint")

                    page.get_by_role("button", name="Back to opportunities").click()
                    page.wait_for_selector("text=Run job discovery")
                    page.locator(".opportunity-card", has_text="ADAS Validation Engineer") \
                        .first.get_by_role("button", name="Open opportunity").click()
                    page.wait_for_selector("text=Opportunity workspace")
                    page.wait_for_selector("text=Match analysis")
                    content = page.content()
                    self.assertIn("This application is already submitted", content)
                    self.assertIn("Submitted by user", content)
                    for hidden in (
                        "Generate tailored documents",
                        "Approve tailored resume",
                        "Return to editing",
                        "Check Answer Bank",
                        "Mark application questions reviewed",
                        "Approve submission (I will submit manually)",
                        "Save to job workspace",
                    ):
                        self.assertEqual(
                            page.get_by_role("button", name=hidden).count(), 0, hidden
                        )
                    self.assertEqual(errors, [])
                    browser.close()
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)
            self.assertEqual(
                {path.name: path.read_bytes() for path in folder.glob("*.pdf")},
                before_pdfs,
            )

    def test_unsupported_scan_message_is_not_reported_as_no_postings(self):
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            self.skipTest("playwright is not installed")
        with tempfile.TemporaryDirectory() as temp_dir:
            root, _key = _seeded_profile(temp_dir)
            (root / "career" / "preferences" / "companies.md").write_text(
                COMPANIES_MD.replace(
                    "Fixture Motors | Automotive | https://example.com/jobs | Workday",
                    "Honda | Automotive | https://example.com/jobs | Direct",
                ),
                encoding="utf-8",
            )
            server = ui_server.create_server(root=root, port=0)
            port = server.server_address[1]
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with sync_playwright() as playwright:
                    try:
                        browser = playwright.chromium.launch(headless=True)
                    except Exception:
                        self.skipTest("Chromium is not available for browser smoke test")
                    page = browser.new_page()
                    errors = []
                    page.on("pageerror", lambda error: errors.append(str(error)))
                    page.on("console", lambda message: errors.append(message.text)
                            if message.type == "error" else None)
                    page.set_default_timeout(20000)
                    page.goto(f"http://127.0.0.1:{port}/", wait_until="networkidle")
                    page.wait_for_selector("text=Discovered opportunities")
                    page.get_by_role("button", name="Find Jobs", exact=True).click()
                    page.wait_for_selector("text=Run job discovery")
                    page.get_by_role("button", name="Run job discovery").click()
                    page.wait_for_selector(
                        "text=No automated scanner adapters for the approved companies",
                        timeout=15000,
                    )
                    self.assertIn("unsupported", page.content())
                    self.assertNotIn("Discovery finished with no postings", page.content())
                    self.assertEqual(errors, [])
                    browser.close()
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)

    def test_answer_bank_preferences_and_profile_forms_in_browser(self):
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            self.skipTest("playwright is not installed")
        with tempfile.TemporaryDirectory() as temp_dir:
            root, _key = _seeded_profile(temp_dir)
            server = ui_server.create_server(root=root, port=0)
            port = server.server_address[1]
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with sync_playwright() as playwright:
                    try:
                        browser = playwright.chromium.launch(headless=True)
                    except Exception:
                        self.skipTest("Chromium is not available for browser smoke test")
                    page = browser.new_page()
                    errors = []
                    page.on("pageerror", lambda error: errors.append(str(error)))
                    page.on("console", lambda message: errors.append(message.text)
                            if message.type == "error" else None)
                    page.set_default_timeout(15000)
                    page.goto(f"http://127.0.0.1:{port}/", wait_until="networkidle")
                    page.wait_for_selector("text=Discovered opportunities")

                    # Keyboard activation of navigation buttons works.
                    page.get_by_role("button", name="Find Jobs", exact=True).focus()
                    page.keyboard.press("Enter")
                    page.wait_for_selector("text=Run job discovery")
                    page.get_by_role("button", name="Dashboard", exact=True).focus()
                    page.keyboard.press("Enter")
                    page.wait_for_selector("text=Discovered opportunities")

                    # Answer Bank: main page uses canonical questionnaire + legacy unlinked
                    # answers; edit resets approval, approve/revoke, cancel/accept delete.
                    page.get_by_role("button", name="Answer Bank", exact=True).click()
                    page.wait_for_selector("text=Questionnaire progress")
                    page.wait_for_selector("#legacy-answer-bank")
                    page.wait_for_selector("text=What is your preferred office snack?")
                    self.assertTrue(page.get_by_label("Question", exact=True).count() >= 1)
                    card = page.locator(".answer-item", has_text="What is your preferred office snack?").first
                    card.get_by_role("button", name="Edit", exact=True).click()
                    card = page.locator(".answer-item", has_text="What is your preferred office snack?").first
                    card.locator("textarea[aria-label='Edit answer']").fill("Pretzels and fruit")
                    card.get_by_role("button", name="Save changes").click()
                    page.wait_for_function(
                        "() => document.body.innerText.includes('Pretzels and fruit')"
                        " && document.body.innerText.includes('needs review')",
                        timeout=10000,
                    )
                    card = page.locator(".answer-item", has_text="What is your preferred office snack?").first
                    card.get_by_role("button", name="Approve", exact=True).click()
                    page.locator(
                        "#legacy-answer-bank .answer-item.answer-status-approved",
                        has_text="What is your preferred office snack?",
                    ).wait_for()
                    card = page.locator(".answer-item", has_text="What is your preferred office snack?").first
                    card.get_by_role("button", name="Revoke approval").click()
                    page.locator(
                        "#legacy-answer-bank .answer-item.answer-status-needs_review",
                        has_text="What is your preferred office snack?",
                    ).wait_for()
                    card = page.locator(".answer-item", has_text="What is your preferred office snack?").first
                    card.get_by_role("button", name="Delete", exact=True).click()
                    _cancel_modal(page)
                    self.assertEqual(page.locator(".answer-item", has_text="What is your preferred office snack?").count(), 1)
                    card = page.locator(".answer-item", has_text="What is your preferred office snack?").first
                    card.get_by_role("button", name="Delete", exact=True).click()
                    _accept_modal(page)
                    page.wait_for_function(
                        "() => !document.body.innerText.includes('What is your preferred office snack?')",
                        timeout=10000,
                    )

                    # Preferences: grouped form save and discard reset.
                    page.get_by_role("button", name="Job Preferences", exact=True).click()
                    page.wait_for_selector("text=Target job titles")
                    title_field = page.locator("[data-pref-key='target_titles']")
                    title_field.fill("ADAS Validation Engineer")
                    page.get_by_role("button", name="Save preferences").click()
                    page.wait_for_selector("text=Preferences saved and validated.")
                    self.assertEqual(page.locator("[data-pref-key='target_titles']").input_value(),
                                     "ADAS Validation Engineer")
                    self.assertTrue(page.get_by_role("button", name="Discard changes").count() == 1)

                    # Profile Settings: structured experience editor (no JSON textarea) + discard.
                    page.get_by_role("button", name="Profile Settings", exact=True).click()
                    page.wait_for_selector("text=Work authorization")
                    self.assertNotIn("JSON array", page.content())
                    role_title = page.locator("input[aria-label='Role 1 job title']")
                    self.assertTrue(role_title.count() == 1)
                    self.assertEqual(page.get_by_label("Work authorization status").count(), 1)
                    role_title.fill("Senior ADAS Validation Engineer")
                    page.get_by_role("button", name="Save profile").click()
                    page.wait_for_function(
                        "() => { const el = document.querySelector(\"input[aria-label='Role 1 job title']\");"
                        " return el && el.value === 'Senior ADAS Validation Engineer'; }",
                        timeout=10000,
                    )
                    self.assertTrue(page.get_by_role("button", name="Discard changes").count() == 1)
                    self.assertEqual(errors, [])
                    browser.close()
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)


if __name__ == "__main__":
    unittest.main()
