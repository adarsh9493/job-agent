"""Part 1 (jd-quality): JD text quality, extraction order, retries and availability fixes."""
import email.message
import json
import sys
import unittest
import urllib.error
from datetime import date
from pathlib import Path
from unittest.mock import patch

import support  # noqa: F401  (isolates JOB_AGENT_DATA_DIR)

sys.path.insert(0, str(support.ROOT / "scripts" / "scan"))
sys.path.insert(0, str(support.ROOT / "scripts" / "runtime"))

import fetch_jd  # noqa: E402
import fresh_scan  # noqa: E402
import jd_score  # noqa: E402

CONFIG = json.loads((support.ROOT / "config" / "search-profile.json").read_text(encoding="utf-8"))

GOOD_JD = """About the role
You will build and run HIL validation for ADAS software on our autonomous vehicle platform.
Responsibilities
Own the test plan for the perception and sensor validation pipeline across the release train.
Requirements
Five or more years of experience validating embedded software with CAN, CANoe and Python.
Basic qualifications
Bachelor's degree in computer science or a related engineering discipline is required.
Preferred qualifications
Experience with ISO 26262 functional safety and SOTIF scenario based testing is a plus.
"""

SHORT_JD = "Great role. Apply now."

COOKIE_PAGE = """<html><body>
<div class="cookie-banner">We use cookies. Accept all cookies to continue.</div>
<div class="page-nav">Home Jobs Toggle navigation Sign in Log in</div>
<div class="job-body"><p>Build tests.</p></div>
<footer>Privacy policy</footer>
</body></html>"""


class QualityTests(unittest.TestCase):
    def test_good_jd_passes(self):
        ok, reasons = jd_score.jd_quality(GOOD_JD)
        self.assertTrue(ok, reasons)

    def test_short_text_is_suspect(self):
        ok, reasons = jd_score.jd_quality(SHORT_JD)
        self.assertFalse(ok)
        self.assertTrue(any("min_jd_chars" in reason for reason in reasons))

    def test_two_boilerplate_markers_in_the_head_are_suspect(self):
        text = "Cookie settings. Accept all cookies. " + GOOD_JD
        ok, reasons = jd_score.jd_quality(text)
        self.assertFalse(ok)
        self.assertTrue(any(reason.startswith("boilerplate:") for reason in reasons))

    def test_no_sections_and_few_long_sentences(self):
        text = ("This single paragraph has enough words to count as one long sentence here. "
                "Aaa bbb ccc ddd eee fff ggg hhh iii jjj kkk lll. " + "x. " * 200)
        ok, reasons = jd_score.jd_quality(text)
        self.assertFalse(ok)
        self.assertTrue(any(reason.startswith("no sections") for reason in reasons))


class ExtractionOrderTests(unittest.TestCase):
    def fetch(self, url="https://boards.greenhouse.io/acme/jobs/1", kind="greenhouse",
              api_payload=None, markup=""):
        def fake_json(_url):
            if api_payload is None:
                raise ValueError("api unavailable")
            return api_payload

        with patch.object(fetch_jd, "get_json", fake_json), \
             patch.object(fetch_jd, "get", return_value=markup):
            return fetch_jd.fetch(url, kind)

    def test_api_wins_when_the_text_is_good(self):
        payload = {"title": "ADAS Validation Engineer", "content": f"<p>{GOOD_JD}</p>"}
        result = self.fetch(api_payload=payload)
        self.assertTrue(result["ok"])
        self.assertEqual(result["method"], "api")
        self.assertIn("HIL validation", result["text"])

    def test_short_api_text_falls_through_to_json_ld(self):
        payload = {"title": "ADAS Validation Engineer", "content": "<p>Too short.</p>"}
        markup = ('<html><head><script type="application/ld+json">'
                  + json.dumps({"@type": "JobPosting", "title": "ADAS Validation Engineer",
                                "description": f"<p>{GOOD_JD}</p>"})
                  + "</script></head><body>chrome</body></html>")
        result = self.fetch(api_payload=payload, markup=markup)
        self.assertTrue(result["ok"])
        self.assertEqual(result["method"], "json-ld")

    def test_page_json_is_used_when_json_ld_is_absent(self):
        markup = ('<html><body><script type="application/json">'
                  + json.dumps({"props": {"job": {"description": GOOD_JD}}})
                  + "</script></body></html>")
        result = self.fetch(markup=markup)
        self.assertTrue(result["ok"])
        self.assertEqual(result["method"], "page-json")

    def test_page_main_drops_chrome(self):
        markup = ("<html><head><title>ADAS Validation Engineer</title></head><body>"
                  + COOKIE_PAGE.replace("Build tests.", GOOD_JD.replace("\n", "<br>"))
                  + "</body></html>")
        result = self.fetch(markup=markup)
        self.assertTrue(result["ok"])
        self.assertEqual(result["method"], "page-main")
        self.assertNotIn("cookie", result["text"].lower())
        self.assertNotIn("toggle navigation", result["text"].lower())
        self.assertIn("HIL validation", result["text"])

    def test_every_method_failing_marks_it_suspect(self):
        result = self.fetch(markup=COOKIE_PAGE)
        self.assertFalse(result["ok"])
        self.assertIn("extraction suspect", result["error"])


