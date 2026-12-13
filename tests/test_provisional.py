"""Part 3 (jd-quality): no silent drops for unavailable JDs, retries and provisional rows."""
import json
import sys
import unittest
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import patch

import support  # noqa: F401  (isolates JOB_AGENT_DATA_DIR)

sys.path.insert(0, str(support.ROOT / "scripts" / "scan"))
sys.path.insert(0, str(support.ROOT / "scripts" / "runtime"))

import jd_score  # noqa: E402

CONFIG = json.loads((support.ROOT / "config" / "search-profile.json").read_text(encoding="utf-8"))

PROFILE = {
    "have": [{"term": "ADAS"}, {"term": "HIL"}],
    "want": {"excluded_roles": ["architect", "powertrain", "manager", "director"],
             "target_terms": [{"term": "ADAS", "source": "user"}]},
    "vocabulary": {"themes": [{"name": "ADAS/AV validation",
                               "core": [{"term": "ADAS", "weight": 3}], "supporting": []}],
                   "negative": []},
    "aliases": {},
}

GOOD_JD = """About the role
You will validate ADAS and HIL systems for autonomous vehicles every single release cycle.
Responsibilities
Own the validation plan and the HIL rig for ADAS features across the whole programme.
Requirements
Five or more years of ADAS validation experience with HIL and CAN tooling in production.
Basic qualifications
Degree in engineering with hands-on validation work on automotive programmes.
Preferred qualifications
Experience with scenario based testing and simulation for ADAS features is a plus.
"""


def posting(**overrides):
    row = {"title": "ADAS Validation Engineer", "location": "Detroit, MI",
           "posted": date.today().isoformat(), "url": "https://x/1", "company": "Acme",
           "job_id": "1", "key": "acme|1", "adapter": "fixture", "category": "av_adas"}
    row.update(overrides)
    return row


class FakeProvider:
    def __init__(self, status="unavailable", text="", reason="no readable text"):
        self.status, self.text, self.reason = status, text, reason

    def get(self, row):
        return self.status, self.text

    def meta_for(self, row):
        return {"method": "", "attempts": 1, "reason": self.reason}


class ProvisionalTests(unittest.TestCase):
    def evaluate(self, provider=None, **overrides):
        with patch.object(jd_score.discovery, "_duplicate", return_value=(False, False, "")):
            return jd_score.evaluate(posting(**overrides), PROFILE, CONFIG,
                                     provider or FakeProvider())

    def test_clean_title_with_unavailable_jd_is_a_provisional_adjacent(self):
        result = self.evaluate()
        self.assertEqual(result["status"], "candidate")
        self.assertTrue(result["provisional"])
        self.assertEqual(result["tier"], "Adjacent")
        self.assertEqual(result["jd_reason"], "no readable text")

    def test_provisional_is_adjacent_even_with_a_low_score(self):
        result = self.evaluate(title="Validation Engineer")
        self.assertEqual(result["tier"], "Adjacent")

    def test_above_band_title_is_still_rejected(self):
        result = self.evaluate(title="Staff ADAS Validation Engineer")
        self.assertEqual(result["status"], "rejected")
        self.assertEqual(result["reason"], "above band")

    def test_negative_title_is_still_rejected(self):
        result = self.evaluate(title="eAxle Validation Engineer")
        self.assertEqual(result["reason"], "excluded domain (title)")

    def test_non_core_category_is_rejected(self):
        for category in ("semiconductor", "software_tools", "engineering_services"):
            with self.subTest(category=category):
                result = self.evaluate(category=category)
                self.assertEqual(result["status"], "rejected")
                self.assertEqual(result["reason"], "JD unavailable (non-core category)")

    def test_short_reasons_for_the_ui(self):
        self.assertEqual(jd_score.short_jd_reason("HTTP Error 429: Too Many Requests"),
                         "rate limited")
        self.assertEqual(jd_score.short_jd_reason("no URL"), "no URL")
        self.assertEqual(jd_score.short_jd_reason(
            "extraction suspect: page-main: shorter than min_jd_chars (80 < 400)"),
            "no readable text")


class RetryTests(unittest.TestCase):
    def provider(self, name):
        base = Path(support.DATA_DIR) / "retry" / name
        return jd_score.JdProvider(400, 50, cache_dir=base / "cache",
                                   attempts_path=base / "attempts.json")

    def test_retry_upgrades_a_provisional_candidate_when_the_jd_arrives(self):
        row = posting(posted=(date.today() - timedelta(days=2)).isoformat())
        first = self.provider("upgrade")
        with patch.object(jd_score.fetch_jd, "fetch",
                          return_value={"ok": False, "error": "HTTP Error 429: Too Many Requests"}):
            status, _text = first.get(row)
        self.assertEqual(status, "unavailable")
        self.assertEqual(first.meta_for(row)["reason"], "HTTP Error 429: Too Many Requests")

        second = self.provider("upgrade")
        with patch.object(jd_score.fetch_jd, "fetch",
                          return_value={"ok": True, "method": "json-ld", "text": GOOD_JD}):
            status, text = second.get(row)
        self.assertEqual(status, "fetched")
        self.assertIn("HIL rig", text)
        self.assertEqual(second.meta_for(row)["method"], "json-ld")
        self.assertEqual(second.meta_for(row)["attempts"], 2)

    def test_attempts_stop_at_three(self):
        row = posting(posted=(date.today() - timedelta(days=1)).isoformat())
        provider = self.provider("cap")
        with patch.object(jd_score.fetch_jd, "fetch",
                          return_value={"ok": False, "error": "no URL"}) as fetch:
            for _ in range(4):
                provider.get(row)
        self.assertEqual(fetch.call_count, 3)
        self.assertEqual(provider.meta_for(row)["reason"], "retry limit (3 attempts)")

    def test_no_retry_after_fourteen_days(self):
        row = posting(posted=(date.today() - timedelta(days=20)).isoformat())
        first = self.provider("window")
        with patch.object(jd_score.fetch_jd, "fetch",
                          return_value={"ok": False, "error": "timeout"}):
            first.get(row)
        second = self.provider("window")
        with patch.object(jd_score.fetch_jd, "fetch") as fetch:
            status, _text = second.get(row)
        self.assertEqual(status, "unavailable")
        fetch.assert_not_called()
        self.assertEqual(second.meta_for(row)["reason"], "outside retry window")


if __name__ == "__main__":
    unittest.main()
