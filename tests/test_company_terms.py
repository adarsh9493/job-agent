"""Part 6 item 2: words from the posting company name must not count as skills."""
import json
import sys
import unittest

import support  # noqa: F401  (isolates JOB_AGENT_DATA_DIR)

sys.path.insert(0, str(support.ROOT / "scripts" / "scan"))
sys.path.insert(0, str(support.ROOT / "scripts" / "runtime"))

import jd_score  # noqa: E402

CONFIG = json.loads((support.ROOT / "config" / "search-profile.json").read_text(encoding="utf-8"))
SCORING = CONFIG["scoring"]

PROFILE = {
    "have": [{"term": "Python"}, {"term": "HIL"}, {"term": "CANoe"}, {"term": "GM"}],
    "want": {"excluded_roles": [], "target_terms": []},
    "vocabulary": {"themes": []},
    "aliases": {},
}

ROBOTICS_VOCAB = {
    "have": [{"term": "Python"}, {"term": "HIL"}, {"term": "CANoe"}, {"term": "Robotics"}],
    "want": {"excluded_roles": [], "target_terms": []},
    "vocabulary": {"themes": [{"name": "robotics", "core": [
        {"term": "robotics", "weight": 3}], "supporting": []}]},
    "aliases": {},
}


def terms(jd, company, profile=PROFILE):
    return [term for term, _pos in jd_score.requirement_terms(jd, profile, company)]


class CompanyWordTests(unittest.TestCase):
    def test_torc_robotics_is_not_a_skill(self):
        jd = "Requirements:\n- Robotics\n- Python\n- HIL\n- CANoe\n"
        self.assertNotIn("robotics", terms(jd, "Torc Robotics"))
        self.assertEqual(len(terms(jd, "Torc Robotics")), 3)
        result = jd_score.score_text("Senior, Quality/Test Engineer", jd, PROFILE, SCORING,
                                     company="Torc Robotics")
        shown = [term.lower() for term in result["matched"] + result["gaps"]]
        self.assertNotIn("robotics", shown)
        self.assertEqual(result["overlap"], 100.0)  # three surviving terms, all covered

    def test_profile_vocabulary_keeps_the_word(self):
        jd = "Requirements:\n- Robotics\n- Python\n- HIL\n"
        self.assertIn("robotics", terms(jd, "Acme Robotics", ROBOTICS_VOCAB))
        result = jd_score.score_text("Robotics Test Engineer", jd, ROBOTICS_VOCAB, SCORING,
                                     company="Acme Robotics")
        self.assertIn("robotics", [term.lower() for term in result["matched"]])

    def test_general_motors_words_are_excluded(self):
        jd = "Requirements:\n- Motors\n- General\n- GM\n- Python\n"
        kept = terms(jd, "General Motors")
        self.assertNotIn("motors", kept)
        self.assertNotIn("general", kept)
        self.assertIn("gm", kept)  # two characters: untouched by this rule, kept via have

    def test_applied_intuition_words_are_excluded(self):
        jd = "Requirements:\n- Applied\n- Intuition\n- Python\n"
        kept = terms(jd, "Applied Intuition")
        self.assertNotIn("applied", kept)
        self.assertNotIn("intuition", kept)

    def test_short_company_words_are_untouched_by_the_rule(self):
        self.assertTrue(jd_score.term_allowed("gm", "General Motors", PROFILE))
        self.assertFalse(jd_score.term_allowed("general", "General Motors", PROFILE))


if __name__ == "__main__":
    unittest.main()
