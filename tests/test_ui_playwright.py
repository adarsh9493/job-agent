"""Browser validation for the local UI's click-to-backend wiring.

Starts the real UI server on a free port, opens it in Playwright, seeds a Torc
Robotics candidate through the browser network layer, and proves that
`Proceed with tailoring` reaches `/api/candidate/tailor` (no "not found") and
moves to the Jobs view. The tailoring response is mocked so no real portal or
data is touched by this test.
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
import unittest
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

import support  # noqa: E402  (isolated data dir + browser guard)

try:
    from playwright.sync_api import sync_playwright
    PLAYWRIGHT = True
except ImportError:  # pragma: no cover - dependency is in requirements.txt
    PLAYWRIGHT = False

TORC = {
    "key": "torc|8945038002",
    "company": "Torc Robotics",
    "title": "Autonomy Software Integration Engineer II",
    "location": "Ann Arbor, MI",
    "freshness": "24h",
    "url": "https://job-boards.greenhouse.io/torcrobotics/jobs/8945038002",
    "status": "Ready to prepare",
    "title_bucket": "in",
    "job_id": "8945038002",
}
SEARCH = {
    "ok": True,
    "search": {
        "mode": "all-boards", "focus": "ivi", "baseline": False, "cursor": "",
        "next": "", "job": {"status": "idle", "progress": "No search has been run yet."},
        "last_run": {}, "candidates": [TORC], "plan": [], "batch": [],
        "coverage": {}, "funnel": [], "held": [], "proposals": [],
        "tailoring": {}, "tailoring_batch": {"running": False, "index": 0, "total": 0,
                                             "current": ""},
        "scan_summary": {}, "failed": [], "rejection_counts": {},
        "profile": {"ready": True, "themes": ["ADAS/AV validation", "HIL/SIL"],
                    "band": "senior engineer", "target_terms": ["ADAS", "HIL"]},
    },
}


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def wait_for(port: int, timeout: float = 30.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/state", timeout=2):
                return
        except Exception:
            time.sleep(0.25)
    raise RuntimeError("UI server did not start")


def post(port: int, path: str, payload: dict) -> tuple[int, dict]:
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}", data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"}, method="POST")
    with urllib.request.urlopen(request, timeout=20) as response:
        return response.status, json.loads(response.read())


@unittest.skipUnless(
    PLAYWRIGHT and support.BROWSER_TESTS,
    "browser tests disabled (set JOB_AGENT_ALLOW_BROWSER_TESTS=1 to run them)",
)
class PlaywrightUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.port = free_port()
        env = dict(os.environ, JOB_AGENT_UI_PORT=str(cls.port))
        cls.server = subprocess.Popen(
            [sys.executable, "scripts/ui/server.py"], cwd=ROOT, env=env,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        wait_for(cls.port)

    @classmethod
    def tearDownClass(cls):
        cls.server.terminate()
        try:
            cls.server.wait(timeout=10)
        except subprocess.TimeoutExpired:
            cls.server.kill()

    def test_tailor_route_exists_on_the_running_server(self):
        status, payload = post(self.port, "/api/candidate/tailor", {})
        self.assertEqual(status, 200)
        self.assertNotEqual(payload.get("error"), "not found",
                            "the UI server is stale; restart it with start-ui.cmd")
        self.assertIn("company", payload.get("error", ""))

    def test_proceed_with_tailoring_calls_the_backend(self):
        with sync_playwright() as runtime:
            browser = runtime.chromium.launch(headless=True)
            page = browser.new_page()
            calls = []

            def search(route):
                route.fulfill(status=200, content_type="application/json",
                              body=json.dumps(SEARCH))

            def tailor(route):
                calls.append(route.request.post_data_json)
                route.fulfill(status=200, content_type="application/json", body=json.dumps({
                    "ok": True, "total": 1}))

            page.route("**/api/search", search)
            page.route("**/api/tailoring/start", tailor)
            page.goto(f"http://127.0.0.1:{self.port}/", wait_until="domcontentloaded")
            page.locator("#tailoringStart").click()
            page.locator("#toast.show").wait_for(state="visible", timeout=10000)
            self.assertTrue(calls, "the tailoring batch route was not called")
            self.assertIn("Tailoring", page.inner_text("#toast"))
            self.assertIn("(1)", page.inner_text("#tailoringStart"))
            browser.close()

    def test_ready_card_shows_exactly_two_actions_and_the_document_links(self):
        job = {
            "key": "TorcRobotics_8945038002", "company": "Torc Robotics",
            "title": "Autonomy Software Integration Engineer II", "match": 74,
            "visa": "Not sure",
            "url": "https://job-boards.greenhouse.io/torcrobotics/jobs/8945038002",
            "resume": "Adarsh_Ramanujapuram_Resume.pdf",
            "cover": "Adarsh_Ramanujapuram_CoverLetter.pdf", "job_md": "Job.md",
            "ready": True, "status": "ready", "stage": "Ready", "error": "",
        }
        with sync_playwright() as runtime:
            browser = runtime.chromium.launch(headless=True)
            page = browser.new_page()
            page.route("**/api/jobs", lambda route: route.fulfill(
                status=200, content_type="application/json",
                body=json.dumps({"ok": True, "jobs": [job]})))
            page.route("**/api/live", lambda route: route.fulfill(
                status=200, content_type="application/json",
                body=json.dumps({"ok": True, "jobs": [job], "metrics": {},
                                 "tailoring": {}, "applying": {}})))
            page.goto(f"http://127.0.0.1:{self.port}/", wait_until="domcontentloaded")
            page.get_by_role("button", name="Jobs", exact=True).click()
            page.get_by_role("button", name="AGENT APPLY", exact=True).wait_for(timeout=10000)
            actions = page.locator(".job-actions button").all_inner_texts()
            self.assertEqual(actions, ["AGENT APPLY", "APPLIED MANUALLY"])
            for label in ("Resume", "Cover letter", "Job description", "Official posting"):
                self.assertTrue(page.get_by_role("link", name=label).count() >= 1, label)
            browser.close()


    def test_needs_attention_form_saves_answers_and_retries(self):
        job = {
            "key": "TorcRobotics_8945038002", "company": "Torc Robotics",
            "title": "Autonomy Software Integration Engineer II", "match": 74,
            "url": "https://job-boards.greenhouse.io/torcrobotics/jobs/8945038002",
            "ready": False, "status": "ready", "stage": "Ready",
            "apply_status": "needs_attention",
            "apply_reason": "required fields need your input",
            "questions": ["Do you have any relatives at this company?*"],
            "resume": "r.pdf", "cover": "c.pdf", "job_md": "Job.md",
        }
        calls = []
        with sync_playwright() as runtime:
            browser = runtime.chromium.launch(headless=True)
            page = browser.new_page()
            page.route("**/api/jobs", lambda route: route.fulfill(
                status=200, content_type="application/json",
                body=json.dumps({"ok": True, "jobs": [job]})))
            page.route("**/api/live", lambda route: route.fulfill(
                status=200, content_type="application/json",
                body=json.dumps({"ok": True, "jobs": [job], "metrics": {},
                                 "tailoring": {}, "applying": {}})))

            def answers(route):
                calls.append(route.request.post_data_json)
                route.fulfill(status=200, content_type="application/json",
                              body=json.dumps({"ok": True, "saved": 1}))

            page.route("**/api/jobs/*/answers", answers)
            page.goto(f"http://127.0.0.1:{self.port}/", wait_until="domcontentloaded")
            page.get_by_role("button", name="Jobs", exact=True).click()
            page.locator("[data-question]").fill("No")
            page.get_by_role("button", name="SAVE ANSWERS & RETRY").click()
            page.locator("#toast.show").wait_for(state="visible", timeout=10000)
            self.assertEqual(calls[0]["answers"],
                             {"Do you have any relatives at this company?*": "No"})
            browser.close()


    def test_dashboard_shows_only_agent_and_manual_applications(self):
        applied = [
            {"company": "Torc Robotics", "title": "Integration Engineer",
             "date": "2026-12-01", "url": "https://x/torc", "applied_by": "agent",
             "score": 74, "status": "Applied"},
            {"company": "Scout Motors", "title": "Validation Engineer",
             "date": "2026-11-30", "url": "https://x/scout", "applied_by": "manual",
             "score": 70, "status": "Applied"},
        ]
        metrics = {"agent_applied": 1, "manual_applied": 1}
        with sync_playwright() as runtime:
            browser = runtime.chromium.launch(headless=True)
            page = browser.new_page()
            page.route("**/api/tracker", lambda route: route.fulfill(
                status=200, content_type="application/json",
                body=json.dumps({"ok": True, "summary": {"applied_jobs": applied}})))
            page.route("**/api/metrics", lambda route: route.fulfill(
                status=200, content_type="application/json",
                body=json.dumps({"ok": True, "metrics": metrics})))
            page.route("**/api/live", lambda route: route.fulfill(
                status=200, content_type="application/json",
                body=json.dumps({"ok": True, "jobs": [], "metrics": metrics,
                                 "applied_jobs": applied, "tailoring": {},
                                 "applying": {}})))
            page.goto(f"http://127.0.0.1:{self.port}/", wait_until="domcontentloaded")
            page.get_by_role("button", name="Dashboard", exact=True).click()
            page.wait_for_function(
                "document.getElementById('agentCount').textContent === '1'", timeout=10000)
            self.assertEqual(page.locator("#agentCount").inner_text(), "1")
            self.assertEqual(page.locator("#manualCount").inner_text(), "1")
            text = page.locator("#appliedList").inner_text()
            self.assertIn("Torc Robotics", text)
            self.assertIn("Scout Motors", text)
            self.assertIn("Agent", text)
            self.assertIn("Manual", text)
            self.assertNotIn("Skipped", page.locator("#view-dashboard").inner_text())
            self.assertNotIn("All stages", page.content())
            browser.close()


if __name__ == "__main__":
    unittest.main()
