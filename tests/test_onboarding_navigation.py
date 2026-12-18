"""Focused regression tests for onboarding free navigation and safe resume replacement."""
from __future__ import annotations

import base64
import copy
import hashlib
import json
import sys
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from unittest import mock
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
    preferences_service as prefs,
    profile_service,
    resume_service,
    ui_api_service,
)

RESUME_A_LINES = [
    "Alpha User",
    "alpha@example.com | 555-010-0101 | Detroit, MI",
    "SKILLS",
    "AlphaSkill, Python",
    "EXPERIENCE",
    "Alpha Validation Engineer",
    "Alpha Motors | Jan 2020 - Present",
    "Built alpha validation tests and requirements reviews",
    "EDUCATION",
    "B.S. Alpha Engineering, Alpha University, 2019",
    "PROJECTS",
    "Alpha test rig",
    "CERTIFICATIONS",
    "Alpha Safety Certificate",
]

RESUME_B_LINES = [
    "Beta User",
    "beta@example.com | 555-010-0202 | Austin, TX",
    "SKILLS",
    "BetaSkill, CANoe",
    "EXPERIENCE",
    "Beta Systems Engineer",
    "Beta Motors | Feb 2021 - Present",
    "Built beta validation tests and defect analysis",
    "EDUCATION",
    "B.S. Beta Engineering, Beta University, 2020",
    "PROJECTS",
    "Beta test rig",
    "CERTIFICATIONS",
    "Beta Safety Certificate",
]

RESUME_C_LINES = [
    "Gamma User",
    "gamma@example.com | 555-010-0303 | Chicago, IL",
    "SKILLS",
    "GammaSkill, HIL",
    "EXPERIENCE",
    "Gamma Test Engineer",
    "Gamma Motors | Mar 2022 - Present",
    "Built gamma validation tests",
    "EDUCATION",
    "B.S. Gamma Engineering, Gamma University, 2021",
]


def docx_bytes(lines: list[str]) -> bytes:
    paragraphs = "".join(
        f"<w:p><w:r><w:t>{escape(line)}</w:t></w:r></w:p>" for line in lines
    )
    document = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{paragraphs}</w:body></w:document>"
    )
    import io

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("word/document.xml", document)
    return buffer.getvalue()


def upload_payload(filename: str, content: bytes) -> dict:
    return {
        "filename": filename,
        "content": base64.b64encode(content).decode("ascii"),
    }


def call(root, method: str, path: str, payload=None, **kwargs):
    return ui_api_service.dispatch(method, path, payload, root=root, **kwargs)


def assert_ok(result):
    status, payload = result
    assert status == 200 and payload.get("ok") is not False, (status, payload)
    return payload


def seed_profile(root: Path, *, with_identity: bool = True) -> None:
    assert profile_service.initialize_profile(root)["ok"]
    profile = profile_service.read_profile(root)["profile"]
    if with_identity:
        profile["identity"] = {
            "legal_name": "Existing Profile",
            "email": "existing@example.com",
            "phone": "555-010-0000",
        }
    profile["work_authorization"] = {"status": "explicit-existing-auth"}
    saved = profile_service.save_profile(profile, root)
    assert saved["ok"], saved


def seed_answers_and_preferences(root: Path) -> None:
    assert banks.initialize(root=root)["ok"]
    assert banks.add_question("Willing to relocate?", "Yes", root=root)["ok"]
    assert banks.approve_answer("Willing to relocate?", root=root)["ok"]
    assert banks.add_question("Do you require visa sponsorship?", "No", root=root)["ok"]
    assert prefs.update_preferences(
        {"target_titles": ["ADAS Validation Engineer"], "locations": ["Detroit, MI"]},
        root=root,
    )["ok"]


