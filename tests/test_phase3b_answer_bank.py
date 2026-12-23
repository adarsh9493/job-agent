"""Phase 3B tests: canonical main Answer Bank + legacy unlinked answer preservation."""
from __future__ import annotations

import copy
import json
import re
import sys
import tempfile
import threading
import time
import unittest
from contextlib import contextmanager
from pathlib import Path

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
    tracker_service,
    ui_api_service,
)

SYNTHETIC_PROFILE = {
    "schema_version": 1,
    "identity": {
        "legal_name": "Fixture User",
        "email": "fixture@example.test",
        "phone": "555-010-0100",
        "location": "Detroit, MI",
    },
    "work_authorization": {"status": "Fixture authorization"},
    "preferences": {
        "target_titles": ["ADAS Validation Engineer"],
        "locations": ["Detroit, MI"],
        "work_modes": ["hybrid"],
    },
    "education": ["B.S. Mechanical Engineering"],
    "experience": [{
        "title": "ADAS Validation Engineer",
        "employer": "Fixture Motors",
        "dates": "2020 - Present",
        "details": ["Developed HIL test plans for ADAS validation"],
    }],
    "skills": ["Python", "CANoe"],
    "projects": [],
    "certifications": ["Fixture Certificate"],
}

RESUME_TEXT = """Fixture User
fixture@example.test | 555-010-0100 | Detroit, MI
SKILLS
Python, CANoe
EXPERIENCE
ADAS Validation Engineer
Fixture Motors | 2020 - Present
Developed HIL test plans for ADAS validation
EDUCATION
B.S. Mechanical Engineering
"""


def call(root, method, path, payload=None):
    return ui_api_service.dispatch(method, path, payload, root=root)


def assert_ok(result):
    status, payload = result
    assert status == 200 and payload.get("ok") is not False, (status, payload)
    return payload


def make_profile_root(temp_dir: str) -> Path:
    root = Path(temp_dir) / "profile"
    assert profile_service.initialize_profile(root)["ok"]
    saved = profile_service.save_profile(copy.deepcopy(SYNTHETIC_PROFILE), root)
    assert saved["ok"], saved
    assert banks.initialize(root=root)["ok"]
    assert prefs.initialize_preferences(root=root)["ok"]
    return root


def make_main_root(temp_dir: str) -> Path:
    root = make_profile_root(temp_dir)
    assert tracker_service.initialize_tracker(root)["ok"]
    source = Path(temp_dir) / "fixture_resume.md"
    source.write_text(RESUME_TEXT, encoding="utf-8")
    assert resume_service.create_review_artifact(source, root=root)["ok"]
    assert resume_service.confirm_review(root=root, approve=True)["ok"]
    assert profile_service.save_profile(copy.deepcopy(SYNTHETIC_PROFILE), root)["ok"]
    return root


@contextmanager
def serve(root: Path):
    server = ui_server.create_server(root=root, port=0)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}/"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def launch_browser(testcase, playwright):
    try:
        return playwright.chromium.launch(headless=True)
    except Exception:
        testcase.skipTest("Chromium is not available for Phase 3B browser tests")


def open_main_answers(page, base: str):
    page.goto(base, wait_until="networkidle")
    page.get_by_role("button", name="Answer Bank", exact=True).click()
    page.wait_for_selector("text=Questionnaire progress")
    page.wait_for_selector("[data-question-id]")
    page.wait_for_selector("#legacy-answer-bank")


def save_canonical(root, question_id, value, confirm=False):
    payload = {"question_id": question_id, "value": value}
    if confirm:
        payload["confirm"] = True
    return assert_ok(call(root, "POST", "/api/questionnaire/answers", payload))


def approve_canonical(root, question_id):
    return assert_ok(call(root, "POST", "/api/questionnaire/answers/approve", {
        "question_id": question_id,
    }))


def skip_canonical(root, question_id):
    return assert_ok(call(root, "POST", "/api/questionnaire/skip", {
        "question_id": question_id,
    }))


def canonical_requires_confirmation(question: dict) -> bool:
    return bool(
        question.get("explicit_confirmation_required") is True
        or question.get("reuse_policy") == "per_application_confirmation"
        or question.get("status") in ("requires_confirmation", "restricted")
        or question.get("answer_status") == "restricted"
        or question.get("requires_confirmation") is True
    )