class RetryTests(unittest.TestCase):
    def test_429_waits_for_retry_after_and_retries(self):
        headers = email.message.Message()
        headers["Retry-After"] = "12"
        error = urllib.error.HTTPError("https://x.test/job", 429, "Too Many Requests",
                                       headers, None)
        calls = {"n": 0}

        class FakeResponse:
            headers = email.message.Message()

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return b"<html>ok</html>"

        def fake_urlopen(request, timeout=None):
            calls["n"] += 1
            if calls["n"] == 1:
                raise error
            return FakeResponse()

        with patch.object(fetch_jd.urllib.request, "urlopen", fake_urlopen), \
             patch.object(fetch_jd.time, "sleep") as sleep:
            text = fetch_jd.get("https://x.test/job")
        self.assertEqual(text, "<html>ok</html>")
        self.assertEqual(calls["n"], 2)
        sleep.assert_called_once_with(12.0)

    def test_retry_after_is_capped_and_absent_waits_ten_seconds(self):
        headers = email.message.Message()
        headers["Retry-After"] = "600"
        error = urllib.error.HTTPError("https://x.test/job", 503, "Unavailable",
                                       headers, None)
        calls = {"n": 0}

        class FakeResponse:
            headers = email.message.Message()

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return b"ok"

        def fake_urlopen(request, timeout=None):
            calls["n"] += 1
            if calls["n"] <= 2:
                raise error
            return FakeResponse()

        with patch.object(fetch_jd.urllib.request, "urlopen", fake_urlopen), \
             patch.object(fetch_jd.time, "sleep") as sleep:
            fetch_jd.get("https://x.test/job")
        self.assertEqual(calls["n"], 3)
        self.assertEqual([call.args[0] for call in sleep.call_args_list], [30.0, 30.0])

        calls["n"] = 0
        with patch.object(fetch_jd.urllib.request, "urlopen", fake_urlopen), \
             patch.object(fetch_jd.time, "sleep") as sleep:
            fetch_jd.get("https://x.test/job")
        self.assertEqual(calls["n"], 3)
        self.assertEqual([call.args[0] for call in sleep.call_args_list], [30.0, 30.0])

    def test_absent_retry_after_waits_ten_seconds(self):
        error = urllib.error.HTTPError("https://y.test/job", 429, "Too Many Requests",
                                       email.message.Message(), None)
        calls = {"n": 0}

        class FakeResponse:
            headers = email.message.Message()

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

            def read(self):
                return b"ok"

        def fake_urlopen(request, timeout=None):
            calls["n"] += 1
            if calls["n"] == 1:
                raise error
            return FakeResponse()

        with patch.object(fetch_jd.urllib.request, "urlopen", fake_urlopen), \
             patch.object(fetch_jd.time, "sleep") as sleep:
            fetch_jd.get("https://y.test/job")
        sleep.assert_called_once_with(10.0)


class AvailabilityFixTests(unittest.TestCase):
    def test_bosch_listing_url_is_built_from_the_posting_id(self):
        payload = {"content": [{"id": "744000166757109", "name": "Test Engineer",
                                "location": {"city": "Auburn Hills", "country": "us"},
                                "releasedDate": "2026-12-12T00:00:00Z"}]}
        with patch.object(fresh_scan, "http_json", return_value=payload):
            jobs = fresh_scan.fetch_board({"type": "smartrecruiters", "token": "BoschGroup"})
        self.assertEqual(jobs[0]["url"],
                         "https://jobs.smartrecruiters.com/BoschGroup/744000166757109")

    def test_ashby_description_is_passed_through_to_the_posting(self):
        board = {"jobs": [{"title": "Sensor Validation Engineer", "location": "Pittsburgh",
                           "publishedAt": "2026-12-10", "jobUrl": "https://x/1",
                           "descriptionPlain": GOOD_JD}]}
        with patch.object(fresh_scan, "http_json", return_value=board):
            jobs = fresh_scan.fetch_board({"type": "ashby", "token": "ouster"})
        posting = fresh_scan.normalize_posting(jobs[0], "Ouster", "ouster", "ashby")
        self.assertIn("HIL validation", posting["description"])

    def test_listing_description_short_circuits_the_fetch(self):
        provider = jd_score.JdProvider(400, 10, cache_dir=Path(support.DATA_DIR) / "cache",
                                       attempts_path=Path(support.DATA_DIR) / "attempts.json")
        posting = {"key": "acme|1", "url": "https://x/1", "description": GOOD_JD}
        with patch.object(jd_score.fetch_jd, "fetch") as fetch:
            status, text = provider.get(posting)
        self.assertEqual(status, "listing")
        fetch.assert_not_called()
        self.assertEqual(provider.meta_for(posting)["method"], "api")

    def test_provider_never_reports_fetched_for_suspect_text(self):
        provider = jd_score.JdProvider(400, 10, cache_dir=Path(support.DATA_DIR) / "cache2",
                                       attempts_path=Path(support.DATA_DIR) / "attempts2.json")
        posting = {"key": "acme|2", "url": "https://x/2", "description": "",
                   "adapter": "fixture", "posted": date.today().isoformat()}
        with patch.object(jd_score.fetch_jd, "fetch",
                          return_value={"ok": True, "method": "page-main",
                                        "text": "Too short."}):
            status, text = provider.get(posting)
        self.assertEqual(status, "unavailable")
        self.assertEqual(text, "")
        self.assertIn("extraction suspect", provider.meta_for(posting)["reason"])


if __name__ == "__main__":
    unittest.main()
