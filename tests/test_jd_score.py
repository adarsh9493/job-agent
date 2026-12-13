"""Part G11: scoring tiers, penalties, limited evidence and provisional JDs."""
import json
import sys
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

import support  # noqa: F401  (isolates JOB_AGENT_DATA_DIR)

sys.path.insert(0, str(support.ROOT / "scripts" / "scan"))
sys.path.insert(0, str(support.ROOT / "scripts" / "runtime"))

import jd_score  # noqa: E402

CONFIG = json.loads((support.ROOT / "config" / "search-profile.json").read_text(encoding="utf-8"))
SCORING = CONFIG["scoring"]

PROFILE = {
    "have": [{"term": "ADAS"}, {"term": "HIL"}, {"term": "Python"}, {"term": "CANoe"},
             {"term": "validation"}, {"term": "ISO 26262 Functional Safety Awareness"}],
    "want": {
        "excluded_roles": ["architect", "powertrain", "manager", "director"],
        "target_terms": [{"term": "ADAS", "source": "user"},
                         {"term": "validation", "source": "user"},
                         {"term": "sensor fusion", "source": "suggested"}],
    },
    "vocabulary": {
        "themes": [
            {"name": "ADAS/AV validation",
             "core": [{"term": "ADAS", "weight": 3}, {"term": "sensor fusion", "weight": 3}],
             "supporting": [{"term": "lidar", "weight": 1}]},
            {"name": "HIL/SIL",
             "core": [{"term": "HIL", "weight": 3}],
             "supporting": [{"term": "CANoe", "weight": 1}]},
            {"name": "test automation",
             "core": [{"term": "Python", "weight": 3}], "supporting": []},
            {"name": "validation-led integration",
             "core": [{"term": "validation", "weight": 3}], "supporting": []},
        ],
        "negative": ["powertrain", "battery", "charging"],
    },
    "aliases": {"CAN FD": "CAN-FD"},
}

STRONG_JD = """Requirements:
- ADAS validation experience
- HIL testing with Python and CANoe
- ISO 26262 awareness
"""


def today() -> str:
    return date.today().isoformat()


def posting(**overrides):
    row = {"title": "ADAS Validation Engineer", "location": "Detroit, MI",
           "posted": today(), "url": "https://x/1", "company": "Acme",
           "job_id": "1", "key": "acme|1", "adapter": "fixture"}
    row.update(overrides)
    return row


class FakeProvider:
    def __init__(self, status="fetched", text=STRONG_JD):
        self.status, self.text = status, text

    def get(self, row):
        return self.status, self.text


class ScoringTests(unittest.TestCase):
    def evaluate(self, row=None, provider=None, duplicate_index=None):
        with patch.object(jd_score.discovery, "_duplicate",
                          return_value=(False, False, "")):
            return jd_score.evaluate(row or posting(), PROFILE, CONFIG,
                                     provider or FakeProvider(), duplicate_index)

    def test_strong_tier_on_a_matching_jd(self):
        result = self.evaluate()
        self.assertEqual(result["status"], "candidate")
        self.assertEqual(result["tier"], "Strong")
        self.assertEqual(result["alignment"], 100.0)
        self.assertGreaterEqual(result["overlap"], 60.0)

    def test_negative_vocabulary_penalty(self):
        jd = "Requirements:\n- ADAS validation\n- powertrain, battery, charging systems\n"
        result = jd_score.score_text("ADAS Validation Engineer", jd, PROFILE, SCORING)
        self.assertIn("negative-vocabulary", result["penalties"])

    def test_seniority_penalty(self):
        base = jd_score.score_text("ADAS Validation Engineer", STRONG_JD, PROFILE, SCORING)
        senior = jd_score.score_text("Principal ADAS Validation Engineer", STRONG_JD,
                                     PROFILE, SCORING)
        self.assertIn("seniority", senior["penalties"])
        self.assertEqual(base["score"] - senior["score"], 20)

    def test_no_requirement_terms_is_limited_evidence(self):
        result = jd_score.score_text("ADAS Validation Engineer", "We build robots.",
                                     PROFILE, SCORING)
        self.assertIsNone(result["overlap"])
        self.assertTrue(result["limited_evidence"])

    def test_unavailable_jd_is_provisional_and_capped_at_adjacent(self):
        result = self.evaluate(provider=FakeProvider(status="unavailable", text=""))
        self.assertEqual(result["status"], "candidate")
        self.assertTrue(result["provisional"])
        self.assertEqual(result["tier"], "Adjacent")

    def test_skipped_key_never_reaches_scoring(self):
        result = self.evaluate(duplicate_index={"acme|1"})
        self.assertEqual(result["status"], "rejected")
        self.assertEqual(result["reason"], "skipped-by-user")

    def test_title_gate_rejects_excluded_roles_and_pure_integration(self):
        self.assertTrue(jd_score.title_gate("Systems Architect", PROFILE).startswith("exclude:"))
        self.assertEqual(jd_score.title_gate("Controller Integration Engineer", PROFILE),
                         "title-not-test")
        self.assertEqual(jd_score.title_gate("Systems Test Engineer", PROFILE), "")

    def test_tier_boundaries(self):
        cases = [
            ((55, 50, 60), "Strong"),
            ((54.9, 50, 60), "Stretch"),
            ((55, 49.9, 60), "Stretch"),
            ((55, None, 60), "Stretch"),
            ((55, None, 59.9), "Adjacent"),
            ((40, None, 60), "Stretch"),
            ((39.9, 80, 60), "near_miss"),
            ((40, 0, 59.9), "Adjacent"),
            ((39.9, 0, 59.9), "near_miss"),
            ((30, 0, 10), "near_miss"),
            ((29.9, 0, 10), "rejected"),
            ((70, 10, 100), "Stretch"),
        ]
        for (score, overlap, alignment), expected in cases:
            with self.subTest(score=score, overlap=overlap, alignment=alignment):
                self.assertEqual(
                    jd_score.tier_for(score, overlap, alignment, SCORING), expected)

    def test_provisional_is_capped_at_adjacent_even_with_a_strong_title(self):
        result = self.evaluate(
            row=posting(title="ADAS HIL Python validation CANoe"),
            provider=FakeProvider(status="unavailable", text=""))
        self.assertTrue(result["provisional"])
        self.assertEqual(result["tier"], "Adjacent")
        self.assertGreaterEqual(result["alignment"], 60.0)

    def test_near_miss_is_its_own_status(self):
        # Part 2 (jd-quality): overlap needs at least three requirement terms, so the fixture
        # keeps the vocabulary words in the body and lists three uncovered requirements.
        jd = ("Our validation team uses Python and CANoe.\nRequirements:\n"
              "- Kubernetes\n- Terraform\n- Ansible\n")
        result = self.evaluate(provider=FakeProvider(text=jd))
        self.assertEqual(result["status"], "near_miss")
        self.assertGreaterEqual(result["score"], 30)
        self.assertLess(result["score"], 40)


if __name__ == "__main__":
    unittest.main()
