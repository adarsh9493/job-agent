"""Apply-flow answer matching: labels, profile answers, bank fallback and saving."""
import sys
import unittest
from unittest.mock import patch

import support  # noqa: F401  (isolates JOB_AGENT_DATA_DIR)

sys.path.insert(0, str(support.ROOT / "scripts" / "runtime"))
sys.path.insert(0, str(support.ROOT / "scripts" / "ui"))

import apply as apply_flow  # noqa: E402

CONTEXT = {
    "identity": {"location": "Farmington Hills, MI", "legal_name": "Test Candidate"},
    "work": {"legally_authorized_to_work_us": True, "requires_sponsorship": True},
    "logistics": {}, "basics": {},
    "eeo": {"gender": "Male", "race_ethnicity": "Asian",
            "veteran_status": "Not a protected veteran", "disability_status": "No"},
    "employers": ["Ford Motor Company", "Danlaw"],
    "current_employers": ["Ford Motor Company"],
}

BANK = [
    ({"work authorization"}, "What is your work authorization status?",
     "H-1B work visa", 1.0),
    ({"non-compete"}, "Are you subject to an active non-compete?", "No", 1.0),
    ({"gender"}, "Gender", "Male", 0.9),
]


def fake_find(question, limit=3):
    lowered = question.lower()
    rows = []
    for needles, bank_question, answer, score in BANK:
        if any(needle in lowered for needle in needles):
            rows.append({"question": bank_question, "answer": answer, "score": score})
    return rows[:limit]


class CleanLabelTests(unittest.TestCase):
    def test_required_decoration_is_stripped(self):
        cases = [
            ("required: Work Authorization (required)", "Work Authorization"),
            ("Please indicate your gender (required)", "Please indicate your gender"),
            ("required: Are you a veteran? *", "Are you a veteran?"),
            ("  Plain  label  ", "Plain label"),
        ]
        for raw, expected in cases:
            with self.subTest(raw=raw):
                self.assertEqual(apply_flow._clean_label(raw), expected)


class AnswerForTests(unittest.TestCase):
    def answer(self, label, context=None):
        with patch.object(apply_flow.answers_bank, "find", side_effect=fake_find):
            return apply_flow._answer_for(label, context or CONTEXT, "Waymo")

    def test_work_authorization_uses_the_bank_despite_required_prefix(self):
        self.assertEqual(self.answer("required: Work Authorization (required)"),
                         "H-1B work visa")

    def test_privacy_policy_is_acknowledged(self):
        self.assertEqual(self.answer("required: Please review and acknowledge our Candidate "
                                     "Privacy Policy linked below: (required)"), "Yes")

    def test_current_or_former_employee(self):
        self.assertEqual(self.answer("required: Are you a current or former Alphabet employee, "
                                     "intern, vendor, contractor, or temp (required)"), "No")
        with_google = {**CONTEXT, "employers": ["Google", "Ford Motor Company"]}
        self.assertEqual(self.answer("Are you a current or former Google employee?",
                                     with_google), "Yes")

    def test_state_region_comes_from_the_profile_location(self):
        self.assertEqual(self.answer("Please provide the state/region in which you currently "
                                     "reside."), "Michigan")

    def test_non_compete_comes_from_the_bank(self):
        self.assertEqual(self.answer("Are you subject to any active non-compete, "
                                     "non-solicitation, or similar restrictive agreement"), "No")

    def test_eeo_answers_come_from_the_profile(self):
        self.assertEqual(self.answer("Please indicate if you are a veteran or active member "
                                     "of the United States Armed Forces."),
                         "Not a protected veteran")
        self.assertEqual(self.answer("Please indicate your gender"), "Male")
        self.assertEqual(self.answer("Disability status"), "No")
        self.assertEqual(self.answer("What is your race/ethnicity?"), "Asian")


class SaveAnswersTests(unittest.TestCase):
    def test_save_answers_bank_writes_each_answer(self):
        import server as ui_server  # noqa: E402

        class Result:
            returncode = 0
            stdout = "{}"
            stderr = ""

        with patch.object(ui_server, "run", return_value=Result()) as runner:
            result = ui_server.save_answers_bank({
                "job": "ACME_1",
                "answers": {"Work Authorization": "H-1B work visa",
                            "  ": "ignored", "Gender": ""}})
        self.assertTrue(result["ok"])
        self.assertEqual(result["saved"], 1)
        runner.assert_called_once_with("scripts/runtime/answers.py", "add",
                                       "Work Authorization", "H-1B work visa")

    def test_save_answers_bank_rejects_empty_payload(self):
        import server as ui_server  # noqa: E402

        self.assertFalse(ui_server.save_answers_bank({"answers": {}})["ok"])
        self.assertFalse(ui_server.save_answers_bank({"answers": "no"})["ok"])


if __name__ == "__main__":
    unittest.main()
