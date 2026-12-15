"""Optional real-browser smoke test for the local UI (skips when Chromium is unavailable)."""
from __future__ import annotations

import os
import sys
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

ROOT = Path(__file__).resolve().parents[1]
for sub in ("scripts", "scripts/runtime"):
    path = str(ROOT / sub)
    if path not in sys.path:
        sys.path.insert(0, path)

import ui_server  # noqa: E402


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
                    page.wait_for_selector("text=Answer Bank", timeout=10000)
                    page.locator("input[placeholder^='e.g., Will you require']").fill(
                        "Willing to relocate?"
                    )
                    page.locator("textarea[placeholder='Your answer']").fill("Yes")
                    page.get_by_role("button", name="Add answer").click()
                    page.wait_for_selector("text=needs review", timeout=5000)
                    page.get_by_role("button", name="Approve").first.click()
                    page.wait_for_selector("text=approved", timeout=5000)
                    page.get_by_role("button", name="Continue to preferences").click()
                    page.wait_for_selector("text=Target job titles", timeout=10000)
                    page.get_by_role("button", name="Continue to readiness").click()
                    page.wait_for_selector("text=Profile readiness", timeout=10000)
                    page.wait_for_selector("text=Enter Job Agent", timeout=10000)
                    page.get_by_role("button", name="Enter Job Agent").click()
                    page.wait_for_selector("text=Dashboard", timeout=5000)
                    self.assertIn("Phase 8", page.content())
                    page.get_by_role("button", name="Answer Bank").click()
                    page.wait_for_selector("text=Willing to relocate?")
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


if __name__ == "__main__":
    unittest.main()
