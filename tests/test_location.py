"""Part 3: location gates, JD location check and first-seen dates."""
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
import jd_scan  # noqa: E402

CONFIG = json.loads((support.ROOT / "config" / "search-profile.json").read_text(encoding="utf-8"))
PROFILE = {
    "have": [{"term": "ADAS"}, {"term": "HIL"}, {"term": "Python"}, {"term": "validation"}],
    "want": {"excluded_roles": ["architect", "powertrain"],
             "target_terms": [{"term": "ADAS", "source": "user"},
                              {"term": "validation", "source": "user"}]},
    "vocabulary": {"themes": [
        {"name": "ADAS/AV validation", "core": [{"term": "ADAS", "weight": 3}],
         "supporting": []},
        {"name": "HIL/SIL", "core": [{"term": "HIL", "weight": 3}], "supporting": []},
        {"name": "validation-led integration", "core": [{"term": "validation", "weight": 3}],
         "supporting": []}], "negative": ["powertrain", "battery", "charging"]},
    "aliases": {},
}
HERZLIYA_JD = "Location: Herzliya, Israel. HIL validation of ADAS ECUs."
US_JD = "Location: Detroit, Michigan. HIL validation of ADAS ECUs."


def posting(**overrides):
    row = {"title": "ADAS Validation Engineer", "location": "Detroit, MI",
           "posted": date.today().isoformat(), "url": "https://x/1", "company": "Acme",
           "job_id": "1", "key": "acme|1", "adapter": "fixture"}
    row.update(overrides)
    return row


class FakeProvider:
    def __init__(self, text=US_JD):
        self.text = text

    def get(self, row):
        return "fetched", self.text


class LocationGateTests(unittest.TestCase):
    def test_listing_gate_acceptance_cases(self):
        cases = {
            "": (True, True),
            "Remote": (True, True),
            "Detroit, MI": (True, False),
            "Sunnyvale, CA": (True, False),
            "United States": (True, False),
            "Paris, Texas": (True, False),
            "New Mexico": (True, False),
            "Berlin, Germany": (False, False),
            "Herzliya, Israel": (False, False),
            "Toronto, Canada": (False, False),
        }
        for location, (allowed, unknown) in cases.items():
            with self.subTest(location=location):
                got_allowed, got_unknown, reason = jd_score.location_gate(location)
                self.assertEqual((got_allowed, got_unknown), (allowed, unknown))
                if not allowed:
                    self.assertEqual(reason, "non-US (listing)")

    def test_jd_gate_herzliya_mixed_and_us(self):
        self.assertEqual(jd_score.jd_location_gate(HERZLIYA_JD),
                         (False, False, "non-US (JD)"))
        self.assertEqual(jd_score.jd_location_gate("Location: Paris, Texas, United States."),
                         (True, True, ""))
        self.assertEqual(jd_score.jd_location_gate("Location: London, UK and Austin, TX."),
                         (True, True, ""))
        self.assertEqual(jd_score.jd_location_gate(US_JD), (True, False, ""))


class EvaluateLocationDateTests(unittest.TestCase):
    def evaluate(self, row=None, provider=None, first_seen=None):
        with patch.object(jd_score.discovery, "_duplicate", return_value=(False, False, "")):
            return jd_score.evaluate(row or posting(), PROFILE, CONFIG,
                                     provider or FakeProvider(), first_seen=first_seen)

    def test_listing_says_us_but_jd_is_israel(self):
        result = self.evaluate(row=posting(location="United States"),
                               provider=FakeProvider(HERZLIYA_JD))
        self.assertEqual(result["status"], "rejected")
        self.assertEqual(result["reason"], "non-US (JD)")

    def test_blank_location_with_a_us_jd_is_kept_and_flagged(self):
        result = self.evaluate(row=posting(location=""))
        self.assertEqual(result["status"], "candidate")
        self.assertTrue(result["location_unknown"])

    def test_plain_remote_is_kept_and_flagged(self):
        result = self.evaluate(row=posting(location="Remote"))
        self.assertEqual(result["status"], "candidate")
        self.assertTrue(result["location_unknown"])

    def test_missing_date_uses_first_seen(self):
        first_seen = (date.today() - timedelta(days=2)).isoformat()
        result = self.evaluate(row=posting(posted=""), first_seen={"acme|1": first_seen})
        self.assertEqual(result["status"], "candidate")
        self.assertEqual(result["date_source"], "first_seen")
        self.assertEqual(result["posted"], first_seen)

    def test_missing_date_without_first_seen_is_not_rejected(self):
        result = self.evaluate(row=posting(posted=""))
        self.assertEqual(result["status"], "candidate")
        self.assertEqual(result["date_source"], "first_seen")
        self.assertEqual(result["posted"], "")

    def test_rejection_counts_carry_both_reasons(self):
        raw = [
            {"title": "ADAS Validation Engineer", "location": "Bangalore, India",
             "posted": date.today().isoformat(), "url": "https://x/india"},
            {"title": "HIL Validation Engineer", "location": "United States",
             "posted": date.today().isoformat(), "url": "https://x/israel"},
            {"title": "ADAS Test Engineer", "location": "Detroit, MI",
             "posted": date.today().isoformat(), "url": "https://x/us"},
        ]

        class ByUrl(FakeProvider):
            def get(self, row):
                return ("fetched", HERZLIYA_JD if row["url"].endswith("/israel") else US_JD)

        with patch.object(jd_scan.fresh_scan, "BOARDS", {"fixture": [{"type": "fixture"}]}), \
             patch.object(jd_scan.fresh_scan, "BOARD_FIXES", {}), \
             patch.object(jd_scan.fresh_scan, "fetch_board", return_value=raw), \
             patch.object(jd_score.discovery, "_duplicate", return_value=(False, False, "")):
            entry = jd_scan.scan_board({"key": "fixture", "name": "Fixture"}, PROFILE,
                                       CONFIG, ByUrl(), set(), 7, False, {})

        self.assertEqual(entry["rejection_counts"].get("non-US (listing)"), 1)
        self.assertEqual(entry["rejection_counts"].get("non-US (JD)"), 1)
        self.assertEqual(len(entry["candidates"]), 1)


if __name__ == "__main__":
    unittest.main()
