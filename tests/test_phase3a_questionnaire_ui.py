"""Focused Phase 3A browser tests for the canonical onboarding questionnaire UI."""
from __future__ import annotations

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

import ui_server  # noqa: E402
from services import (  # noqa: E402
    answer_bank_service as banks,
    preferences_service as prefs,
    profile_service,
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


def call(root, method, path, payload=None):
    return ui_api_service.dispatch(method, path, payload, root=root)


def assert_ok(result):
    status, payload = result
    assert status == 200 and payload.get("ok") is not False, (status, payload)
    return payload


def make_root(temp_dir: str) -> Path:
    root = Path(temp_dir) / "profile"
    assert profile_service.initialize_profile(root)["ok"]
    saved = profile_service.save_profile(json.loads(json.dumps(SYNTHETIC_PROFILE)), root)
    assert saved["ok"], saved
    assert banks.initialize(root=root)["ok"]
    assert prefs.initialize_preferences(root=root)["ok"]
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
        testcase.skipTest("Chromium is not available for browser questionnaire tests")


def open_answers(page, base: str):
    page.goto(f"{base}#/onboarding/answers", wait_until="networkidle")
    page.wait_for_selector("text=Questionnaire progress")
    page.wait_for_selector("[data-question-id]")


class QuestionnaireBrowserTests(unittest.TestCase):
    def _playwright(self):
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            self.skipTest("playwright is not installed")
        return sync_playwright

    def test_rendering_catalog_mapping_sources_and_metadata_controls(self):
        sync_playwright = self._playwright()
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            snapshot = assert_ok(call(
                root, "GET",
                "/api/questionnaire?onboarding_only=true&apply_conditions=false",
            ))
            self.assertEqual(len(snapshot["categories"]), 9)
            expected_ids = [
                q["id"] for c in snapshot["categories"] for q in c["questions"]
            ]
            self.assertEqual(len(expected_ids), 49)
            with serve(root) as base:
                with sync_playwright() as playwright:
                    browser = launch_browser(self, playwright)
                    page = browser.new_page(viewport={"width": 1280, "height": 900})
                    errors = []
                    page.on("pageerror", lambda error: errors.append(str(error)))
                    page.set_default_timeout(15000)
                    open_answers(page, base)

                    dom_categories = page.locator(".questionnaire-category").evaluate_all(
                        "els => els.map(e => e.dataset.categoryId)"
                    )
                    self.assertEqual(dom_categories, [c["id"] for c in snapshot["categories"]])
                    dom_ids = page.locator("[data-question-id]").evaluate_all(
                        "els => els.map(e => e.dataset.questionId)"
                    )
                    self.assertEqual(dom_ids, expected_ids)
                    self.assertEqual(len(dom_ids), 49)
                    for application_only in (
                        "employment.previous_employment_with_employer",
                        "employment.current_employment_with_employer",
                        "employment.relatives_at_employer",
                        "employment.potential_conflicts",
                        "other.how_heard",
                        "other.how_heard_details",
                        "other.previous_application",
                        "other.additional_information",
                    ):
                        self.assertNotIn(application_only, dom_ids)

                    dom_types = page.locator("[data-question-id]").evaluate_all(
                        "els => Object.fromEntries(els.map(e => [e.dataset.questionId, e.dataset.answerType]))"
                    )
                    expected_by_id = {}
                    for category in snapshot["categories"]:
                        for question in category["questions"]:
                            expected_by_id[question["id"]] = question
                            self.assertEqual(
                                dom_types[question["id"]], question["answer_type"],
                                question["id"],
                            )

                    preferred = page.locator("[data-question-id='personal.preferred_name']")
                    preferred_badges = preferred.locator(".questionnaire-question-badges").inner_text()
                    self.assertIn("Optional", preferred_badges)
                    self.assertIn("Reusable after approval", preferred_badges)
                    self.assertEqual(preferred.locator("input[type='text']").count(), 1)

                    legal = page.locator("[data-question-id='personal.legal_name']")
                    self.assertIn("Required", legal.locator(".questionnaire-question-badges").inner_text())
                    self.assertIn("Authoritative source: Profile (identity.legal_name)", legal.inner_text())
                    self.assertIn("Fixture User", legal.locator(".questionnaire-readonly-value").inner_text())
                    # Profile-backed facts expose explicit approval management in the unified UI.
                    self.assertEqual(legal.get_by_role("button", name="Approve").count(), 1)
                    self.assertNotIn("Approved", legal.locator(".questionnaire-question-badges").inner_text())
                    profile_link = legal.get_by_role("link", name="Edit in Profile")
                    self.assertEqual(profile_link.count(), 1)
                    self.assertTrue(
                        profile_link.get_attribute("href").endswith("#/onboarding/profile")
                    )

                    work_mode = page.locator("[data-question-id='preferences.work_mode']")
                    self.assertIn("Hybrid", work_mode.locator(".questionnaire-readonly-value").inner_text())
                    self.assertIn(
                        "Authoritative source: Job Preferences (preferences.work_modes)",
                        work_mode.inner_text(),
                    )
                    preferences_link = work_mode.get_by_role("link", name="Edit in Job Preferences")
                    self.assertEqual(preferences_link.count(), 1)
                    self.assertTrue(
                        preferences_link.get_attribute("href").endswith("#/onboarding/preferences")
                    )
                    self.assertEqual(work_mode.get_by_role("button", name="Approve").count(), 1)

                    highest = page.locator("[data-question-id='education.highest_level']")
                    warning = highest.locator(".alert-warning")
                    self.assertEqual(warning.count(), 1)
                    warning_text = warning.inner_text().lower()
                    self.assertTrue(
                        "structured list data" in warning_text or "cannot populate" in warning_text,
                        warning_text,
                    )
                    self.assertEqual(highest.get_by_role("button").count(), 0)
                    self.assertEqual(highest.get_by_role("link", name="Edit in Profile").count(), 1)

                    degree = page.locator("[data-question-id='education.degree']")
                    self.assertIn("B.S. Mechanical Engineering", degree.inner_text())
                    self.assertEqual(degree.get_by_role("button", name="Approve").count(), 1)
                    self.assertEqual(degree.locator("input, textarea, select").count(), 0)

                    # Boolean radio group.
                    boolean_card = page.locator(
                        "[data-question-id='work_authorization.legally_authorized']"
                    )
                    self.assertIn("Restricted", boolean_card.locator(".questionnaire-question-badges").inner_text())
                    boolean_group = boolean_card.get_by_role("group", name=expected_by_id[
                        "work_authorization.legally_authorized"
                    ]["question"])
                    self.assertEqual(boolean_group.get_by_role("radio").count(), 2)
                    self.assertEqual(boolean_group.get_by_role("radio", name="Yes").count(), 1)
                    self.assertEqual(boolean_group.get_by_role("radio", name="No").count(), 1)

                    # Single-choice select exactly matches catalog values/labels.
                    travel_q = expected_by_id["preferences.travel_willingness"]
                    travel = page.locator("[data-question-id='preferences.travel_willingness']")
                    options = travel.locator("select option").evaluate_all(
                        "els => els.map(e => ({value: e.value, label: e.textContent, disabled: e.disabled, decline: e.dataset.decline || ''}))"
                    )
                    self.assertEqual(options[0]["value"], "")
                    self.assertTrue(options[0]["disabled"])
                    self.assertEqual(
                        [(o["value"], o["label"]) for o in options[1:]],
                        [(str(c["value"]), c["label"]) for c in travel_q["choices"]],
                    )

                    # Multi-choice checkbox group.
                    schedule_q = expected_by_id["preferences.work_schedule"]
                    schedule = page.locator("[data-question-id='preferences.work_schedule']")
                    schedule_inputs = schedule.get_by_role("checkbox")
                    self.assertEqual(schedule_inputs.count(), len(schedule_q["choices"]))
                    self.assertEqual(
                        schedule_inputs.evaluate_all("els => els.map(e => e.value)"),
                        [str(c["value"]) for c in schedule_q["choices"]],
                    )
                    self.assertEqual(
                        schedule_inputs.evaluate_all(
                            "els => els.map(e => e.labels[0].innerText.trim())"
                        ),
                        [c["label"] for c in schedule_q["choices"]],
                    )

                    # Decline choice metadata.
                    gender = page.locator("[data-question-id='demographics.gender']")
                    self.assertEqual(
                        gender.locator("select option[data-decline='true']").get_attribute("value"),
                        "prefer_not_to_answer",
                    )
                    self.assertEqual(
                        gender.locator("select option[data-decline='true']").inner_text().strip(),
                        "Prefer not to answer",
                    )
                    race = page.locator("[data-question-id='demographics.race']")
                    decline_label = race.locator(
                        "label.questionnaire-decline-option[data-decline='true']"
                    )
                    self.assertEqual(decline_label.count(), 1)
                    self.assertIn("Prefer not to answer", decline_label.inner_text())
                    self.assertEqual(
                        decline_label.locator("input").get_attribute("value"),
                        "prefer_not_to_answer",
                    )

                    # Numeric and range controls.
                    salary = page.locator("[data-question-id='compensation.desired_salary']")
                    self.assertEqual(salary.locator("input[type='number']").count(), 1)
                    salary_range = page.locator("[data-question-id='compensation.salary_range']")
                    range_inputs = salary_range.locator("input[type='number']")
                    self.assertEqual(range_inputs.count(), 2)
                    self.assertEqual(
                        salary_range.locator("label").all_inner_texts(),
                        ["Minimum", "Maximum"],
                    )

                    # Unavailable unanswered conditional question is visible but disabled.
                    reloc_q = expected_by_id["availability.relocation_locations"]
                    parent_q = expected_by_id["availability.relocation_willingness"]
                    reloc = page.locator("[data-question-id='availability.relocation_locations']")
                    self.assertIn("question-disabled", reloc.get_attribute("class") or "")
                    self.assertEqual(reloc.get_attribute("data-status"), "not_answered")
                    self.assertTrue(reloc.locator("textarea").is_disabled())
                    self.assertEqual(reloc.get_by_role("button").count(), 0)
                    self.assertIn(parent_q["question"], reloc.locator(".questionnaire-conditional-note").inner_text())
                    self.assertEqual(reloc_q["conditional_on"]["question_id"], parent_q["id"])

                    # Source editor link works.
                    profile_link.click()
                    page.wait_for_selector("text=Complete your profile")
                    self.assertIn("#/onboarding/profile", page.url)
                    self.assertEqual(errors, [])
                    browser.close()

    def test_date_and_location_controls_rendered_when_catalog_marks_them_editable(self):
        sync_playwright = self._playwright()
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            with serve(root) as base:
                with sync_playwright() as playwright:
                    browser = launch_browser(self, playwright)
                    page = browser.new_page(viewport={"width": 1280, "height": 900})
                    page.set_default_timeout(15000)

                    def make_editable(route):
                        response = route.fetch()
                        payload = response.json()
                        for category in payload["categories"]:
                            for question in category["questions"]:
                                if question["id"] not in (
                                    "availability.start_date",
                                    "personal.current_location",
                                ):
                                    continue
                                question["profile_source"] = None
                                question["source_of_truth"] = ""
                                question["from_source_of_truth"] = False
                                question["origin"] = ""
                                question["source"] = ""
                                question["answer_source"] = ""
                                question["answer_status"] = ""
                                question["authoritative_source"] = ""
                                question["status"] = "not_answered"
                                question["state"] = "not_answered"
                                question["answered"] = False
                                question["answer"] = ""
                                question["display_value"] = ""
                                question["value"] = None
                                question["structured_value"] = None
                                question["reason"] = ""
                                question["available"] = True
                        route.fulfill(response=response, json=payload)

                    page.route(
                        re.compile(r"/api/questionnaire\?onboarding_only=true&apply_conditions=false$"),
                        make_editable,
                    )
                    open_answers(page, base)
                    date_card = page.locator("[data-question-id='availability.start_date']")
                    date_input = date_card.locator("input[type='date']")
                    self.assertEqual(date_input.count(), 1)
                    date_input.fill("2026-01-15")
                    self.assertEqual(date_input.input_value(), "2026-01-15")
                    location_card = page.locator("[data-question-id='personal.current_location']")
                    location_input = location_card.locator("input[type='text']")
                    self.assertEqual(location_input.count(), 1)
                    location_input.fill("Detroit, MI")
                    self.assertEqual(location_input.input_value(), "Detroit, MI")
                    browser.close()

    def test_restricted_confirmation_flow_and_invalidation(self):
        sync_playwright = self._playwright()
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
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
                    open_answers(page, base)
                    card = page.locator("[data-question-id='demographics.gender']")
                    select = card.locator("select")
                    select.select_option("prefer_not_to_answer")
                    card.get_by_role("button", name="Save", exact=True).click()
                    dialog = page.locator("dialog.confirm-dialog[open]")
                    dialog.wait_for()
                    dialog_text = dialog.inner_text()
                    self.assertIn("What is your gender identity?", dialog_text)
                    self.assertIn("Prefer not to answer", dialog_text)
                    self.assertIn("restricted", dialog_text.lower())
                    self.assertIn("fresh confirmation", dialog_text.lower())
                    self.assertIn("explicit approval of this exact content", dialog_text.lower())
                    self.assertTrue(page.evaluate(
                        "() => document.activeElement === document.querySelector("
                        "\"dialog.confirm-dialog button.button-secondary\")"
                    ))
                    # Cancel sends no request.
                    dialog.locator("button.button-secondary").click()
                    page.wait_for_selector("dialog.confirm-dialog", state="detached")
                    self.assertEqual(len(mutations), 0)
                    self.assertEqual(card.get_attribute("data-status"), "not_answered")

                    # Escape sends no request.
                    card.get_by_role("button", name="Save", exact=True).click()
                    page.wait_for_selector("dialog.confirm-dialog[open]")
                    page.keyboard.press("Escape")
                    page.wait_for_selector("dialog.confirm-dialog", state="detached")
                    self.assertEqual(len(mutations), 0)

                    # Backdrop click sends no request.
                    card.get_by_role("button", name="Save", exact=True).click()
                    page.wait_for_selector("dialog.confirm-dialog[open]")
                    page.mouse.click(5, 5)
                    page.wait_for_selector("dialog.confirm-dialog", state="detached")
                    self.assertEqual(len(mutations), 0)

                    # Deliberate confirmation sends exactly one confirm:true field.
                    card.get_by_role("button", name="Save", exact=True).click()
                    dialog = page.locator("dialog.confirm-dialog[open]")
                    dialog.wait_for()
                    self.assertIn("Prefer not to answer", dialog.inner_text())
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
                    self.assertEqual(card.get_by_role("button", name="Clear").count(), 1)

                    # Editing requires a fresh confirmation; Cancel sends no request.
                    select = card.locator("select")
                    select.select_option("woman")
                    card.get_by_role("button", name="Update", exact=True).click()
                    dialog = page.locator("dialog.confirm-dialog[open]")
                    dialog.wait_for()
                    self.assertIn("Woman", dialog.inner_text())
                    self.assertEqual(
                        dialog.locator("button.confirm-primary").inner_text().strip(),
                        "Update restricted answer",
                    )
                    dialog.locator("button.button-secondary").click()
                    page.wait_for_selector("dialog.confirm-dialog", state="detached")
                    self.assertEqual(len(mutations), 1)

                    # Pending confirmation is invalidated if the selected answer changes.
                    card = page.locator("[data-question-id='demographics.gender']")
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
                    error_text = card.locator(".questionnaire-question-error").inner_text()
                    self.assertIn("changed while confirmation was open", error_text)
                    self.assertEqual(card.locator("select").input_value(), "woman")
                    self.assertEqual(len(mutations), 1)

                    # Confirm the corrected draft sends a second single-confirm request.
                    card.get_by_role("button", name="Update", exact=True).click()
                    dialog = page.locator("dialog.confirm-dialog[open]")
                    dialog.wait_for()
                    self.assertIn("Woman", dialog.inner_text())
                    dialog.locator("button.confirm-primary").click()
                    page.wait_for_selector("dialog.confirm-dialog", state="detached")
                    page.wait_for_selector(
                        "[data-question-id='demographics.gender']"
                        "[data-status='requires_confirmation']"
                    )
                    self.assertEqual(len(mutations), 2)
                    self.assertEqual(mutations[1]["method"], "PUT")
                    self.assertEqual(mutations[1]["data"], {
                        "question_id": "demographics.gender",
                        "value": "woman",
                        "confirm": True,
                    })
                    card = page.locator("[data-question-id='demographics.gender']")
                    self.assertEqual(card.get_by_role("button", name="Approve").count(), 1)
                    answer = assert_ok(call(
                        root, "GET", "/api/questionnaire/questions/demographics.gender"
                    ))["question"]
                    self.assertEqual(answer["answer"], "Woman")
                    self.assertEqual(answer["status"], "requires_confirmation")
                    self.assertEqual(errors, [])
                    browser.close()

    def test_conditional_answers_progress_and_stale_behavior(self):
        sync_playwright = self._playwright()
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            with serve(root) as base:
                with sync_playwright() as playwright:
                    browser = launch_browser(self, playwright)
                    page = browser.new_page(viewport={"width": 1280, "height": 900})
                    page.set_default_timeout(15000)
                    errors = []
                    page.on("pageerror", lambda error: errors.append(str(error)))
                    open_answers(page, base)

                    child_selector = "[data-question-id='availability.travel_availability']"
                    child = page.locator(child_selector)
                    self.assertIn("question-disabled", child.get_attribute("class") or "")
                    self.assertTrue(child.locator("input[type='text']").is_disabled())
                    self.assertEqual(child.get_by_role("button").count(), 0)
                    self.assertIn(
                        "Are you willing to travel for work?",
                        child.locator(".questionnaire-conditional-note").inner_text(),
                    )

                    parent_card = page.locator(
                        "[data-question-id='preferences.travel_willingness']"
                    )
                    parent_card.locator("select").select_option("limited")
                    parent_card.get_by_role("button", name="Save", exact=True).click()
                    page.wait_for_selector(
                        "[data-question-id='preferences.travel_willingness']"
                        "[data-status='answered_needs_review']"
                    )

                    child = page.locator(child_selector)
                    self.assertNotIn("question-disabled", child.get_attribute("class") or "")
                    child_input = child.locator("input[type='text']")
                    self.assertFalse(child_input.is_disabled())
                    child_input.fill("Up to 25% travel")
                    child.get_by_role("button", name="Save", exact=True).click()
                    page.wait_for_selector(f"{child_selector}[data-status='answered_needs_review']")
                    child = page.locator(child_selector)
                    child.get_by_role("button", name="Approve", exact=True).click()
                    page.wait_for_selector(f"{child_selector}[data-status='answered_approved']")

                    # Parent changes across categories refresh the child, progress and stale state.
                    parent_card = page.locator(
                        "[data-question-id='preferences.travel_willingness']"
                    )
                    parent_card.locator("select").select_option("no")
                    parent_card.get_by_role("button", name="Update", exact=True).click()
                    page.wait_for_selector(
                        f"{child_selector}[data-status='conditional_unavailable']"
                    )
                    child = page.locator(child_selector)
                    self.assertIn("question-conditional-invalid", child.get_attribute("class") or "")
                    self.assertIn("Up to 25% travel", child.locator(".questionnaire-preserved-answer").inner_text())
                    warning = child.locator(".alert-warning").inner_text().lower()
                    self.assertIn("preserved", warning)
                    self.assertIn("renewed approval or fresh confirmation", warning)
                    self.assertIn("cannot be approved or reused", warning)
                    self.assertEqual(child.get_by_role("button", name="Approve").count(), 0)
                    self.assertEqual(child.get_by_role("button", name="Save").count(), 0)
                    self.assertEqual(child.get_by_role("button", name="Clear").count(), 1)

                    summary = page.locator(".questionnaire-summary").inner_text()
                    self.assertIn("Stale answers: 1", summary)
                    self.assertIn("Not all applicable answers are ready", summary)
                    self.assertNotIn("All applicable answers are ready", summary)
                    stale = assert_ok(call(root, "GET", "/api/questionnaire/stale"))
                    self.assertEqual(stale["count"], 1)
                    self.assertEqual(
                        stale["answers"][0]["question_id"],
                        "availability.travel_availability",
                    )
                    preserved = assert_ok(call(
                        root, "GET",
                        "/api/questionnaire/questions/availability.travel_availability",
                    ))["question"]
                    self.assertEqual(preserved["status"], "conditional_unavailable")
                    self.assertEqual(preserved["answer"], "Up to 25% travel")
                    self.assertTrue(preserved["approved"] is False)
                    bank_entries = assert_ok(call(root, "GET", "/api/answers"))["answers"]
                    self.assertEqual(len(bank_entries), 2)
                    child_entry = next(
                        item for item in bank_entries
                        if item.get("question_id") == "availability.travel_availability"
                    )
                    self.assertEqual(child_entry["status"], "needs_review")

                    # Even if progress.complete is true, stale answers suppress the all-ready state.
                    def force_complete(route):
                        response = route.fetch()
                        payload = response.json()
                        payload["complete"] = True
                        route.fulfill(response=response, json=payload)

                    progress_pattern = re.compile(
                        r"/api/questionnaire/progress\?onboarding_only=true$"
                    )
                    page.route(progress_pattern, force_complete)
                    with page.expect_response(
                        lambda response: "api/questionnaire/progress" in response.url
                    ):
                        page.get_by_role("button", name="Refresh questionnaire").click()
                    page.wait_for_timeout(100)
                    summary = page.locator(".questionnaire-summary").inner_text()
                    self.assertIn("Not all applicable answers are ready", summary)
                    self.assertNotIn("All applicable answers are ready", summary)
                    page.unroute(progress_pattern)

                    # Clearing the preserved conditional answer uses destructive confirmation.
                    child = page.locator(child_selector)
                    child.get_by_role("button", name="Clear", exact=True).click()
                    dialog = page.locator("dialog.confirm-dialog[open]")
                    dialog.wait_for()
                    self.assertIn("What travel availability or restrictions", dialog.inner_text())
                    dialog.locator("button.button-secondary").click()
                    page.wait_for_selector("dialog.confirm-dialog", state="detached")
                    self.assertEqual(call(root, "GET", "/api/questionnaire/stale")[1]["count"], 1)
                    child = page.locator(child_selector)
                    child.get_by_role("button", name="Clear", exact=True).click()
                    dialog = page.locator("dialog.confirm-dialog[open]")
                    dialog.wait_for()
                    dialog.locator("button.confirm-primary").click()
                    page.wait_for_selector("dialog.confirm-dialog", state="detached")
                    page.wait_for_selector(f"{child_selector}[data-status='not_answered']")
                    child = page.locator(child_selector)
                    self.assertIn("question-disabled", child.get_attribute("class") or "")
                    self.assertTrue(child.locator("input[type='text']").is_disabled())
                    self.assertEqual(call(root, "GET", "/api/questionnaire/stale")[1]["count"], 0)
                    remaining_answers = assert_ok(call(root, "GET", "/api/answers"))["answers"]
                    self.assertFalse(any(
                        entry.get("question_id") == "availability.travel_availability"
                        for entry in remaining_answers
                    ))
                    self.assertTrue(any(
                        entry.get("question_id") == "preferences.travel_willingness"
                        for entry in remaining_answers
                    ))
                    self.assertEqual(errors, [])
                    browser.close()

    def test_actions_validation_drafts_and_duplicate_prevention(self):
        sync_playwright = self._playwright()
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            with serve(root) as base:
                with sync_playwright() as playwright:
                    browser = launch_browser(self, playwright)
                    page = browser.new_page(viewport={"width": 1280, "height": 900})
                    page.set_default_timeout(15000)
                    errors = []
                    page.on("pageerror", lambda error: errors.append(str(error)))
                    mutation_requests = []

                    def record(request):
                        if request.method in ("POST", "PUT", "DELETE") and "/api/questionnaire/" in request.url:
                            mutation_requests.append({
                                "method": request.method,
                                "url": request.url,
                                "data": request.post_data_json,
                            })

                    page.on("request", record)

                    def beforeunload_prevented():
                        return page.evaluate(
                            "() => { const ev = new Event('beforeunload', { cancelable: true });"
                            " window.dispatchEvent(ev); return ev.defaultPrevented; }"
                        )

                    open_answers(page, base)
                    self.assertFalse(beforeunload_prevented())

                    # Save -> approve -> revoke -> approve -> update -> clear.
                    card_sel = "[data-question-id='personal.preferred_name']"
                    card = page.locator(card_sel)
                    card.locator("input[type='text']").fill("Fixture Name")
                    card.get_by_role("button", name="Save", exact=True).click()
                    page.wait_for_selector(f"{card_sel}[data-status='answered_needs_review']")
                    self.assertEqual(mutation_requests[-1]["method"], "POST")
                    self.assertEqual(mutation_requests[-1]["data"], {
                        "question_id": "personal.preferred_name",
                        "value": "Fixture Name",
                    })
                    card = page.locator(card_sel)
                    self.assertEqual(card.get_by_role("button", name="Skip").count(), 0)
                    card.get_by_role("button", name="Approve", exact=True).click()
                    page.wait_for_selector(f"{card_sel}[data-status='answered_approved']")
                    card = page.locator(card_sel)
                    self.assertEqual(card.get_by_role("button", name="Revoke approval").count(), 1)
                    card.get_by_role("button", name="Revoke approval").click()
                    page.wait_for_selector(f"{card_sel}[data-status='answered_needs_review']")
                    card = page.locator(card_sel)
                    card.get_by_role("button", name="Approve", exact=True).click()
                    page.wait_for_selector(f"{card_sel}[data-status='answered_approved']")
                    card = page.locator(card_sel)
                    card.locator("input[type='text']").fill("Fixture Updated")
                    card.get_by_role("button", name="Update", exact=True).click()
                    page.wait_for_selector(f"{card_sel}[data-status='answered_needs_review']")
                    self.assertEqual(mutation_requests[-1]["method"], "PUT")
                    self.assertEqual(mutation_requests[-1]["data"], {
                        "question_id": "personal.preferred_name",
                        "value": "Fixture Updated",
                    })
                    current = assert_ok(call(
                        root, "GET", "/api/questionnaire/questions/personal.preferred_name"
                    ))["question"]
                    self.assertEqual(current["answer"], "Fixture Updated")
                    self.assertEqual(current["answer_status"], "needs_review")

                    card = page.locator(card_sel)
                    requests_before_clear = len(mutation_requests)
                    card.get_by_role("button", name="Clear", exact=True).click()
                    dialog = page.locator("dialog.confirm-dialog[open]")
                    dialog.wait_for()
                    self.assertIn("What name would you prefer to be called?", dialog.inner_text())
                    self.assertIn("cannot be undone", dialog.inner_text().lower())
                    dialog.locator("button.button-secondary").click()
                    page.wait_for_selector("dialog.confirm-dialog", state="detached")
                    self.assertEqual(len(mutation_requests), requests_before_clear)
                    card = page.locator(card_sel)
                    card.get_by_role("button", name="Clear", exact=True).click()
                    dialog = page.locator("dialog.confirm-dialog[open]")
                    dialog.wait_for()
                    dialog.locator("button.confirm-primary").click()
                    page.wait_for_selector("dialog.confirm-dialog", state="detached")
                    page.wait_for_selector(f"{card_sel}[data-status='not_answered']")
                    cleared = assert_ok(call(
                        root, "GET", "/api/questionnaire/questions/personal.preferred_name"
                    ))["question"]
                    self.assertFalse(cleared["answered"])
                    self.assertEqual(cleared["status"], "not_answered")

                    # Skip and unskip an unanswered optional question.
                    skip_sel = "[data-question-id='availability.shift_work_willingness']"
                    skip_card = page.locator(skip_sel)
                    skip_card.get_by_role("button", name="Skip", exact=True).click()
                    page.wait_for_selector(f"{skip_sel}[data-status='skipped']")
                    skip_card = page.locator(skip_sel)
                    self.assertEqual(skip_card.locator("select").count(), 0)
                    skip_card.get_by_role("button", name="Unskip", exact=True).click()
                    page.wait_for_selector(f"{skip_sel}[data-status='not_answered']")
                    self.assertEqual(page.locator(skip_sel).locator("select").count(), 1)

                    # Client-side range validation preserves the draft and opens no dialog.
                    range_sel = "[data-question-id='compensation.salary_range']"
                    range_card = page.locator(range_sel)
                    range_inputs = range_card.locator("input[type='number']")
                    range_inputs.nth(0).fill("120000")
                    range_inputs.nth(1).fill("100000")
                    requests_before_range = len(mutation_requests)
                    range_card.get_by_role("button", name="Save", exact=True).click()
                    range_card = page.locator(range_sel)
                    error_box = range_card.locator(".questionnaire-question-error")
                    error_box.wait_for()
                    self.assertIn("Minimum must not exceed maximum.", error_box.inner_text())
                    self.assertEqual(page.locator("dialog.confirm-dialog[open]").count(), 0)
                    self.assertEqual(len(mutation_requests), requests_before_range)
                    self.assertEqual(
                        range_card.locator("input[type='number']").evaluate_all(
                            "els => els.map(e => e.value)"
                        ),
                        ["120000", "100000"],
                    )

                    # Server validation error preserves the draft (over 5000 characters).
                    long_value = "x" * 5001
                    card = page.locator(card_sel)
                    card.locator("input[type='text']").fill(long_value)
                    card.get_by_role("button", name="Save", exact=True).click()
                    page.wait_for_selector(
                        f"{card_sel} .questionnaire-question-error .alert-error"
                    )
                    card = page.locator(card_sel)
                    error_text = card.locator(".questionnaire-question-error").inner_text()
                    self.assertIn("5000", error_text)
                    self.assertEqual(card.locator("input[type='text']").input_value(), long_value)
                    self.assertEqual(card.get_attribute("data-status"), "not_answered")
                    self.assertTrue(beforeunload_prevented())

                    # Duplicate submissions are prevented for the same question.
                    dup_sel = "[data-question-id='other.references_available']"
                    dup_card = page.locator(dup_sel)
                    dup_card.get_by_role("radio", name="Yes").check()
                    dup_pattern = re.compile(r"/api/questionnaire/answers$")

                    def slow_answer(route):
                        time.sleep(0.4)
                        route.continue_()

                    page.route(dup_pattern, slow_answer)
                    requests_before_dup = len(mutation_requests)
                    page.evaluate("""() => {
                      const card = document.querySelector(
                        "[data-question-id='other.references_available']"
                      );
                      const btn = [...card.querySelectorAll("button")]
                        .find(b => b.textContent.trim() === "Save");
                      btn.click();
                      btn.click();
                    }""")
                    page.wait_for_selector(f"{dup_sel}[data-status='answered_needs_review']")
                    page.wait_for_timeout(150)
                    dup_requests = [
                        item for item in mutation_requests[requests_before_dup:]
                        if item["method"] == "POST"
                        and isinstance(item["data"], dict)
                        and item["data"].get("question_id") == "other.references_available"
                    ]
                    self.assertEqual(len(dup_requests), 1, dup_requests)
                    page.unroute(dup_pattern)

                    # Profile/preferences cards expose links only, but the link navigates.
                    highest = page.locator("[data-question-id='education.highest_level']")
                    highest.get_by_role("link", name="Edit in Profile").click()
                    page.wait_for_selector("text=Complete your profile")
                    self.assertIn("#/onboarding/profile", page.url)
                    self.assertEqual(errors, [])
                    browser.close()

    def test_preferences_ui_multi_select_single_select_and_legacy_warning(self):
        sync_playwright = self._playwright()
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            updated = prefs.update_preferences({
                "employment_types": ["full-time", "either", "Custom Role"],
                "employment_type_preference": "contract",
            }, root=root)
            self.assertTrue(updated["ok"], updated)
            with serve(root) as base:
                with sync_playwright() as playwright:
                    browser = launch_browser(self, playwright)
                    page = browser.new_page(viewport={"width": 1280, "height": 900})
                    errors = []
                    page.on("pageerror", lambda error: errors.append(str(error)))
                    page.set_default_timeout(15000)
                    page.goto(f"{base}#/onboarding/preferences", wait_until="networkidle")
                    page.wait_for_selector("text=Target job titles")

                    warning = page.locator(".preferences-warning-mount .alert-warning")
                    self.assertEqual(warning.count(), 1)
                    warning_text = warning.inner_text().lower()
                    self.assertIn("either", warning_text)
                    self.assertIn("review", warning_text)

                    multi = page.get_by_label("Employment types (optional)")
                    self.assertEqual(multi.evaluate("el => el.tagName"), "SELECT")
                    self.assertTrue(multi.evaluate("el => el.multiple"))
                    self.assertEqual(
                        multi.evaluate(
                            "el => Array.from(el.selectedOptions).map(o => o.value)"
                        ),
                        ["full_time", "either", "Custom Role"],
                    )
                    single = page.get_by_label("Employment type preference (optional)")
                    self.assertEqual(single.evaluate("el => el.tagName"), "SELECT")
                    self.assertFalse(single.evaluate("el => el.multiple"))
                    self.assertEqual(single.input_value(), "contract")
                    self.assertEqual(
                        single.locator("option").evaluate_all(
                            "els => els.map(e => e.value)"
                        ),
                        ["", "full_time", "contract", "either"],
                    )

                    # Saving only the single-select preference preserves the raw list exactly.
                    single.select_option("either")
                    page.get_by_role("button", name="Save preferences").click()
                    page.wait_for_selector("text=Preferences saved and validated.",
                                           timeout=10000)
                    stored = prefs.load_preferences(root)
                    self.assertEqual(stored["employment_type_preference"], "either")
                    self.assertEqual(stored["employment_types"],
                                     ["full-time", "either", "Custom Role"])

                    # Editing the multi-select preserves untouched legacy raw tokens and
                    # leaves the separate single-select preference unchanged.
                    multi.select_option(["full_time", "contract"])
                    page.get_by_role("button", name="Save preferences").click()
                    page.wait_for_selector(".preferences-warning-mount .alert-warning",
                                           state="detached", timeout=10000)
                    stored = prefs.load_preferences(root)
                    self.assertEqual(stored["employment_types"], ["full-time", "contract"])
                    self.assertEqual(stored["employment_type_preference"], "either")
                    self.assertEqual(errors, [])
                    browser.close()

    def test_keyboard_accessibility_category_persistence_and_responsive_layout(self):
        sync_playwright = self._playwright()
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            with serve(root) as base:
                with sync_playwright() as playwright:
                    browser = launch_browser(self, playwright)
                    page = browser.new_page(viewport={"width": 390, "height": 844})
                    page.set_default_timeout(15000)
                    errors = []
                    page.on("pageerror", lambda error: errors.append(str(error)))
                    open_answers(page, base)

                    overflow = page.evaluate("""() => ({
                      doc: document.documentElement.scrollWidth,
                      body: document.body.scrollWidth,
                      win: window.innerWidth,
                    })""")
                    self.assertLessEqual(overflow["doc"], overflow["win"] + 1, overflow)
                    self.assertLessEqual(overflow["body"], overflow["win"] + 1, overflow)

                    # Keyboard radio interaction and accessible labels.
                    bool_card = page.locator(
                        "[data-question-id='work_authorization.legally_authorized']"
                    )
                    yes_radio = bool_card.get_by_role("radio", name="Yes")
                    yes_radio.focus()
                    page.keyboard.press("Space")
                    self.assertTrue(yes_radio.is_checked())

                    # Category toggle works by keyboard and persists across step navigation.
                    first_category = page.locator(".questionnaire-category").first
                    category_id = first_category.get_attribute("data-category-id")
                    toggle = first_category.locator(".questionnaire-category-toggle")
                    body = first_category.locator(".questionnaire-category-body")
                    self.assertEqual(toggle.get_attribute("aria-expanded"), "true")
                    toggle.focus()
                    page.keyboard.press("Enter")
                    self.assertEqual(toggle.get_attribute("aria-expanded"), "false")
                    self.assertTrue(body.is_hidden())
                    page.locator("a[data-onboarding-step='preferences']").click()
                    page.wait_for_selector("text=Target job titles")
                    page.locator("a[data-onboarding-step='answers']").click()
                    page.wait_for_selector("text=Questionnaire progress")
                    first_category = page.locator(
                        f".questionnaire-category[data-category-id='{category_id}']"
                    )
                    toggle = first_category.locator(".questionnaire-category-toggle")
                    body = first_category.locator(".questionnaire-category-body")
                    self.assertEqual(toggle.get_attribute("aria-expanded"), "false")
                    self.assertTrue(body.is_hidden())
                    toggle.focus()
                    page.keyboard.press("Enter")
                    self.assertEqual(toggle.get_attribute("aria-expanded"), "true")
                    self.assertFalse(body.is_hidden())
                    self.assertEqual(errors, [])
                    browser.close()


if __name__ == "__main__":
    unittest.main()
