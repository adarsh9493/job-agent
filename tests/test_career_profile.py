"""Part B: the career profile builder extracts only what the resume actually says."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import support  # noqa: F401  (isolates JOB_AGENT_DATA_DIR before any scripts import)

sys.path.insert(0, str(support.ROOT / "scripts" / "profile"))

import build_career_profile as builder  # noqa: E402

RESUME = """JANE DOE

PROFESSIONAL SUMMARY
Validation engineer with 9+ years across HIL and infotainment.

CORE COMPETENCIES
- HIL / SIL Validation
- CAN / CAN-FD

TECHNICAL SKILLS
Automotive Tools
CANoe, Vehicle Spy, VN-1630
Programming
Python, MATLAB

PROFESSIONAL EXPERIENCE
Acme Motors – Detroit, MI	Feb 2021 – Present
Senior Validation Engineer
Validated ADAS features on HIL benches using CANoe and Python automation.
Built FNV3 test benches with CAN-FD.

Danlaw – Novi, MI	Sep 2017 – Feb 2021
Software Validation Engineer
Developed Mx-Suite HIL models and RCA reports.

EDUCATION
M.S. Engineering	2024
"""


class CareerProfileTests(unittest.TestCase):
    def _build(self, overrides=None):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            overrides_path = root / "overrides.json"
            overrides_path.write_text(json.dumps(overrides or {}), encoding="utf-8")
            with patch.object(builder, "master_resume", return_value=root / "resume.docx"), \
                 patch.object(builder, "read_text", return_value=RESUME), \
                 patch.object(builder, "OVERRIDES_PATH", overrides_path):
                return builder.build()

    def test_terms_not_in_the_resume_are_dropped(self):
        result = self._build(overrides={"have": [
            {"term": "Kubernetes", "kind": "tool", "section": "skills",
             "source_snippet": "Kubernetes"},
            {"term": "CANoe", "kind": "tool", "section": "skills",
             "source_snippet": "CANoe"},
        ]})
        terms = [row["term"] for row in result["profile"]["have"]]
        self.assertNotIn("Kubernetes", terms)
        self.assertIn("CANoe", terms)
        self.assertIn("Kubernetes", result["dropped"])

    def test_keep_present_is_case_insensitive_and_verbatim(self):
        kept, dropped = builder.keep_present(
            [{"term": "can-fd"}, {"term": "kubernetes"}], RESUME)
        self.assertEqual([row["term"] for row in kept], ["can-fd"])
        self.assertEqual(dropped, ["kubernetes"])

    def test_years_and_band_come_from_the_date_ranges(self):
        result = self._build()
        self.assertGreater(result["profile"]["total_years"], 8.5)
        self.assertEqual(result["profile"]["seniority_band"], "senior engineer")
        self.assertIn("Senior Validation Engineer", result["profile"]["titles_held"])

    def test_target_terms_keep_user_and_suggested_separate(self):
        profile = self._build()["profile"]
        sources = {row["term"]: row["source"] for row in profile["want"]["target_terms"]}
        self.assertEqual(sources["ADAS"], "user")
        self.assertEqual(sources["sensor fusion"], "suggested")
        for theme in profile["vocabulary"]["themes"]:
            self.assertEqual({row["weight"] for row in theme["core"]}, {3})
            self.assertEqual({row["weight"] for row in theme["supporting"]}, {1})

    def test_entries_carry_section_and_verbatim_snippet(self):
        profile = self._build()["profile"]
        entry = next(row for row in profile["have"] if row["term"] == "HIL / SIL Validation")
        self.assertEqual(entry["section"], "competencies")
        self.assertIn("HIL / SIL Validation", entry["source_snippet"])


if __name__ == "__main__":
    unittest.main()