class PendingResumeReplacementTests(unittest.TestCase):
    def test_pending_replacement_replaces_extraction_and_preserves_other_data(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "profile"
            seed_profile(root)
            seed_answers_and_preferences(root)
            profile_before = profile_paths.profile_json(root).read_bytes()
            answers_before = profile_paths.answers_path(root).read_bytes()

            raw_a = docx_bytes(RESUME_A_LINES)
            raw_b = docx_bytes(RESUME_B_LINES)
            uploaded_a = assert_ok(call(
                root, "POST", "/api/resume/upload",
                upload_payload("alpha.docx", raw_a),
            ))
            self.assertFalse(uploaded_a["replaced_pending"])
            self.assertEqual(uploaded_a["extracted"]["identity"]["legal_name"], "Alpha User")
            self.assertIn("AlphaSkill", uploaded_a["extracted"]["skills"])
            review_a = assert_ok(call(root, "GET", "/api/resume/review"))
            self.assertEqual(review_a["artifact"]["source_resume"]["filename"], "alpha.docx")
            edited = copy.deepcopy(review_a["extracted"])
            edited["identity"]["legal_name"] = "Alpha Edited Draft"
            edited["skills"] = ["AlphaSkill"]
            assert_ok(call(root, "PUT", "/api/resume/review", {"extracted": edited}))

            uploaded_b = assert_ok(call(
                root, "POST", "/api/resume/upload",
                upload_payload("beta.docx", raw_b),
            ))
            self.assertTrue(uploaded_b["replaced_pending"])
            self.assertFalse(uploaded_b["master_resume_created"])
            self.assertEqual(uploaded_b["extracted"]["identity"]["legal_name"], "Beta User")
            self.assertEqual(uploaded_b["extracted"]["identity"]["email"], "beta@example.com")
            self.assertIn("BetaSkill", uploaded_b["extracted"]["skills"])
            self.assertNotIn("AlphaSkill", uploaded_b["extracted"]["skills"])
            self.assertEqual(uploaded_b["resume"]["master_resume_names"], ["beta.docx"])
            self.assertTrue(uploaded_b["resume"]["unconfirmed_review"])
            self.assertTrue(uploaded_b["resume"]["can_replace_pending_resume"])

            resume_dir = profile_paths.resume_dir(root)
            self.assertFalse((resume_dir / "alpha.docx").exists())
            self.assertEqual((resume_dir / "beta.docx").read_bytes(), raw_b)
            self.assertEqual(resume_service.list_master_resumes(root),
                             [resume_dir / "beta.docx"])

            review_b = assert_ok(call(root, "GET", "/api/resume/review"))
            artifact = review_b["artifact"]
            self.assertEqual(artifact["source_resume"]["filename"], "beta.docx")
            self.assertEqual(
                artifact["source_resume"]["sha256"],
                hashlib.sha256(raw_b).hexdigest(),
            )
            self.assertFalse(artifact["confirmed"])
            self.assertEqual(artifact["extracted"]["identity"]["legal_name"], "Beta User")
            self.assertNotIn("Alpha Edited Draft", json.dumps(review_b))
            self.assertNotIn("AlphaSkill", json.dumps(review_b))

            # Unrelated profile data, approved/restricted Answer Bank entries, and preferences
            # remain intact while the review stays explicitly unconfirmed.
            self.assertEqual(profile_paths.profile_json(root).read_bytes(), profile_before)
            self.assertEqual(profile_paths.answers_path(root).read_bytes(), answers_before)
            answers = assert_ok(call(root, "GET", "/api/answers"))["answers"]
            by_question = {entry["question"]: entry["status"] for entry in answers}
            self.assertEqual(by_question["Willing to relocate?"], "approved")
            self.assertEqual(by_question["Do you require visa sponsorship?"], "restricted")
            saved_prefs = assert_ok(call(root, "GET", "/api/preferences"))["preferences"]
            self.assertEqual(saved_prefs["target_titles"], ["ADAS Validation Engineer"])
            self.assertEqual(saved_prefs["locations"], ["Detroit, MI"])
            startup = assert_ok(call(root, "GET", "/api/startup"))
            self.assertEqual(startup["screen"], "onboarding")
            self.assertEqual(startup["step"], "review")
            self.assertEqual(startup["resume_status"]["review_filename"], "beta.docx")
            self.assertEqual(startup["resume_status"]["master_resume_names"], ["beta.docx"])
            self.assertFalse(startup["resume_status"]["review_confirmed"])
            # No temporary staging/backup files are left behind.
            leftovers = [path.name for path in resume_dir.iterdir()
                         if path.name.endswith(".tmp")]
            self.assertEqual(leftovers, [])

    def test_same_filename_pending_replacement_updates_bytes_and_extraction(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "profile"
            seed_profile(root)
            raw_a = docx_bytes(RESUME_A_LINES)
            raw_b = docx_bytes(RESUME_B_LINES)
            assert_ok(call(root, "POST", "/api/resume/upload",
                           upload_payload("resume.docx", raw_a)))
            replaced = assert_ok(call(root, "POST", "/api/resume/upload",
                                      upload_payload("resume.docx", raw_b)))
            self.assertTrue(replaced["replaced_pending"])
            master = profile_paths.resume_dir(root) / "resume.docx"
            self.assertEqual(master.read_bytes(), raw_b)
            review = assert_ok(call(root, "GET", "/api/resume/review"))
            self.assertEqual(review["artifact"]["source_resume"]["filename"], "resume.docx")
            self.assertEqual(review["artifact"]["extracted"]["identity"]["legal_name"],
                             "Beta User")
            self.assertNotIn("AlphaSkill", json.dumps(review))

    def test_failed_invalid_and_aborted_replacement_preserves_previous_state(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "profile"
            seed_profile(root)
            raw_a = docx_bytes(RESUME_A_LINES)
            assert_ok(call(root, "POST", "/api/resume/upload",
                           upload_payload("alpha.docx", raw_a)))
            master = profile_paths.resume_dir(root) / "alpha.docx"
            artifact_path = profile_paths.resume_review_artifact(root)
            artifact_before = artifact_path.read_bytes()
            review_before = assert_ok(call(root, "GET", "/api/resume/review"))

            # Invalid upload types and unreadable parsing failures are rejected without changes.
            invalid_attempts = [
                ("bad.exe", b"not-a-resume", 400),
                ("corrupt.docx", b"not-a-zip-document", 400),
                ("empty.docx", b"", 400),
            ]
            for filename, content, expected_status in invalid_attempts:
                status, response = call(
                    root, "POST", "/api/resume/upload",
                    upload_payload(filename, content),
                )
                self.assertEqual(status, expected_status, (filename, response))
                self.assertFalse(response["ok"])
                self.assertEqual(master.read_bytes(), raw_a)
                self.assertEqual(artifact_path.read_bytes(), artifact_before)
                self.assertEqual(resume_service.list_master_resumes(root), [master])
                self.assertFalse((profile_paths.resume_dir(root) / filename).exists())
            self.assertEqual(assert_ok(call(root, "GET", "/api/resume/review")),
                             review_before)

            # Simulated artifact write failure rolls back the staged master file swap.
            source_b = Path(temp_dir) / "beta.docx"
            source_b.write_bytes(docx_bytes(RESUME_B_LINES))
            with mock.patch.object(
                resume_service.storage, "write_json",
                side_effect=OSError("simulated artifact write failure"),
            ):
                failed = resume_service.create_review_artifact(source_b, root)
            self.assertFalse(failed["ok"])
            self.assertIn("previous resume preserved", failed["error"])
            self.assertEqual(master.read_bytes(), raw_a)
            self.assertFalse((profile_paths.resume_dir(root) / "beta.docx").exists())
            self.assertEqual(artifact_path.read_bytes(), artifact_before)
            self.assertEqual(assert_ok(call(root, "GET", "/api/resume/review")),
                             review_before)
            leftovers = [path.name for path in profile_paths.resume_dir(root).iterdir()
                         if path.name.endswith(".tmp")]
            self.assertEqual(leftovers, [])

            # A successful replacement after the failure still works.
            recovered = assert_ok(call(root, "POST", "/api/resume/upload",
                                       upload_payload("beta.docx", source_b.read_bytes())))
            self.assertTrue(recovered["replaced_pending"])
            self.assertEqual((profile_paths.resume_dir(root) / "beta.docx").read_bytes(),
                             source_b.read_bytes())
            self.assertFalse(master.exists())

    def test_confirmed_master_resume_is_never_overwritten(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "profile"
            seed_profile(root)
            raw_a = docx_bytes(RESUME_A_LINES)
            assert_ok(call(root, "POST", "/api/resume/upload",
                           upload_payload("alpha.docx", raw_a)))
            review = assert_ok(call(root, "GET", "/api/resume/review"))
            draft = copy.deepcopy(review["extracted"])
            assert_ok(call(root, "PUT", "/api/resume/review", {"extracted": draft}))
            confirmed = assert_ok(call(root, "POST", "/api/resume/confirm", {"approve": True}))
            self.assertTrue(confirmed["confirmed"])
            master = profile_paths.resume_dir(root) / "alpha.docx"
            master_bytes = master.read_bytes()
            artifact_path = profile_paths.resume_review_artifact(root)
            artifact_before = artifact_path.read_bytes()
            profile_before = profile_paths.profile_json(root).read_bytes()
            startup = assert_ok(call(root, "GET", "/api/startup"))
            self.assertTrue(startup["resume_status"]["review_confirmed"])
            self.assertFalse(startup["resume_status"]["can_replace_pending_resume"])

            status, response = call(
                root, "POST", "/api/resume/upload",
                upload_payload("gamma.docx", docx_bytes(RESUME_C_LINES)),
            )
            self.assertEqual(status, 409, response)
            self.assertFalse(response["ok"])
            self.assertIn("confirmed", response["error"].lower())
            self.assertIn("preserved", response["error"].lower())
            self.assertIn("separate explicit replacement", response["error"].lower())
            self.assertEqual(master.read_bytes(), master_bytes)
            self.assertFalse((profile_paths.resume_dir(root) / "gamma.docx").exists())
            self.assertEqual(artifact_path.read_bytes(), artifact_before)
            self.assertEqual(profile_paths.profile_json(root).read_bytes(), profile_before)

            direct_source = Path(temp_dir) / "gamma.docx"
            direct_source.write_bytes(docx_bytes(RESUME_C_LINES))
            direct = resume_service.create_review_artifact(direct_source, root)
            self.assertFalse(direct["ok"])
            self.assertTrue(direct.get("confirmed"))
            self.assertEqual(master.read_bytes(), master_bytes)
            self.assertEqual(artifact_path.read_bytes(), artifact_before)
            self.assertFalse((profile_paths.resume_dir(root) / "gamma.docx").exists())


STEP_MARKERS = {
    "welcome": "Welcome to Job Agent",
    "resume": "Add your master resume",
    "review": "Review extracted information",
    "profile": "Complete your profile",
    "answers": "Questionnaire progress",
    "preferences": "Target job titles",
    "readiness": "Profile readiness",
}
STEP_ORDER = list(STEP_MARKERS)
STEP_LABELS = {
    "welcome": "Welcome",
    "resume": "Resume",
    "review": "Review",
    "profile": "Profile",
    "answers": "Answer Bank",
    "preferences": "Preferences",
    "readiness": "Readiness",
}
ALLOWED_STATUSES = {"Not started", "In progress", "Needs review", "Completed", "Invalid"}


def assert_navigator_numbering(testcase, page, current_step: str):
    expected_numbers = [str(index) for index in range(1, len(STEP_ORDER) + 1)]
    numbers = [text.strip() for text in page.locator(".step-number").all_inner_texts()]
    testcase.assertEqual(numbers, expected_numbers)
    testcase.assertEqual(page.locator(".step-number").count(), len(STEP_ORDER))
    for number in numbers:
        testcase.assertRegex(number, r"^[1-7]$")
    for card_text in page.locator(".step").all_inner_texts():
        testcase.assertNotIn("NaN", card_text)
        testcase.assertNotIn("undefined", card_text)
        testcase.assertNotIn("null", card_text)
    current_number = STEP_ORDER.index(current_step) + 1
    heading = page.locator(".onboarding-progress-head .eyebrow").text_content()
    testcase.assertEqual(
        heading.strip().casefold(),
        f"step {current_number} of {len(STEP_ORDER)}: {STEP_LABELS[current_step]}".casefold(),
    )
    current_link = page.locator(
        f"a[data-onboarding-step='{current_step}']"
    )
    testcase.assertEqual(current_link.get_attribute("aria-current"), "step")
    testcase.assertEqual(current_link.get_attribute("data-step-number"), str(current_number))
    testcase.assertEqual(page.locator(".step-current").count(), 1)
    current_item = page.locator(
        f"[data-onboarding-step-item='{current_step}']"
    )
    testcase.assertIn("step-current", current_item.get_attribute("class") or "")
    testcase.assertEqual(current_item.get_attribute("data-step-number"), str(current_number))
    for step in STEP_ORDER:
        number = STEP_ORDER.index(step) + 1
        item = page.locator(f"[data-onboarding-step-item='{step}']")
        testcase.assertEqual(item.get_attribute("data-step-number"), str(number))
        testcase.assertEqual(
            item.locator(".step-number").inner_text().strip(), str(number)
        )
        testcase.assertEqual(
            item.locator(".step-link").get_attribute("href"),
            f"#/onboarding/{step}",
        )


def _partial_profile(temp_dir: str) -> Path:
    root = Path(temp_dir) / "profile"
    seed_profile(root)
    banks.initialize(root=root)
    banks.add_question("Willing to relocate?", "Yes", root=root)
    banks.approve_answer("Willing to relocate?", root=root)
    banks.add_question("Do you require visa sponsorship?", "No", root=root)
    prefs.update_preferences(
        {"target_titles": ["ADAS Validation Engineer"], "locations": ["Detroit, MI"]},
        root=root,
    )
    source = Path(temp_dir) / "alpha.docx"
    source.write_bytes(docx_bytes(RESUME_A_LINES))
    created = resume_service.create_review_artifact(source, root)
    assert created["ok"], created
    return root


class OnboardingBrowserTests(unittest.TestCase):
    def _browser(self, playwright):
        try:
            return playwright.chromium.launch(headless=True)
        except Exception:
            self.skipTest("Chromium is not available for browser navigation tests")

    def test_direct_navigation_between_every_onboarding_step(self):
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            self.skipTest("playwright is not installed")
        with tempfile.TemporaryDirectory() as temp_dir:
            root = _partial_profile(temp_dir)
            profile_before = profile_paths.profile_json(root).read_bytes()
            artifact_before = profile_paths.resume_review_artifact(root).read_bytes()
            answers_before = profile_paths.answers_path(root).read_bytes()
            master = resume_service.list_master_resumes(root)[0]
            master_before = master.read_bytes()
            server = ui_server.create_server(root=root, port=0)
            port = server.server_address[1]
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with sync_playwright() as playwright:
                    browser = self._browser(playwright)
                    page = browser.new_page()
                    errors = []
                    page.on("pageerror", lambda error: errors.append(str(error)))
                    page.set_default_timeout(15000)
                    page.goto(f"http://127.0.0.1:{port}/", wait_until="networkidle")
                    page.wait_for_selector(f"text={STEP_MARKERS['review']}")

                    transitions = 0
                    for source_step in STEP_ORDER:
                        page.locator(
                            f"a[data-onboarding-step='{source_step}']"
                        ).click()
                        page.wait_for_selector(f"text={STEP_MARKERS[source_step]}")
                        self.assertEqual(page.url, f"http://127.0.0.1:{port}/"
                                                   f"#/onboarding/{source_step}")
                        assert_navigator_numbering(self, page, source_step)
                        for target_step in STEP_ORDER:
                            if target_step == source_step:
                                continue
                            page.locator(
                                f"a[data-onboarding-step='{target_step}']"
                            ).click()
                            page.wait_for_selector(f"text={STEP_MARKERS[target_step]}")
                            transitions += 1
                            self.assertEqual(
                                page.url,
                                f"http://127.0.0.1:{port}/#/onboarding/{target_step}",
                            )
                            assert_navigator_numbering(self, page, target_step)
                            self.assertEqual(
                                page.locator(".step-current").count(), 1)
                            self.assertEqual(page.locator("a[data-onboarding-step]").count(),
                                             len(STEP_ORDER))
                            statuses = [
                                text.strip()
                                for text in page.locator(".step-status").all_inner_texts()
                            ]
                            self.assertEqual(len(statuses), len(STEP_ORDER))
                            self.assertTrue(set(statuses).issubset(ALLOWED_STATUSES),
                                            statuses)
                    self.assertEqual(transitions, len(STEP_ORDER) * (len(STEP_ORDER) - 1))

                    # Navigation alone never confirms, approves, or mutates stored data.
                    self.assertEqual(profile_paths.profile_json(root).read_bytes(),
                                     profile_before)
                    self.assertEqual(profile_paths.resume_review_artifact(root).read_bytes(),
                                     artifact_before)
                    self.assertEqual(profile_paths.answers_path(root).read_bytes(),
                                     answers_before)
                    self.assertEqual(master.read_bytes(), master_before)
                    review = assert_ok(call(root, "GET", "/api/resume/review"))
                    self.assertFalse(review["artifact"]["confirmed"])
                    self.assertEqual(errors, [])
                    browser.close()
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)

    def test_step_navigation_preserves_drafts_and_saved_data(self):
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            self.skipTest("playwright is not installed")
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "profile"
            assert profile_service.initialize_profile(root)["ok"]
            server = ui_server.create_server(root=root, port=0)
            port = server.server_address[1]
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with sync_playwright() as playwright:
                    browser = self._browser(playwright)
                    page = browser.new_page()
                    errors = []
                    page.on("pageerror", lambda error: errors.append(str(error)))
                    page.set_default_timeout(15000)
                    page.goto(f"http://127.0.0.1:{port}/", wait_until="networkidle")
                    page.wait_for_selector("text=Add your master resume")

                    # Profile: unsaved edits survive step navigation; discard resets to saved.
                    page.locator("a[data-onboarding-step='profile']").click()
                    page.wait_for_selector("text=Complete your profile")
                    name_input = page.locator("input[aria-label='Full legal name']")
                    email_input = page.locator("input[aria-label='Email']")
                    phone_input = page.locator("input[aria-label='Phone']")
                    name_input.fill("Unsaved Draft Name")
                    page.locator("a[data-onboarding-step='answers']").click()
                    page.wait_for_selector("text=Questionnaire progress")
                    self.assertEqual(assert_ok(call(root, "GET", "/api/profile"))["profile"]
                                     ["identity"].get("legal_name", ""), "")
                    page.locator("a[data-onboarding-step='profile']").click()
                    page.wait_for_selector("text=Complete your profile")
                    self.assertEqual(
                        page.locator("input[aria-label='Full legal name']").input_value(),
                        "Unsaved Draft Name",
                    )
                    page.get_by_role("button", name="Discard changes").click()
                    page.wait_for_selector("text=Complete your profile")
                    page.wait_for_function(
                        "() => document.querySelector(\"input[aria-label='Full legal name']\")"
                        ".value === ''"
                    )
                    page.locator("input[aria-label='Full legal name']").fill("Persisted Name")
                    page.locator("input[aria-label='Email']").fill("fixture@example.com")
                    page.locator("input[aria-label='Phone']").fill("555-010-0100")
                    page.get_by_role("button", name="Save profile").click()
                    page.wait_for_selector("text=Questionnaire progress")
                    page.locator("a[data-onboarding-step='profile']").click()
                    page.wait_for_selector("text=Complete your profile")
                    self.assertEqual(
                        page.locator("input[aria-label='Full legal name']").input_value(),
                        "Persisted Name",
                    )
                    self.assertEqual(
                        page.locator("input[aria-label='Email']").input_value(),
                        "fixture@example.com",
                    )

                    # Answer Bank: canonical statuses remain unchanged on navigation.
                    page.locator("a[data-onboarding-step='answers']").click()
                    page.wait_for_selector("text=Questionnaire progress")
                    preferred_card = page.locator("[data-question-id='personal.preferred_name']")
                    preferred_card.locator("input[type='text']").fill("Fixture Preferred")
                    preferred_card.get_by_role("button", name="Save", exact=True).click()
                    page.wait_for_selector(
                        "[data-question-id='personal.preferred_name']"
                        "[data-status='answered_needs_review']"
                    )
                    preferred_card = page.locator("[data-question-id='personal.preferred_name']")
                    preferred_card.get_by_role("button", name="Approve", exact=True).click()
                    page.wait_for_selector(
                        "[data-question-id='personal.preferred_name']"
                        "[data-status='answered_approved']"
                    )
                    restricted_card = page.locator(
                        "[data-question-id='work_authorization.legally_authorized']"
                    )
                    restricted_card.locator("input[type='radio'][value='true']").check()
                    restricted_card.get_by_role("button", name="Save", exact=True).click()
                    page.wait_for_selector("dialog.confirm-dialog[open]")
                    page.locator(
                        "dialog.confirm-dialog button.confirm-primary"
                    ).click()
                    page.wait_for_selector("dialog.confirm-dialog", state="detached")
                    page.wait_for_selector(
                        "[data-question-id='work_authorization.legally_authorized']"
                        "[data-status='requires_confirmation']"
                    )
                    page.locator("a[data-onboarding-step='preferences']").click()
                    page.wait_for_selector("text=Target job titles")
                    page.locator("a[data-onboarding-step='answers']").click()
                    page.wait_for_selector("text=Questionnaire progress")
                    page.wait_for_selector(
                        "[data-question-id='personal.preferred_name']"
                        "[data-status='answered_approved']"
                    )
                    self.assertEqual(
                        page.locator(
                            "[data-question-id='personal.preferred_name']"
                            "[data-status='answered_approved']"
                        ).count(),
                        1,
                    )
                    self.assertEqual(
                        page.locator(
                            "[data-question-id='work_authorization.legally_authorized']"
                            "[data-status='requires_confirmation']"
                        ).count(),
                        1,
                    )
                    listing = assert_ok(call(root, "GET", "/api/answers"))["answers"]
                    by_question = {item["question"]: item["status"] for item in listing}
                    self.assertEqual(
                        by_question["What name would you prefer to be called?"],
                        "approved",
                    )
                    self.assertEqual(
                        by_question[
                            "Are you legally authorized to work in the country where "
                            "this job is located?"
                        ],
                        "restricted",
                    )

                    # Unsaved questionnaire drafts survive step navigation without being saved.
                    preferred_card = page.locator("[data-question-id='personal.preferred_name']")
                    preferred_card.locator("input[type='text']").fill(
                        "Fixture unsaved draft answer"
                    )
                    page.locator("a[data-onboarding-step='preferences']").click()
                    page.wait_for_selector("text=Target job titles")
                    page.locator("a[data-onboarding-step='answers']").click()
                    page.wait_for_selector("text=Questionnaire progress")
                    edit_input = page.locator(
                        "[data-question-id='personal.preferred_name'] input[type='text']"
                    )
                    edit_input.wait_for()
                    self.assertEqual(
                        edit_input.input_value(), "Fixture unsaved draft answer"
                    )
                    self.assertEqual(
                        assert_ok(call(root, "GET", "/api/questionnaire/questions/"
                                       "personal.preferred_name"))["question"]
                        ["answer_status"],
                        "approved",
                    )
                    stored = {
                        item["question"]: item
                        for item in assert_ok(call(root, "GET", "/api/answers"))["answers"]
                    }
                    self.assertEqual(
                        stored["What name would you prefer to be called?"]["answer"],
                        "Fixture Preferred",
                    )
                    self.assertEqual(
                        stored["What name would you prefer to be called?"]["status"],
                        "approved",
                    )

                    # Preferences: unsaved edits survive navigation, save persists.
                    page.locator("a[data-onboarding-step='preferences']").click()
                    page.wait_for_selector("text=Target job titles")
                    titles = page.locator("textarea[aria-label='Target job titles (optional)']")
                    titles.fill("ADAS Validation Engineer")
                    page.locator("a[data-onboarding-step='answers']").click()
                    page.wait_for_selector("text=Questionnaire progress")
                    saved = assert_ok(call(root, "GET", "/api/preferences"))["preferences"]
                    self.assertNotIn("target_titles", saved)
                    page.locator("a[data-onboarding-step='preferences']").click()
                    page.wait_for_selector("text=Target job titles")
                    self.assertEqual(
                        page.locator(
                            "textarea[aria-label='Target job titles (optional)']"
                        ).input_value(),
                        "ADAS Validation Engineer",
                    )
                    page.get_by_role("button", name="Save preferences").click()
                    page.wait_for_selector("text=Preferences saved and validated.",
                                           timeout=10000)
                    page.locator("a[data-onboarding-step='readiness']").click()
                    page.wait_for_selector("text=Profile readiness")
                    page.locator("a[data-onboarding-step='preferences']").click()
                    page.wait_for_selector("text=Target job titles")
                    self.assertEqual(
                        page.locator(
                            "textarea[aria-label='Target job titles (optional)']"
                        ).input_value(),
                        "ADAS Validation Engineer",
                    )
                    self.assertEqual(errors, [])
                    browser.close()
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)

    def test_refresh_browser_history_direct_url_and_invalid_step_fallback(self):
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            self.skipTest("playwright is not installed")
        with tempfile.TemporaryDirectory() as temp_dir:
            root = _partial_profile(temp_dir)
            server = ui_server.create_server(root=root, port=0)
            port = server.server_address[1]
            base = f"http://127.0.0.1:{port}/"
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with sync_playwright() as playwright:
                    browser = self._browser(playwright)
                    page = browser.new_page()
                    errors = []
                    page.on("pageerror", lambda error: errors.append(str(error)))
                    page.set_default_timeout(15000)
                    page.goto(base, wait_until="networkidle")
                    page.wait_for_selector("text=Review extracted information")

                    for step in STEP_ORDER:
                        page.locator(f"a[data-onboarding-step='{step}']").click()
                        page.wait_for_selector(f"text={STEP_MARKERS[step]}")
                        assert_navigator_numbering(self, page, step)
                        page.reload(wait_until="networkidle")
                        page.wait_for_selector(f"text={STEP_MARKERS[step]}")
                        self.assertEqual(page.url, f"{base}#/onboarding/{step}")
                        assert_navigator_numbering(self, page, step)
                        self.assertEqual(page.locator(".step-current").count(), 1)

                    # Browser Back/Forward traverses onboarding steps and updates the URL.
                    page.goto(f"{base}#/onboarding/welcome", wait_until="networkidle")
                    page.wait_for_selector("text=Welcome to Job Agent")
                    assert_navigator_numbering(self, page, "welcome")
                    page.locator("a[data-onboarding-step='answers']").click()
                    page.wait_for_selector("text=Questionnaire progress")
                    page.locator("a[data-onboarding-step='preferences']").click()
                    page.wait_for_selector("text=Target job titles")
                    page.go_back()
                    page.wait_for_selector("text=Questionnaire progress")
                    self.assertEqual(page.url, f"{base}#/onboarding/answers")
                    assert_navigator_numbering(self, page, "answers")
                    page.go_back()
                    page.wait_for_selector("text=Welcome to Job Agent")
                    self.assertEqual(page.url, f"{base}#/onboarding/welcome")
                    assert_navigator_numbering(self, page, "welcome")
                    page.go_forward()
                    page.wait_for_selector("text=Questionnaire progress")
                    self.assertEqual(page.url, f"{base}#/onboarding/answers")
                    assert_navigator_numbering(self, page, "answers")
                    page.go_forward()
                    page.wait_for_selector("text=Target job titles")
                    self.assertEqual(page.url, f"{base}#/onboarding/preferences")
                    assert_navigator_numbering(self, page, "preferences")
                    page.reload(wait_until="networkidle")
                    page.wait_for_selector("text=Target job titles")
                    self.assertEqual(page.url, f"{base}#/onboarding/preferences")
                    assert_navigator_numbering(self, page, "preferences")

                    # Direct URL navigation to a valid step works after refresh.
                    page.goto(f"{base}#/onboarding/profile", wait_until="networkidle")
                    page.wait_for_selector("text=Complete your profile")
                    assert_navigator_numbering(self, page, "profile")
                    page.reload(wait_until="networkidle")
                    page.wait_for_selector("text=Complete your profile")
                    self.assertEqual(page.url, f"{base}#/onboarding/profile")
                    assert_navigator_numbering(self, page, "profile")

                    # Invalid step identifiers fall back safely to a valid onboarding step.
                    page.goto(f"{base}#/onboarding/not-a-real-step",
                              wait_until="networkidle")
                    page.wait_for_selector("text=Review extracted information")
                    self.assertEqual(page.url, f"{base}#/onboarding/review")
                    assert_navigator_numbering(self, page, "review")
                    page.evaluate("window.location.hash = '#/onboarding/another-bad-step'")
                    page.wait_for_function(
                        "() => window.location.hash === '#/onboarding/review'"
                    )
                    page.wait_for_selector("text=Review extracted information")
                    self.assertEqual(page.locator(".step-current").count(), 1)
                    assert_navigator_numbering(self, page, "review")
                    self.assertEqual(errors, [])
                    browser.close()
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)

    def test_navigator_visual_states_controls_and_responsive_layouts(self):
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            self.skipTest("playwright is not installed")
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "profile"
            seed_profile(root)
            source = Path(temp_dir) / "alpha.docx"
            source.write_bytes(docx_bytes(RESUME_A_LINES))
            created = resume_service.create_review_artifact(source, root)
            self.assertTrue(created["ok"], created)
            # A malformed Answer Bank exposes the Invalid visual state without breaking startup.
            profile_paths.answers_path(root).parent.mkdir(parents=True, exist_ok=True)
            profile_paths.answers_path(root).write_text("{not valid json", encoding="utf-8")
            server = ui_server.create_server(root=root, port=0)
            port = server.server_address[1]
            base = f"http://127.0.0.1:{port}/"
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with sync_playwright() as playwright:
                    browser = self._browser(playwright)
                    page = browser.new_page(viewport={"width": 1280, "height": 900})
                    errors = []
                    page.on("pageerror", lambda error: errors.append(str(error)))
                    page.set_default_timeout(15000)
                    page.goto(base, wait_until="networkidle")
                    page.wait_for_selector("text=Review extracted information")
                    assert_navigator_numbering(self, page, "review")

                    expected_statuses = {
                        "welcome": "Completed",
                        "resume": "In progress",
                        "review": "Needs review",
                        "profile": "Needs review",
                        "answers": "Invalid",
                        "preferences": "Not started",
                        "readiness": "Needs review",
                    }
                    actual_statuses = {
                        key: page.locator(
                            f"[data-onboarding-step-item='{key}']"
                        ).get_attribute("data-step-status")
                        for key in STEP_ORDER
                    }
                    self.assertEqual(actual_statuses, expected_statuses)
                    styles = page.evaluate("""() => {
                      const out = {};
                      document.querySelectorAll('[data-onboarding-step-item]').forEach((li) => {
                        const key = li.getAttribute('data-onboarding-step-item');
                        const cs = getComputedStyle(li);
                        const num = getComputedStyle(li.querySelector('.step-number'));
                        const status = getComputedStyle(li.querySelector('.step-status'));
                        out[key] = {
                          classes: Array.from(li.classList),
                          background: cs.backgroundColor,
                          border: cs.borderTopColor,
                          numberBackground: num.backgroundColor,
                          statusColor: status.color,
                        };
                      });
                      return out;
                    }""")
                    self.assertIn("step-done", styles["welcome"]["classes"])
                    self.assertNotIn("step-current", styles["welcome"]["classes"])
                    self.assertIn("step-current", styles["review"]["classes"])
                    self.assertIn("step-status-invalid", styles["answers"]["classes"])
                    self.assertIn("step-status-in-progress", styles["resume"]["classes"])
                    self.assertIn("step-status-not-started", styles["preferences"]["classes"])
                    self.assertIn("step-status-needs-review", styles["profile"]["classes"])
                    # Distinct semantic status colors and primary current-step emphasis.
                    status_colors = {styles[key]["statusColor"] for key in STEP_ORDER}
                    self.assertEqual(len(status_colors), 5)
                    self.assertNotEqual(styles["review"]["background"],
                                        styles["preferences"]["background"])
                    self.assertNotEqual(styles["review"]["border"],
                                        styles["preferences"]["border"])
                    self.assertNotEqual(styles["welcome"]["numberBackground"],
                                        styles["preferences"]["numberBackground"])
                    self.assertNotEqual(styles["answers"]["background"],
                                        styles["preferences"]["background"])
                    self.assertEqual(styles["review"]["statusColor"],
                                     styles["profile"]["statusColor"])

                    # Current invalid step keeps danger semantics and its numeric indicator.
                    page.locator("a[data-onboarding-step='answers']").click()
                    page.wait_for_selector("text=Questionnaire progress")
                    assert_navigator_numbering(self, page, "answers")
                    invalid_current = page.locator(
                        "[data-onboarding-step-item='answers']"
                    )
                    invalid_classes = invalid_current.get_attribute("class") or ""
                    self.assertIn("step-current", invalid_classes)
                    self.assertIn("step-status-invalid", invalid_classes)
                    invalid_border = invalid_current.evaluate(
                        "e => getComputedStyle(e).borderTopColor")
                    self.assertNotEqual(invalid_border,
                                        styles["preferences"]["border"])
                    self.assertEqual(page.locator(".step-current").count(), 1)

                    # First step: Previous is disabled, Next is enabled and controls align evenly.
                    page.locator("a[data-onboarding-step='welcome']").click()
                    page.wait_for_selector("text=Welcome to Job Agent")
                    assert_navigator_numbering(self, page, "welcome")
                    welcome_classes = page.locator(
                        "[data-onboarding-step-item='welcome']"
                    ).get_attribute("class") or ""
                    self.assertIn("step-current", welcome_classes)
                    self.assertIn("step-status-completed", welcome_classes)
                    self.assertNotIn("step-done", welcome_classes)
                    prev = page.locator("[data-step-nav='previous']")
                    next_button = page.locator("[data-step-nav='next']")
                    self.assertTrue(prev.is_disabled())
                    self.assertFalse(next_button.is_disabled())
                    self.assertIn("Next: Resume", next_button.inner_text())
                    prev_box = prev.bounding_box()
                    next_box = next_button.bounding_box()
                    controls_box = page.locator(".step-nav-controls").bounding_box()
                    self.assertAlmostEqual(prev_box["y"], next_box["y"], delta=1)
                    self.assertAlmostEqual(prev_box["height"], next_box["height"], delta=1)
                    self.assertAlmostEqual(prev_box["width"], next_box["width"], delta=1)
                    self.assertAlmostEqual(prev_box["x"], controls_box["x"], delta=1)
                    self.assertAlmostEqual(
                        next_box["x"] + next_box["width"],
                        controls_box["x"] + controls_box["width"],
                        delta=1,
                    )

                    # Last step: Next is disabled, Previous is enabled and aligned identically.
                    page.locator("a[data-onboarding-step='readiness']").click()
                    page.wait_for_selector("text=Profile readiness")
                    assert_navigator_numbering(self, page, "readiness")
                    prev = page.locator("[data-step-nav='previous']")
                    next_button = page.locator("[data-step-nav='next']")
                    self.assertFalse(prev.is_disabled())
                    self.assertTrue(next_button.is_disabled())
                    self.assertIn("Previous: Preferences", prev.inner_text())
                    prev_box = prev.bounding_box()
                    next_box = next_button.bounding_box()
                    self.assertAlmostEqual(prev_box["y"], next_box["y"], delta=1)
                    self.assertAlmostEqual(prev_box["height"], next_box["height"], delta=1)
                    self.assertAlmostEqual(prev_box["width"], next_box["width"], delta=1)

                    # Desktop, tablet, mobile, and compact mobile layouts.
                    viewports = [
                        ("desktop", 1280, 900),
                        ("tablet", 820, 1024),
                        ("mobile", 390, 844),
                        ("compact-mobile", 360, 740),
                    ]
                    expected_labels = [STEP_LABELS[key] for key in STEP_ORDER]
                    for name, width, height in viewports:
                        page.set_viewport_size({"width": width, "height": height})
                        page.goto(f"{base}#/onboarding/answers",
                                  wait_until="networkidle")
                        page.wait_for_selector("text=Questionnaire progress")
                        assert_navigator_numbering(self, page, "answers")
                        overflow = page.evaluate("""() => ({
                          doc: document.documentElement.scrollWidth,
                          body: document.body.scrollWidth,
                          win: window.innerWidth,
                        })""")
                        self.assertLessEqual(overflow["doc"], overflow["win"] + 1,
                                             (name, overflow))
                        self.assertLessEqual(overflow["body"], overflow["win"] + 1,
                                             (name, overflow))
                        cards = page.locator(".step").evaluate_all("""els => els.map((e) => {
                          const r = e.getBoundingClientRect();
                          const label = e.querySelector('.step-label');
                          const lr = label.getBoundingClientRect();
                          return {
                            key: e.getAttribute('data-onboarding-step-item'),
                            x: r.x, y: r.y, width: r.width, height: r.height,
                            label: label.innerText.trim(),
                            labelWidth: lr.width,
                            labelClientWidth: label.clientWidth,
                            labelScrollWidth: label.scrollWidth,
                          };
                        })""")
                        self.assertEqual(len(cards), len(STEP_ORDER))
                        self.assertEqual([card["label"] for card in cards],
                                         expected_labels)
                        for index in range(len(cards)):
                            self.assertGreater(cards[index]["width"], 0)
                            self.assertGreater(cards[index]["height"], 0)
                            self.assertGreater(cards[index]["labelWidth"], 0)
                            self.assertLessEqual(
                                cards[index]["labelScrollWidth"],
                                cards[index]["labelClientWidth"] + 1,
                                (name, cards[index]),
                            )
                            for other in range(index + 1, len(cards)):
                                left = cards[index]
                                right = cards[other]
                                overlap_x = (left["x"] < right["x"] + right["width"]
                                             and left["x"] + left["width"] > right["x"])
                                overlap_y = (left["y"] < right["y"] + right["height"]
                                             and left["y"] + left["height"] > right["y"])
                                self.assertFalse(overlap_x and overlap_y,
                                                 (name, left["key"], right["key"]))
                        self.assertEqual(
                            len({round(card["width"], 1) for card in cards}), 1,
                            (name, cards),
                        )
                        self.assertEqual(
                            len({round(card["height"], 1) for card in cards}), 1,
                            (name, cards),
                        )
                        current_box = page.locator(".step-current").bounding_box()
                        steps_box = page.locator(".steps").bounding_box()
                        self.assertGreaterEqual(current_box["x"], steps_box["x"] - 1)
                        self.assertLessEqual(
                            current_box["x"] + current_box["width"],
                            steps_box["x"] + steps_box["width"] + 1,
                        )
                        self.assertGreaterEqual(current_box["x"], 0)
                        self.assertLessEqual(
                            current_box["x"] + current_box["width"], width + 1)
                        scroll_metrics = page.locator(".steps").evaluate(
                            "e => ({scrollWidth: e.scrollWidth, clientWidth: e.clientWidth})"
                        )
                        if width <= 760:
                            self.assertGreater(
                                scroll_metrics["scrollWidth"],
                                scroll_metrics["clientWidth"],
                                name,
                            )
                        else:
                            self.assertLessEqual(
                                scroll_metrics["scrollWidth"],
                                scroll_metrics["clientWidth"] + 1,
                                (name, scroll_metrics),
                            )
                        prev_box = page.locator(
                            "[data-step-nav='previous']"
                        ).bounding_box()
                        next_box = page.locator(
                            "[data-step-nav='next']"
                        ).bounding_box()
                        self.assertIsNotNone(prev_box, name)
                        self.assertIsNotNone(next_box, name)
                        self.assertGreaterEqual(prev_box["x"], 0)
                        self.assertLessEqual(
                            prev_box["x"] + prev_box["width"], width + 1)
                        self.assertGreaterEqual(next_box["x"], 0)
                        self.assertLessEqual(
                            next_box["x"] + next_box["width"], width + 1)
                        if width > 420:
                            self.assertAlmostEqual(
                                prev_box["width"], next_box["width"], delta=1)
                            self.assertAlmostEqual(
                                prev_box["y"], next_box["y"], delta=1)
                        else:
                            self.assertAlmostEqual(
                                prev_box["width"], next_box["width"], delta=1)
                            self.assertGreaterEqual(
                                next_box["y"], prev_box["y"] + prev_box["height"] - 1)
                    self.assertEqual(errors, [])
                    browser.close()
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)

    def test_browser_pending_resume_replacement_and_confirmed_protection(self):
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            self.skipTest("playwright is not installed")
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "profile"
            seed_profile(root)
            profile_before_upload = profile_paths.profile_json(root).read_bytes()
            alpha_path = Path(temp_dir) / "alpha.docx"
            beta_path = Path(temp_dir) / "beta.docx"
            gamma_path = Path(temp_dir) / "gamma.docx"
            bad_path = Path(temp_dir) / "bad.docx"
            alpha_path.write_bytes(docx_bytes(RESUME_A_LINES))
            beta_path.write_bytes(docx_bytes(RESUME_B_LINES))
            gamma_path.write_bytes(docx_bytes(RESUME_C_LINES))
            bad_path.write_bytes(b"not-a-valid-docx")
            server = ui_server.create_server(root=root, port=0)
            port = server.server_address[1]
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with sync_playwright() as playwright:
                    browser = self._browser(playwright)
                    page = browser.new_page()
                    errors = []
                    page.on("pageerror", lambda error: errors.append(str(error)))
                    page.set_default_timeout(20000)
                    page.goto(f"http://127.0.0.1:{port}/", wait_until="networkidle")
                    page.wait_for_selector("text=Add your master resume")

                    # Upload initial resume.
                    page.set_input_files("input[type=file]", str(alpha_path))
                    page.get_by_role("button", name="Upload resume").click()
                    page.wait_for_selector("text=Review extracted information", timeout=15000)
                    self.assertIn("Source resume: alpha.docx", page.content())
                    self.assertEqual(
                        page.locator("input[aria-label='Full legal name']").input_value(),
                        "Alpha User",
                    )
                    self.assertEqual(page_paths_master_names(root), ["alpha.docx"])
                    self.assertEqual(profile_paths.profile_json(root).read_bytes(),
                                     profile_before_upload)

                    # Unsaved review edits survive navigation away and back.
                    page.locator("input[aria-label='Full legal name']").fill(
                        "Alpha Edited Draft"
                    )
                    page.locator("a[data-onboarding-step='answers']").click()
                    page.wait_for_selector("text=Questionnaire progress")
                    preferred_card = page.locator("[data-question-id='personal.preferred_name']")
                    preferred_card.locator("input[type='text']").fill("Fixture Preferred")
                    preferred_card.get_by_role("button", name="Save", exact=True).click()
                    page.wait_for_selector(
                        "[data-question-id='personal.preferred_name']"
                        "[data-status='answered_needs_review']"
                    )
                    preferred_card = page.locator("[data-question-id='personal.preferred_name']")
                    preferred_card.get_by_role("button", name="Approve", exact=True).click()
                    page.wait_for_selector(
                        "[data-question-id='personal.preferred_name']"
                        "[data-status='answered_approved']"
                    )
                    page.locator("a[data-onboarding-step='preferences']").click()
                    page.wait_for_selector("text=Target job titles")
                    page.locator(
                        "textarea[aria-label='Target job titles (optional)']"
                    ).fill("ADAS Validation Engineer")
                    page.get_by_role("button", name="Save preferences").click()
                    page.wait_for_selector("text=Preferences saved and validated.",
                                           timeout=10000)
                    page.locator("a[data-onboarding-step='review']").click()
                    page.wait_for_selector("text=Review extracted information")
                    self.assertEqual(
                        page.locator("input[aria-label='Full legal name']").input_value(),
                        "Alpha Edited Draft",
                    )

                    # Return to upload and replace the pending unconfirmed resume.
                    profile_before_replacement = profile_paths.profile_json(root).read_bytes()
                    page.locator("a[data-onboarding-step='resume']").click()
                    page.wait_for_selector("text=Add your master resume")
                    pending_notice = page.locator("#pending-resume-notice")
                    self.assertEqual(pending_notice.count(), 1)
                    self.assertIn("alpha.docx", pending_notice.inner_text())
                    page.set_input_files("input[type=file]", str(beta_path))
                    page.get_by_role("button", name="Upload resume").click()
                    page.wait_for_selector("text=Review extracted information", timeout=15000)
                    self.assertIn("Source resume: beta.docx", page.content())
                    self.assertEqual(
                        page.locator("input[aria-label='Full legal name']").input_value(),
                        "Beta User",
                    )
                    body = page.locator("body").inner_text()
                    self.assertNotIn("Alpha User", body)
                    self.assertNotIn("Alpha Edited Draft", body)
                    self.assertNotIn("AlphaSkill", body)
                    skill_values = [
                        value for value in page.locator(
                            "input[aria-label^='Skills item']"
                        ).evaluate_all("els => els.map(e => e.value)")
                    ]
                    self.assertIn("BetaSkill", skill_values)
                    self.assertNotIn("AlphaSkill", skill_values)
                    self.assertEqual(page_paths_master_names(root), ["beta.docx"])
                    beta_bytes = (profile_paths.resume_dir(root) / "beta.docx").read_bytes()
                    self.assertEqual(beta_bytes, beta_path.read_bytes())
                    self.assertEqual(profile_paths.profile_json(root).read_bytes(),
                                     profile_before_replacement)
                    # Answer Bank and preferences survived the replacement.
                    answers = {
                        item["question"]: item["status"]
                        for item in assert_ok(call(root, "GET", "/api/answers"))["answers"]
                    }
                    self.assertEqual(
                        answers["What name would you prefer to be called?"], "approved"
                    )
                    saved_prefs = assert_ok(call(root, "GET", "/api/preferences"))[
                        "preferences"]
                    self.assertEqual(saved_prefs["target_titles"],
                                     ["ADAS Validation Engineer"])

                    # Invalid replacement is rejected and the previous pending state stays.
                    artifact_before = profile_paths.resume_review_artifact(root).read_bytes()
                    page.locator("a[data-onboarding-step='resume']").click()
                    page.wait_for_selector("text=Add your master resume")
                    page.set_input_files("input[type=file]", str(bad_path))
                    page.get_by_role("button", name="Upload resume").click()
                    page.wait_for_selector(".alert-error", timeout=10000)
                    self.assertEqual(page_paths_master_names(root), ["beta.docx"])
                    self.assertEqual(
                        (profile_paths.resume_dir(root) / "beta.docx").read_bytes(),
                        beta_bytes,
                    )
                    self.assertEqual(profile_paths.resume_review_artifact(root).read_bytes(),
                                     artifact_before)
                    page.locator("a[data-onboarding-step='review']").click()
                    page.wait_for_selector("text=Review extracted information")
                    self.assertEqual(
                        page.locator("input[aria-label='Full legal name']").input_value(),
                        "Beta User",
                    )
                    self.assertIn("Source resume: beta.docx", page.content())

                    # Confirming locks the master resume; later upload is rejected with explanation.
                    page.get_by_role("button", name="Confirm profile details").click()
                    page.wait_for_selector("text=Questionnaire progress", timeout=15000)
                    self.assertEqual(
                        profile_paths.profile_json(root).read_text(encoding="utf-8")
                        .count("Beta User") >= 1,
                        True,
                    )
                    confirmed_bytes = (profile_paths.resume_dir(root) / "beta.docx").read_bytes()
                    confirmed_artifact = profile_paths.resume_review_artifact(
                        root).read_bytes()
                    self.assertEqual(confirmed_bytes, beta_bytes)
                    page.locator("a[data-onboarding-step='resume']").click()
                    page.wait_for_selector("text=Add your master resume")
                    notice = page.locator("#confirmed-master-notice")
                    self.assertEqual(notice.count(), 1)
                    self.assertIn("confirmed master resume", notice.inner_text().lower())
                    self.assertIn("separate explicit replacement process",
                                  notice.inner_text().lower())
                    page.set_input_files("input[type=file]", str(gamma_path))
                    page.get_by_role("button", name="Upload resume").click()
                    page.wait_for_selector(".alert-error", timeout=10000)
                    self.assertIn("confirmed", page.locator(".alert-error").inner_text().lower())
                    self.assertIn("preserved", page.locator(".alert-error").inner_text().lower())
                    self.assertEqual(page_paths_master_names(root), ["beta.docx"])
                    self.assertEqual(
                        (profile_paths.resume_dir(root) / "beta.docx").read_bytes(),
                        confirmed_bytes,
                    )
                    self.assertFalse((profile_paths.resume_dir(root) / "gamma.docx").exists())
                    self.assertEqual(profile_paths.resume_review_artifact(root).read_bytes(),
                                     confirmed_artifact)
                    self.assertEqual(errors, [])
                    browser.close()
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)


def page_paths_master_names(root: Path) -> list[str]:
    return [path.name for path in resume_service.list_master_resumes(root)]


if __name__ == "__main__":
    unittest.main()
