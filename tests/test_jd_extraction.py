"""Part 6 item 1: page-main chrome removal must not delete a long job-text wrapper."""
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import support  # noqa: F401  (isolates JOB_AGENT_DATA_DIR)

sys.path.insert(0, str(support.ROOT / "scripts" / "scan"))

import fetch_jd  # noqa: E402


def fixture(name: str) -> str:
    return (support.FIXTURES / name).read_text(encoding="utf-8")


class WrapperTests(unittest.TestCase):
    def extract(self, name: str):
        markup = fixture(name)
        with patch.object(fetch_jd, "get_json", side_effect=ValueError("no api")), \
             patch.object(fetch_jd, "get", return_value=markup):
            return fetch_jd.fetch("https://jobs.paccar.com/job/x/1/", "company-site")

    def test_long_cookie_wrapper_keeps_the_job_text(self):
        result = self.extract("paccar_wrapper.html")
        self.assertTrue(result["ok"], result.get("error"))
        self.assertEqual(result["method"], "page-main")
        text = result["text"]
        self.assertIn("Responsibilities", text)
        self.assertIn("Requirements", text)
        self.assertIn("Own the electrical validation plan", text)
        self.assertNotIn("We use cookies to offer you the best possible website experience", text)
        self.assertNotIn("Toggle navigation", text)
        ok, reasons = fetch_jd.jd_quality.jd_quality(text) if fetch_jd.jd_quality else (True, [])
        self.assertTrue(ok, reasons)

    def test_short_sibling_banner_is_still_removed(self):
        result = self.extract("cookie_sibling.html")
        self.assertTrue(result["ok"], result.get("error"))
        self.assertIn("Responsibilities", result["text"])
        self.assertNotIn("We use cookies", result["text"])

    def test_long_modal_is_removed_because_of_the_role(self):
        result = self.extract("modal_dialog.html")
        self.assertTrue(result["ok"], result.get("error"))
        self.assertIn("Responsibilities", result["text"])
        self.assertNotIn("long legal notice about data processing", result["text"])

    def test_empty_202_response_is_unavailable_with_a_clear_reason(self):
        # Waymo's CloudFront answers 202 with Content-Length 0 when it throttles us.
        with patch.object(fetch_jd, "get_json", side_effect=ValueError("no api")), \
             patch.object(fetch_jd, "get", return_value=""):
            result = fetch_jd.fetch("https://careers.withwaymo.com/jobs?gh_jid=8472088",
                                    "company-site")
        self.assertFalse(result["ok"])
        self.assertEqual(result["method"], "")
        self.assertIn("no readable JD text on the page", result["error"])

    def test_threshold_comes_from_config(self):
        scan = json.loads((support.ROOT / "config" / "search-profile.json")
                          .read_text(encoding="utf-8"))["scan"]
        self.assertEqual(scan["page_main_chrome_max_chars"], 1500)
        self.assertEqual(fetch_jd.MainText().chrome_max, 1500)


if __name__ == "__main__":
    unittest.main()
