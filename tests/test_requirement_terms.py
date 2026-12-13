"""Part 2 (jd-quality): requirement terms that are really skills."""
import json
import sys
import unittest
from unittest.mock import patch

import support  # noqa: F401  (isolates JOB_AGENT_DATA_DIR)

sys.path.insert(0, str(support.ROOT / "scripts" / "scan"))
sys.path.insert(0, str(support.ROOT / "scripts" / "runtime"))

import jd_score  # noqa: E402

CONFIG = json.loads((support.ROOT / "config" / "search-profile.json").read_text(encoding="utf-8"))
SCORING = CONFIG["scoring"]

PROFILE = {
    "have": [{"term": "CAN"}, {"term": "HIL"}, {"term": "Python"}, {"term": "ROS"},
             {"term": "CANoe"}, {"term": "ADAS"}, {"term": "validation"}],
    "want": {"excluded_roles": ["manager"], "target_terms": [
        {"term": "ADAS", "source": "user"}, {"term": "validation", "source": "user"}]},
    "vocabulary": {"themes": [
        {"name": "ADAS/AV validation",
         "core": [{"term": "ADAS", "weight": 3}, {"term": "sensor fusion", "weight": 3}],
         "supporting": []},
        {"name": "HIL/SIL", "core": [{"term": "HIL", "weight": 3}],
         "supporting": [{"term": "CANoe", "weight": 1}]},
        {"name": "test automation", "core": [{"term": "Python", "weight": 3}],
         "supporting": [{"term": "ROS", "weight": 1}]},
        {"name": "validation-led integration", "core": [{"term": "validation", "weight": 3}],
         "supporting": []},
    ], "negative": []},
    "aliases": {"CAN FD": "CAN-FD"},
}

JD = """Requirements:
- Bachelor's degree in Computer Science or Electrical Engineering
- Master's degree preferred
- 5+ years of experience
- CAN-FD
- HIL
- Python
- ROS
- Salary range $206,000 - $250,000
- Location: Auburn Hills, MI
- Acme Robotics builds autonomous vehicles
Cookie policy. Toggle navigation. Sign in.
Basic qualifications
BS in Mechatronics.
"""

BANNED = {"bachelor", "bachelor's", "degree", "computer science", "electrical engineering",
          "master", "experience", "location", "location: auburn hills", "auburn hills", "mi",
          "acme", "acme robotics", "cookie", "toggle navigation", "bs", "mechatronics",
          "basic qualifications", "qualifications"}


class RequirementTermTests(unittest.TestCase):
    def test_degree_location_company_and_cookie_words_are_dropped(self):
        terms = [term for term, _pos in jd_score.requirement_terms(JD, PROFILE, "Acme Robotics")]
        self.assertFalse(BANNED & set(terms), f"survivors: {terms}")

    def test_real_skills_are_kept(self):
        terms = [term for term, _pos in jd_score.requirement_terms(JD, PROFILE, "Acme Robotics")]
        for skill in ("can-fd", "hil", "python", "ros"):
            self.assertIn(skill, terms)

    def test_matched_and_gaps_use_only_surviving_terms(self):
        result = jd_score.score_text("ADAS Validation Engineer", JD, PROFILE, SCORING,
                                     company="Acme Robotics")
        shown = [term.lower() for term in (result["matched"] + result["gaps"])]
        self.assertFalse(BANNED & set(shown), shown)

    def test_fewer_than_three_terms_makes_overlap_null(self):
        thin = "Requirements:\n- Bachelor's degree\n- Acme Robotics\n"
        result = jd_score.score_text("ADAS Validation Engineer", thin, PROFILE, SCORING,
                                     company="Acme Robotics")
        self.assertIsNone(result["overlap"])
        self.assertTrue(result["limited_evidence"])

    def test_company_and_bullets_are_filtered_end_to_end(self):
        row = {"title": "ADAS Validation Engineer", "location": "Detroit, MI",
               "posted": "2026-12-12", "url": "https://x/1", "company": "Acme Robotics",
               "job_id": "1", "key": "acme|1", "adapter": "fixture"}

        class Provider:
            def get(self, posting):
                return "fetched", JD

            def meta_for(self, posting):
                return {"method": "api", "attempts": 1}

        with patch.object(jd_score.discovery, "_duplicate", return_value=(False, False, "")):
            result = jd_score.evaluate(row, PROFILE, CONFIG, Provider())
        self.assertEqual(result["status"], "candidate")
        shown = [term.lower() for term in (result["matched"] + result["gaps"])]
        self.assertFalse(BANNED & set(shown), shown)
        self.assertIn("hil", shown)


if __name__ == "__main__":
    unittest.main()
