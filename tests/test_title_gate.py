"""Part 4 (jd-quality): title gate order, level band and domain exclusions."""
import json
import sys
import unittest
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

CASES = [
    ("Senior Test Engineer", ""),
    ("Staff Software Systems Engineer - AV Validation", "above band"),
    ("System Test Lead", "above band"),
    ("Validation Team Leader", "above band"),
    ("Validation Project Chief", "above band"),
    ("eAxle Validation Engineer", "excluded domain (title)"),
    ("NVH Automotive Test Mechanic", "excluded domain (title)"),
    ("Autodrive Functional Integration Engineer", ""),
    ("Integration Engineer, Chassis", "title-not-test"),
    ("Software Engineer in Test", ""),
    ("Systems Test Engineer", ""),
    ("Software Test Engineer", ""),
    ("Penetration Tester", "excluded domain (title)"),
    ("Pentest Engineer", "excluded domain (title)"),
]


class TitleGateTests(unittest.TestCase):
    def test_table(self):
        for title, expected in CASES:
            with self.subTest(title=title):
                self.assertEqual(jd_score.title_gate(title, PROFILE), expected)

    def test_lead_matches_only_as_a_whole_word(self):
        self.assertEqual(jd_score.title_gate("Misleading Validation Engineer", PROFILE), "")
        self.assertEqual(jd_score.title_gate("ADAS Test Lead", PROFILE), "above band")

    def test_senior_is_not_above_band(self):
        self.assertEqual(jd_score.title_gate("Senior ADAS Validation Engineer", PROFILE), "")

    def test_config_lists_are_the_source(self):
        scan = CONFIG["scan"]
        self.assertIn("sdet", scan["title_terms"])
        self.assertIn("autodrive", scan["on_target_title_terms"])
        self.assertIn("tlm", scan["above_band_title_terms"])
        self.assertIn("content artist", scan["title_negative_terms"])

    def test_new_reasons_reach_rejection_counts(self):
        row = {"title": "ADAS Validation Engineer", "location": "Detroit, MI",
               "posted": "2026-12-12", "url": "https://x/1", "company": "Acme",
               "job_id": "1", "key": "acme|1", "adapter": "fixture"}

        class Provider:
            def get(self, posting):
                return "unavailable", ""

            def meta_for(self, posting):
                return {"method": "", "attempts": 1, "reason": "no URL"}

        for title, reason in (("Staff ADAS Validation Engineer", "above band"),
                              ("eAxle Validation Engineer", "excluded domain (title)")):
            with self.subTest(title=title):
                with patch.object(jd_score.discovery, "_duplicate",
                                                return_value=(False, False, "")):
                    result = jd_score.evaluate({**row, "title": title}, PROFILE, CONFIG,
                                               Provider())
                self.assertEqual(result["status"], "rejected")
                self.assertEqual(result["reason"], reason)

    def test_seniority_penalty_stays_for_scored_titles(self):
        jd = "Requirements:\n- ADAS\n- HIL\n- validation\n"
        base = jd_score.score_text("ADAS Validation Engineer", jd, PROFILE, CONFIG["scoring"])
        senior = jd_score.score_text("Principal ADAS Validation Engineer", jd, PROFILE,
                                     CONFIG["scoring"])
        self.assertIn("seniority", senior["penalties"])
        self.assertEqual(base["score"] - senior["score"], 20)


if __name__ == "__main__":
    unittest.main()