class LegacyUnlinkedAnswersApiTests(unittest.TestCase):
    def test_unlinked_filter_excludes_catalog_entries_and_preserves_default_api(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_profile_root(temp_dir)
            assert_ok(call(root, "POST", "/api/answers", {
                "question": "What size team do you prefer working in?",
                "answer": "Small collaborative teams",
            }))
            assert_ok(call(root, "POST", "/api/answers", {
                "question": "Willing to relocate?",
                "answer": "Yes",
            }))
            assert_ok(call(root, "POST", "/api/answers", {
                "question": "What name would you prefer to be called?",
                "answer": "Fixture",
            }))
            save_canonical(root, "demographics.gender", "woman", confirm=True)
            assert_ok(call(root, "POST", "/api/answers", {
                "question": "What is your preferred meeting cadence?",
                "answer": "Weekly",
            }))
            assert_ok(call(root, "POST", "/api/answers/approve", {
                "question": "What is your preferred meeting cadence?",
            }))

            all_answers = assert_ok(call(root, "GET", "/api/answers"))
            self.assertEqual(len(all_answers["answers"]), 5)
            self.assertEqual(all_answers["summary"]["answer_count"], 5)
            unlinked = assert_ok(call(root, "GET", "/api/answers?unlinked=true"))
            self.assertEqual(
                sorted(item["question"] for item in unlinked["answers"]),
                [
                    "What is your preferred meeting cadence?",
                    "What size team do you prefer working in?",
                ],
            )
            self.assertEqual(unlinked["summary"]["answer_count"], 2)
            self.assertEqual(unlinked["summary"]["approved_count"], 1)
            self.assertEqual(unlinked["summary"]["needs_review_count"], 1)
            self.assertEqual(unlinked["summary"]["restricted_count"], 0)
            filtered = assert_ok(call(
                root, "GET", "/api/answers?unlinked=true&status=approved"
            ))
            self.assertEqual(
                [item["question"] for item in filtered["answers"]],
                ["What is your preferred meeting cadence?"],
            )
            self.assertEqual(filtered["summary"]["answer_count"], 1)
            status, body = call(root, "GET", "/api/answers?unlinked=maybe")
            self.assertEqual(status, 400)
            self.assertEqual(body["code"], "invalid_filter")


class MainAnswerBankBrowserTests(unittest.TestCase):
    def _playwright(self):
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            self.skipTest("playwright is not installed")
        return sync_playwright

    def test_main_answer_bank_all_57_scopes_search_filters_progress_and_navigation(self):
        sync_playwright = self._playwright()
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_main_root(temp_dir)
            save_canonical(root, "personal.preferred_name", "Fixture Preferred")
            approve_canonical(root, "personal.preferred_name")
            save_canonical(root, "demographics.gender", "woman", confirm=True)
            save_canonical(root, "preferences.travel_willingness", "limited")
            skip_canonical(root, "availability.shift_work_willingness")
            snapshot = assert_ok(call(
                root, "GET",
                "/api/questionnaire?onboarding_only=false&apply_conditions=false",
            ))
            progress = assert_ok(call(
                root, "GET", "/api/questionnaire/progress?onboarding_only=false"
            ))
            expected_ids = [
                q["id"] for c in snapshot["categories"] for q in c["questions"]
            ]
            all_questions = [
                q for c in snapshot["categories"] for q in c["questions"]
            ]
            by_id = {q["id"]: q for q in all_questions}
            self.assertEqual(len(expected_ids), 57)
            with serve(root) as base:
                with sync_playwright() as playwright:
                    browser = launch_browser(self, playwright)
                    page = browser.new_page(viewport={"width": 1280, "height": 900})
                    errors = []
                    page.on("pageerror", lambda error: errors.append(str(error)))
                    page.set_default_timeout(15000)
                    open_main_answers(page, base)

                    self.assertEqual(
                        page.locator(".questionnaire-category").evaluate_all(
                            "els => els.map(e => e.dataset.categoryId)"
                        ),
                        [c["id"] for c in snapshot["categories"]],
                    )
                    self.assertEqual(
                        page.locator("[data-question-id]").evaluate_all(
                            "els => els.map(e => e.dataset.questionId)"
                        ),
                        expected_ids,
                    )
                    self.assertEqual(page.locator("[data-question-id]").count(), 57)
                    self.assertEqual(
                        page.locator("[data-onboarding-suitable='true']").count(), 49
                    )
                    self.assertEqual(
                        page.locator("[data-onboarding-suitable='false']").count(), 8
                    )
                    application_only_ids = [
                        q["id"] for q in all_questions
                        if q["onboarding_suitable"] is not True
                    ]
                    self.assertEqual(len(application_only_ids), 8)
                    for qid in application_only_ids:
                        card = page.locator(f"[data-question-id='{qid}']")
                        self.assertIn(
                            "Application-only",
                            card.locator(".questionnaire-question-badges").inner_text(),
                        )
                        self.assertEqual(card.locator(".questionnaire-scope-note").count(), 1)
                        self.assertIn(
                            "not part of onboarding",
                            card.locator(".questionnaire-scope-note").inner_text().lower(),
                        )
                    onboarding_card = page.locator(
                        "[data-question-id='personal.preferred_name']"
                    )
                    onboarding_badges = onboarding_card.locator(
                        ".questionnaire-question-badges"
                    ).inner_text()
                    self.assertIn("Onboarding", onboarding_badges)
                    self.assertNotIn("Application-only", onboarding_badges)
                    self.assertIn("Global Answer Bank", onboarding_badges)
                    self.assertIn("Reusable after approval", onboarding_badges)
                    self.assertIn("Approved", onboarding_badges)

                    gender_card = page.locator("[data-question-id='demographics.gender']")
                    gender_badges = gender_card.locator(
                        ".questionnaire-question-badges"
                    ).inner_text()
                    self.assertIn("Restricted — confirmation required", gender_badges)
                    self.assertIn("Requires confirmation", gender_badges)
                    self.assertIn("Global Answer Bank", gender_badges)
                    self.assertEqual(
                        gender_card.get_by_role("button", name="Approve").count(), 1
                    )
                    self.assertEqual(gender_card.get_attribute("data-sensitivity"),
                                     "voluntary_demographic")
                    self.assertEqual(gender_card.get_attribute("data-reuse-policy"),
                                     "per_application_confirmation")

                    travel_card = page.locator(
                        "[data-question-id='preferences.travel_willingness']"
                    )
                    self.assertIn(
                        "Needs review",
                        travel_card.locator(".questionnaire-question-badges").inner_text(),
                    )
                    skip_card = page.locator(
                        "[data-question-id='availability.shift_work_willingness']"
                    )
                    self.assertIn(
                        "Skipped",
                        skip_card.locator(".questionnaire-question-badges").inner_text(),
                    )
                    unanswered_card = page.locator(
                        "[data-question-id='personal.preferred_contact_method']"
                    )
                    self.assertIn(
                        "Not answered",
                        unanswered_card.locator(".questionnaire-question-badges").inner_text(),
                    )
                    legal_card = page.locator("[data-question-id='personal.legal_name']")
                    self.assertIn(
                        "From Profile",
                        legal_card.locator(".questionnaire-question-badges").inner_text(),
                    )
                    self.assertNotIn(
                        "Global Answer Bank",
                        legal_card.locator(".questionnaire-question-badges").inner_text(),
                    )
                    self.assertEqual(legal_card.get_attribute("data-sensitivity"),
                                     "personal_contact")

                    summary_text = page.locator(".questionnaire-summary").inner_text()
                    self.assertIn("Onboarding questions: 49", summary_text)
                    self.assertIn("Application-only questions: 8", summary_text)
                    self.assertIn(f"Applicable: {progress['total']}", summary_text)
                    self.assertIn(f"Answered: {progress['answered']}", summary_text)
                    self.assertIn(f"Ready: {progress['ready_count']}", summary_text)
                    self.assertIn(
                        f"Needs review: {progress['answered_needs_review']}", summary_text
                    )
                    self.assertIn(
                        f"Requires confirmation: {progress['requires_confirmation']}",
                        summary_text,
                    )
                    self.assertIn(f"Not answered: {progress['not_answered']}", summary_text)
                    self.assertIn(f"Skipped: {progress['skipped']}", summary_text)
                    self.assertIn(
                        "Per-application answers remain in the job workspace and are never promoted automatically",
                        summary_text,
                    )

                    # Main page source-editor link navigates to the main Profile page, not onboarding.
                    legal_card.get_by_role("link", name="Edit in Profile").click()
                    page.wait_for_selector("text=Contact information")
                    self.assertIn("Profile Settings", page.content())
                    self.assertNotIn("#/onboarding/profile", page.url)
                    page.get_by_role("button", name="Answer Bank", exact=True).click()
                    page.wait_for_selector("text=Questionnaire progress")
                    page.wait_for_selector("[data-question-id]")

                    search = page.get_by_label("Search Answer Bank questions or answers")
                    result_count = page.locator(".questionnaire-result-count")
                    search.fill("gender identity")
                    self.assertEqual(result_count.inner_text(), "Showing 1 of 57 questions")
                    self.assertEqual(
                        page.locator("[data-question-id]").evaluate_all(
                            "els => els.map(e => e.dataset.questionId)"
                        ),
                        ["demographics.gender"],
                    )
                    page.get_by_role("button", name="Clear search and filters").first.click()
                    self.assertEqual(result_count.inner_text(), "Showing 57 of 57 questions")
                    self.assertEqual(page.locator("[data-question-id]").count(), 57)

                    filter_buttons = page.locator(".questionnaire-filter-tabs button")
                    def click_filter(label):
                        filter_buttons.filter(has_text=re.compile(f"^{re.escape(label)}$")).click()

                    click_filter("Application-only")
                    self.assertEqual(
                        result_count.inner_text(), "Showing 8 of 57 questions"
                    )
                    self.assertEqual(
                        sorted(page.locator("[data-question-id]").evaluate_all(
                            "els => els.map(e => e.dataset.questionId)"
                        )),
                        sorted(application_only_ids),
                    )
                    click_filter("Onboarding")
                    self.assertEqual(
                        result_count.inner_text(), "Showing 49 of 57 questions"
                    )
                    self.assertEqual(
                        page.locator("[data-onboarding-suitable='true']").count(), 49
                    )
                    click_filter("Approved")
                    expected_approved = sorted(
                        q["id"] for q in all_questions
                        if q.get("status") == "answered_approved"
                    )
                    self.assertEqual(
                        sorted(page.locator("[data-question-id]").evaluate_all(
                            "els => els.map(e => e.dataset.questionId)"
                        )),
                        expected_approved,
                    )
                    click_filter("Restricted")
                    expected_restricted = sorted(
                        q["id"] for q in all_questions
                        if canonical_requires_confirmation(q)
                    )
                    self.assertEqual(len(expected_restricted), 30)
                    self.assertEqual(
                        sorted(page.locator("[data-question-id]").evaluate_all(
                            "els => els.map(e => e.dataset.questionId)"
                        )),
                        expected_restricted,
                    )
                    click_filter("Needs review")
                    expected_review = sorted(
                        q["id"] for q in all_questions
                        if q.get("status") == "answered_needs_review"
                    )
                    self.assertEqual(
                        sorted(page.locator("[data-question-id]").evaluate_all(
                            "els => els.map(e => e.dataset.questionId)"
                        )),
                        expected_review,
                    )
                    click_filter("Skipped")
                    self.assertEqual(
                        page.locator("[data-question-id]").evaluate_all(
                            "els => els.map(e => e.dataset.questionId)"
                        ),
                        ["availability.shift_work_willingness"],
                    )
                    click_filter("Not answered")
                    expected_unanswered = sorted(
                        q["id"] for q in all_questions
                        if q.get("status") == "not_answered" and q.get("answered") is not True
                    )
                    self.assertEqual(
                        sorted(page.locator("[data-question-id]").evaluate_all(
                            "els => els.map(e => e.dataset.questionId)"
                        )),
                        expected_unanswered,
                    )
                    click_filter("All")
                    self.assertEqual(result_count.inner_text(), "Showing 57 of 57 questions")

                    # Search + category navigation expand collapsed categories and focus them.
                    page.get_by_label("Search Answer Bank questions or answers").fill(
                        "no-such-question-xyz"
                    )
                    self.assertEqual(result_count.inner_text(), "Showing 0 of 57 questions")
                    page.wait_for_selector("text=No questions match your search or filters")
                    page.get_by_role("button", name="Clear search and filters").first.click()
                    self.assertEqual(result_count.inner_text(), "Showing 57 of 57 questions")
                    first_category = page.locator(
                        ".questionnaire-category[data-category-id='personal_contact']"
                    )
                    toggle = first_category.locator(".questionnaire-category-toggle")
                    toggle.click()
                    self.assertEqual(toggle.get_attribute("aria-expanded"), "false")
                    page.locator("[data-category-nav='personal_contact']").click()
                    self.assertEqual(toggle.get_attribute("aria-expanded"), "true")
                    self.assertTrue(page.evaluate(
                        "() => document.activeElement && "
                        "document.activeElement.classList.contains('questionnaire-category-toggle')"
                    ))
                    self.assertEqual(errors, [])
                    browser.close()

    def test_main_answer_bank_legacy_section_preservation_no_duplicates_and_crud(self):
        sync_playwright = self._playwright()
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_main_root(temp_dir)
            assert_ok(call(root, "POST", "/api/answers", {
                "question": "What name would you prefer to be called?",
                "answer": "Fixture Preferred",
            }))
            assert_ok(call(root, "POST", "/api/answers/approve", {
                "question": "What name would you prefer to be called?",
            }))
            save_canonical(root, "demographics.gender", "woman", confirm=True)
            assert_ok(call(root, "POST", "/api/answers", {
                "question": "What is your preferred fixture cadence?",
                "answer": "Weekly",
            }))
            assert_ok(call(root, "POST", "/api/answers/approve", {
                "question": "What is your preferred fixture cadence?",
            }))
            assert_ok(call(root, "POST", "/api/answers", {
                "question": "Do you require visa sponsorship?",
                "answer": "No",
            }))
            unlinked = assert_ok(call(root, "GET", "/api/answers?unlinked=true"))
            self.assertEqual(
                sorted(item["question"] for item in unlinked["answers"]),
                [
                    "Do you require visa sponsorship?",
                    "What is your preferred fixture cadence?",
                ],
            )
            with serve(root) as base:
                with sync_playwright() as playwright:
                    browser = launch_browser(self, playwright)
                    page = browser.new_page(viewport={"width": 1280, "height": 900})
                    errors = []
                    page.on("pageerror", lambda error: errors.append(str(error)))
                    page.set_default_timeout(15000)
                    open_main_answers(page, base)

                    self.assertEqual(page.locator("[data-question-id]").count(), 57)
                    canonical_preferred = page.locator(
                        "[data-question-id='personal.preferred_name']"
                    )
                    canonical_preferred_text = canonical_preferred.inner_text()
                    self.assertIn("Fixture Preferred", canonical_preferred_text)
                    self.assertIn(
                        "Approved",
                        canonical_preferred.locator(".questionnaire-question-badges").inner_text(),
                    )
                    canonical_gender = page.locator(
                        "[data-question-id='demographics.gender']"
                    )
                    self.assertIn(
                        "Restricted",
                        canonical_gender.locator(".questionnaire-question-badges").inner_text(),
                    )

                    legacy = page.locator("#legacy-answer-bank")
                    self.assertIn("Unlinked legacy answers", legacy.inner_text())
                    legacy_items = legacy.locator(".answer-list .answer-item")
                    self.assertEqual(legacy_items.count(), 2)
                    legacy_text = legacy.locator(".answer-list").inner_text()
                    self.assertIn("What is your preferred fixture cadence?", legacy_text)
                    self.assertIn("Do you require visa sponsorship?", legacy_text)
                    self.assertNotIn("What name would you prefer to be called?", legacy_text)
                    self.assertNotIn("What is your gender identity?", legacy_text)
                    self.assertEqual(
                        legacy.locator(".answer-item.answer-status-approved").count(), 1
                    )
                    self.assertEqual(
                        legacy.locator(".answer-item.answer-status-restricted").count(), 1
                    )

                    # Legacy search filters only within unlinked legacy answers.
                    legacy_search = legacy.get_by_label("Search legacy answers")
                    legacy_search.fill("cadence")
                    self.assertEqual(legacy.locator(".answer-list .answer-item").count(), 1)
                    self.assertIn("cadence", legacy.locator(".answer-list").inner_text())
                    legacy_search.fill("")
                    self.assertEqual(legacy.locator(".answer-list .answer-item").count(), 2)

                    # Add a new unlinked legacy answer.
                    legacy.get_by_label("Question", exact=True).fill(
                        "What is your preferred office snack?"
                    )
                    legacy.locator("textarea[aria-label='Answer']").fill("Fruit")
                    legacy.get_by_role("button", name="Add answer").click()
                    page.wait_for_function(
                        "() => document.querySelector('#legacy-answer-bank')"
                        ".innerText.includes('What is your preferred office snack?')",
                        timeout=10000,
                    )
                    legacy = page.locator("#legacy-answer-bank")
                    self.assertEqual(legacy.locator(".answer-list .answer-item").count(), 3)
                    after_add = assert_ok(call(root, "GET", "/api/answers?unlinked=true"))
                    self.assertEqual(after_add["summary"]["answer_count"], 3)

                    # Edit the legacy answer; status returns to needs review.
                    snack_card = legacy.locator(
                        ".answer-item", has_text="What is your preferred office snack?"
                    ).first
                    snack_card.get_by_role("button", name="Edit", exact=True).click()
                    snack_card = legacy.locator(
                        ".answer-item", has_text="What is your preferred office snack?"
                    ).first
                    snack_card.locator("textarea[aria-label='Edit answer']").fill("Pretzels")
                    snack_card.get_by_role("button", name="Save changes").click()
                    page.wait_for_function(
                        "() => document.querySelector('#legacy-answer-bank')"
                        ".innerText.includes('Pretzels')",
                        timeout=10000,
                    )
                    snack_card = page.locator("#legacy-answer-bank").locator(
                        ".answer-item", has_text="What is your preferred office snack?"
                    ).first
                    self.assertIn("needs review", snack_card.inner_text().lower())
                    stored = assert_ok(call(root, "GET", "/api/answers?unlinked=true"))
                    snack_entry = next(
                        item for item in stored["answers"]
                        if item["question"] == "What is your preferred office snack?"
                    )
                    self.assertEqual(snack_entry["answer"], "Pretzels")
                    self.assertEqual(snack_entry["status"], "needs_review")

                    # Legacy approve/revoke controls still work for unlinked reusable answers.
                    snack_card.get_by_role("button", name="Approve", exact=True).click()
                    page.locator(
                        "#legacy-answer-bank .answer-item.answer-status-approved",
                        has_text="What is your preferred office snack?",
                    ).wait_for()
                    snack_card = page.locator(
                        "#legacy-answer-bank .answer-item.answer-status-approved",
                        has_text="What is your preferred office snack?",
                    ).first
                    snack_card.get_by_role("button", name="Revoke approval").click()
                    page.locator(
                        "#legacy-answer-bank .answer-item.answer-status-needs_review",
                        has_text="What is your preferred office snack?",
                    ).wait_for()

                    # Delete uses destructive confirmation; cancel keeps it.
                    snack_card = page.locator("#legacy-answer-bank").locator(
                        ".answer-item", has_text="What is your preferred office snack?"
                    ).first
                    snack_card.get_by_role("button", name="Delete", exact=True).click()
                    dialog = page.locator("dialog.confirm-dialog[open]")
                    dialog.wait_for()
                    dialog.locator("button.button-secondary").click()
                    page.wait_for_selector("dialog.confirm-dialog", state="detached")
                    self.assertEqual(
                        page.locator("#legacy-answer-bank .answer-list .answer-item").count(),
                        3,
                    )
                    snack_card.get_by_role("button", name="Delete", exact=True).click()
                    dialog = page.locator("dialog.confirm-dialog[open]")
                    dialog.wait_for()
                    dialog.locator("button.confirm-primary").click()
                    page.wait_for_selector("dialog.confirm-dialog", state="detached")
                    page.wait_for_function(
                        "() => !document.querySelector('#legacy-answer-bank')"
                        ".innerText.includes('What is your preferred office snack?')",
                        timeout=10000,
                    )
                    self.assertEqual(
                        page.locator("#legacy-answer-bank .answer-list .answer-item").count(),
                        2,
                    )
                    # Canonical linked answers remain intact and never duplicated into legacy.
                    self.assertEqual(page.locator("[data-question-id]").count(), 57)
                    self.assertEqual(
                        page.locator("#legacy-answer-bank .answer-item").count(), 2
                    )
                    final_unlinked = assert_ok(call(root, "GET", "/api/answers?unlinked=true"))
                    self.assertEqual(final_unlinked["summary"]["answer_count"], 2)
                    self.assertTrue(any(
                        item.get("question_id") == "personal.preferred_name"
                        for item in assert_ok(call(root, "GET", "/api/answers"))["answers"]
                    ))

                    # Header jump button focuses/accesses the legacy section.
                    page.get_by_role("button", name="Jump to legacy answers").click()
                    self.assertTrue(page.evaluate(
                        "() => document.activeElement && "
                        "document.activeElement.textContent.trim() === 'Unlinked legacy answers'"
                    ))
                    self.assertEqual(errors, [])
                    browser.close()

    def test_main_answer_bank_restricted_confirmation_conditional_and_stale(self):
        sync_playwright = self._playwright()
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_main_root(temp_dir)
            with serve(root) as base:
                with sync_playwright() as playwright:
                    browser = launch_browser(self, playwright)
                    page = browser.new_page(viewport={"width": 1280, "height": 900})
                    page.set_default_timeout(15000)
                    errors = []
                    page.on("pageerror", lambda error: errors.append(str(error)))
                    mutations = []

                    def record(request):
                        if request.method in ("POST", "PUT", "DELETE") and request.url.endswith(
                            "/api/questionnaire/answers"
                        ):
                            mutations.append({
                                "method": request.method,
                                "data": request.post_data_json,
                            })

                    page.on("request", record)
                    open_main_answers(page, base)
                    card = page.locator("[data-question-id='demographics.gender']")
                    card.locator("select").select_option("prefer_not_to_answer")
                    card.get_by_role("button", name="Save", exact=True).click()
                    dialog = page.locator("dialog.confirm-dialog[open]")
                    dialog.wait_for()
                    dialog_text = dialog.inner_text()
                    self.assertIn("What is your gender identity?", dialog_text)
                    self.assertIn("Prefer not to answer", dialog_text)
                    self.assertIn("fresh confirmation", dialog_text.lower())
                    self.assertIn("explicit approval of this exact content", dialog_text.lower())
                    self.assertTrue(page.evaluate(
                        "() => document.activeElement === document.querySelector("
                        "\"dialog.confirm-dialog button.button-secondary\")"
                    ))
                    dialog.locator("button.button-secondary").click()
                    page.wait_for_selector("dialog.confirm-dialog", state="detached")
                    self.assertEqual(len(mutations), 0)
                    card.get_by_role("button", name="Save", exact=True).click()
                    page.wait_for_selector("dialog.confirm-dialog[open]")
                    page.keyboard.press("Escape")
                    page.wait_for_selector("dialog.confirm-dialog", state="detached")
                    self.assertEqual(len(mutations), 0)
                    card.get_by_role("button", name="Save", exact=True).click()
                    page.wait_for_selector("dialog.confirm-dialog[open]")
                    page.mouse.click(5, 5)
                    page.wait_for_selector("dialog.confirm-dialog", state="detached")
                    self.assertEqual(len(mutations), 0)
                    card.get_by_role("button", name="Save", exact=True).click()
                    dialog = page.locator("dialog.confirm-dialog[open]")
                    dialog.wait_for()
                    dialog.locator("button.confirm-primary").click()
                    page.wait_for_selector("dialog.confirm-dialog", state="detached")
                    page.wait_for_selector(
                        "[data-question-id='demographics.gender']"
                        "[data-status='requires_confirmation']"
                    )
                    self.assertEqual(len(mutations), 1)
                    self.assertEqual(mutations[0]["method"], "POST")
                    self.assertEqual(mutations[0]["data"], {
                        "question_id": "demographics.gender",
                        "value": "prefer_not_to_answer",
                        "confirm": True,
                    })
                    card = page.locator("[data-question-id='demographics.gender']")
                    self.assertIn("Restricted answer", card.inner_text())
                    self.assertEqual(card.get_by_role("button", name="Approve").count(), 1)

                    # Editing a restricted answer requires fresh confirmation; changing it
                    # while the dialog is open invalidates the pending request.
                    card.locator("select").select_option("man")
                    card.get_by_role("button", name="Update", exact=True).click()
                    dialog = page.locator("dialog.confirm-dialog[open]")
                    dialog.wait_for()
                    self.assertIn("Man", dialog.inner_text())
                    page.evaluate("""() => {
                      const select = document.querySelector(
                        "[data-question-id='demographics.gender'] select"
                      );
                      select.value = "woman";
                      select.dispatchEvent(new Event("change", { bubbles: true }));
                    }""")
                    dialog.locator("button.confirm-primary").click()
                    page.wait_for_selector("dialog.confirm-dialog", state="detached")
                    card = page.locator("[data-question-id='demographics.gender']")
                    self.assertIn(
                        "changed while confirmation was open",
                        card.locator(".questionnaire-question-error").inner_text(),
                    )
                    self.assertEqual(len(mutations), 1)
                    self.assertEqual(card.locator("select").input_value(), "woman")

                    # Conditional behavior and stale answers on main Answer Bank.
                    child_sel = "[data-question-id='availability.travel_availability']"
                    child = page.locator(child_sel)
                    self.assertIn("question-disabled", child.get_attribute("class") or "")
                    self.assertTrue(child.locator("input[type='text']").is_disabled())
                    self.assertEqual(child.get_by_role("button").count(), 0)
                    parent_card = page.locator(
                        "[data-question-id='preferences.travel_willingness']"
                    )
                    parent_card.locator("select").select_option("limited")
                    parent_card.get_by_role("button", name="Save", exact=True).click()
                    page.wait_for_selector(
                        "[data-question-id='preferences.travel_willingness']"
                        "[data-status='answered_needs_review']"
                    )
                    child = page.locator(child_sel)
                    self.assertFalse(child.locator("input[type='text']").is_disabled())
                    child.locator("input[type='text']").fill("Up to 25% travel")
                    child.get_by_role("button", name="Save", exact=True).click()
                    page.wait_for_selector(f"{child_sel}[data-status='answered_needs_review']")
                    page.locator(child_sel).get_by_role("button", name="Approve", exact=True).click()
                    page.wait_for_selector(f"{child_sel}[data-status='answered_approved']")
                    parent_card = page.locator(
                        "[data-question-id='preferences.travel_willingness']"
                    )
                    parent_card.locator("select").select_option("no")
                    parent_card.get_by_role("button", name="Update", exact=True).click()
                    page.wait_for_selector(
                        f"{child_sel}[data-status='conditional_unavailable']"
                    )
                    child = page.locator(child_sel)
                    self.assertIn("Up to 25% travel", child.inner_text())
                    warning = child.locator(".alert-warning").inner_text().lower()
                    self.assertIn("preserved", warning)
                    self.assertIn("renewed approval or fresh confirmation", warning)
                    self.assertEqual(child.get_by_role("button", name="Approve").count(), 0)
                    self.assertEqual(child.get_by_role("button", name="Save").count(), 0)
                    self.assertEqual(child.get_by_role("button", name="Clear").count(), 1)
                    summary = page.locator(".questionnaire-summary").inner_text()
                    self.assertIn("Stale answers: 1", summary)
                    self.assertIn("Not all applicable answers are ready", summary)
                    self.assertNotIn("All applicable answers are ready", summary)
                    self.assertEqual(
                        assert_ok(call(root, "GET", "/api/questionnaire/stale"))["count"],
                        1,
                    )
                    # Main legacy section remains available for unlinked answers.
                    self.assertIn(
                        "Unlinked legacy answers",
                        page.locator("#legacy-answer-bank").inner_text(),
                    )
                    self.assertEqual(errors, [])
                    browser.close()

    def test_main_answer_bank_responsive_layout_and_keyboard_controls(self):
        sync_playwright = self._playwright()
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_main_root(temp_dir)
            with serve(root) as base:
                with sync_playwright() as playwright:
                    browser = launch_browser(self, playwright)
                    page = browser.new_page(viewport={"width": 1280, "height": 900})
                    page.set_default_timeout(15000)
                    errors = []
                    page.on("pageerror", lambda error: errors.append(str(error)))
                    open_main_answers(page, base)
                    viewports = [
                        ("desktop", 1280, 900),
                        ("tablet", 820, 1024),
                        ("mobile", 390, 844),
                        ("compact-mobile", 360, 740),
                    ]
                    for name, width, height in viewports:
                        page.set_viewport_size({"width": width, "height": height})
                        page.wait_for_timeout(120)
                        overflow = page.evaluate("""() => ({
                          doc: document.documentElement.scrollWidth,
                          body: document.body.scrollWidth,
                          win: window.innerWidth,
                        })""")
                        self.assertLessEqual(overflow["doc"], overflow["win"] + 1,
                                             (name, overflow))
                        self.assertLessEqual(overflow["body"], overflow["win"] + 1,
                                             (name, overflow))
                        self.assertEqual(page.locator("[data-question-id]").count(), 57)
                        self.assertTrue(page.locator(".questionnaire-filter-card").is_visible())
                        self.assertTrue(page.locator("#legacy-answer-bank").is_visible())

                    # Keyboard interaction: filter button, category toggle, and source link.
                    page.set_viewport_size({"width": 1280, "height": 900})
                    app_only = page.locator(
                        ".questionnaire-filter-tabs button[data-filter='application_only']"
                    )
                    app_only.focus()
                    page.keyboard.press("Enter")
                    self.assertEqual(app_only.get_attribute("aria-pressed"), "true")
                    self.assertEqual(page.locator("[data-question-id]").count(), 8)
                    all_filter = page.locator(
                        ".questionnaire-filter-tabs button[data-filter='all']"
                    )
                    all_filter.focus()
                    page.keyboard.press("Enter")
                    self.assertEqual(app_only.get_attribute("aria-pressed"), "false")
                    self.assertEqual(page.locator("[data-question-id]").count(), 57)
                    category = page.locator(
                        ".questionnaire-category[data-category-id='work_authorization']"
                    )
                    toggle = category.locator(".questionnaire-category-toggle")
                    toggle.focus()
                    page.keyboard.press("Enter")
                    self.assertEqual(toggle.get_attribute("aria-expanded"), "false")
                    self.assertTrue(category.locator(".questionnaire-category-body").is_hidden())
                    page.locator("[data-category-nav='work_authorization']").click()
                    self.assertEqual(toggle.get_attribute("aria-expanded"), "true")
                    self.assertFalse(category.locator(".questionnaire-category-body").is_hidden())
                    self.assertEqual(errors, [])
                    browser.close()


if __name__ == "__main__":
    unittest.main()
