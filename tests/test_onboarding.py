"""Phase 4 onboarding, answer-bank approval, preferences, tracker, and readiness tests.

All tests use temporary directories and neutral fixtures; no real profile or legacy data is read.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

ROOT = Path(__file__).resolve().parents[1]
for sub in ("scripts", "scripts/runtime", "scripts/tailoring", "scripts/scan"):
    path = str(ROOT / sub)
    if path not in sys.path:
        sys.path.insert(0, path)

import profile_paths  # noqa: E402
from services import (  # noqa: E402
    answer_bank_service as banks,
    preferences_service as prefs,
    privacy,
    profile_service as profiles,
    readiness,
    resume_service,
    tracker_service,
)

RESUME_LINES = [
    "FIXTURE USER",
    "fixture@example.com | 555-010-0100 | Detroit, MI",
    "SKILLS",
    "Python, CANoe, CANape",
    "EXPERIENCE",
    "ADAS Validation Engineer",
    "Fixture Motors | Jan 2022 - Present",
    "Ran HIL regression tests and logged defects",
    "EDUCATION",
    "B.S. Mechanical Engineering, Example University, 2021",
    "PROJECTS",
    "Brake test rig automation",
    "CERTIFICATIONS",
    "Example Safety Certificate",
]


def write_docx(path: Path, lines: list[str]) -> Path:
    paragraphs = "".join(
        f"<w:p><w:r><w:t>{escape(line)}</w:t></w:r></w:p>" for line in lines
    )
    document = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{paragraphs}</w:body></w:document>"
    )
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("word/document.xml", document)
    return path


def write_pdf(path: Path, lines: list[str]) -> Path:
    def escape_pdf(text: str) -> str:
        return text.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")

    stream = (
        "BT /F1 11 Tf 72 720 Td "
        + " ".join(f"({escape_pdf(line)}) Tj 0 -14 Td" for line in lines)
        + " ET"
    )
    objects = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        "/Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>",
        f"<< /Length {len(stream.encode('latin-1'))} >>\nstream\n{stream}\nendstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    output = "%PDF-1.4\n"
    offsets = []
    for index, obj in enumerate(objects, start=1):
        offsets.append(len(output.encode("latin-1")))
        output += f"{index} 0 obj\n{obj}\nendobj\n"
    xref = len(output.encode("latin-1"))
    output += "xref\n0 6\n0000000000 65535 f \n"
    for offset in offsets:
        output += f"{offset:010d} 00000 n \n"
    output += f"trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n"
    path.write_bytes(output.encode("latin-1"))
    return path


def run_cli(script: str, *args: str, env: dict, input_text: str | None = None):
    return subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "runtime" / script), *args],
        cwd=ROOT,
        env=env,
        input=input_text,
        capture_output=True,
        text=True,
        check=False,
    )


class TempProfileCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / "profile"
        self.env = {
            **os.environ,
            profile_paths.ENV_VAR: str(self.root),
            "PYTHONDONTWRITEBYTECODE": "1",
        }

    def tearDown(self):
        self.temp.cleanup()

    def filled_profile(self) -> dict:
        profile = profiles.empty_profile()
        profile["identity"] = {
            "legal_name": "Fixture User",
            "email": "fixture@example.com",
            "phone": "555-010-0100",
        }
        profile["work_authorization"] = {"status": "fixture-reviewed"}
        profile["preferences"] = {"target_titles": ["ADAS Validation Engineer"]}
        return profile

    def ready_profile(self) -> dict:
        profiles.initialize_profile(self.root)
        profiles.save_profile(self.filled_profile(), self.root)
        resume = write_docx(Path(self.temp.name) / "source_resume.docx", RESUME_LINES)
        created = resume_service.create_review_artifact(resume, self.root)
        self.assertTrue(created["ok"], created)
        confirmed = resume_service.confirm_review(self.root, approve=True)
        self.assertTrue(confirmed["ok"], confirmed)
        companies = profile_paths.companies_md(self.root)
        companies.write_text(
            "# Target Companies\n\n| # | Company | Sector | Careers URL | ATS |\n"
            "|---|---|---|---|---|\n"
            "| 1 | Fixture Motors | Automotive | https://example.com/jobs | Workday |\n",
            encoding="utf-8",
        )
        return profiles.load_profile(self.root)


class ProfileInitializationTests(TempProfileCase):
    def test_first_time_initialization_creates_the_simplified_structure(self):
        result = profiles.initialize_profile(self.root)
        self.assertTrue(result["ok"])
        self.assertTrue(result["profile_created"])
        expected_dirs = [
            self.root,
            self.root / "career",
            self.root / "career" / "resume",
            self.root / "career" / "answers",
            self.root / "career" / "preferences",
            self.root / "applications",
            self.root / "applications" / "history",
            self.root / "applications" / "history" / "current",
            self.root / "applications" / "history" / "archive",
            self.root / "applications" / "tracker",
            self.root / "generated",
            self.root / "generated" / "resumes",
            self.root / "generated" / "cover-letters",
            self.root / "runtime",
            self.root / "secrets",
        ]
        for directory in expected_dirs:
            self.assertTrue(directory.is_dir(), directory)
        self.assertTrue(profile_paths.profile_json(self.root).is_file())
        stored = profiles.load_profile(self.root)
        self.assertEqual(stored["schema_version"], 1)
        self.assertEqual(stored["identity"], {})
        self.assertEqual(stored["answers"] if "answers" in stored else {}, {})
        self.assertFalse(profile_paths.answers_path(self.root).exists())
        self.assertFalse(profile_paths.tracker_path(self.root).exists())

    def test_repeated_initialization_never_overwrites_existing_files(self):
        profiles.initialize_profile(self.root)
        bank_file = profile_paths.answers_path(self.root)
        banks.initialize(root=self.root)
        banks.add_question("Willing to relocate?", "Yes", root=self.root)
        profile_file = profile_paths.profile_json(self.root)
        profile_file.write_text(json.dumps({"identity": {"legal_name": "Existing"}}),
                                encoding="utf-8")
        companies = profile_paths.companies_md(self.root)
        companies.write_text("# Custom companies\n", encoding="utf-8")
        before = {
            "profile": profile_file.read_bytes(),
            "bank": bank_file.read_bytes(),
            "companies": companies.read_bytes(),
        }
        again = profiles.initialize_profile(self.root)
        self.assertFalse(again["profile_created"])
        self.assertTrue(again["profile_preserved"])
        banks.initialize(root=self.root)
        prefs.initialize_preferences(self.root)
        self.assertEqual(profile_file.read_bytes(), before["profile"])
        self.assertEqual(bank_file.read_bytes(), before["bank"])
        self.assertEqual(companies.read_bytes(), before["companies"])

    def test_job_preferences_initialization_preserves_profile_bytes(self):
        profiles.initialize_profile(self.root)
        profile_file = profile_paths.profile_json(self.root)
        profile_file.write_text(
            json.dumps({"identity": {"legal_name": "Fixture"}}), encoding="utf-8"
        )
        before = profile_file.read_bytes()
        result = prefs.initialize_preferences(self.root)
        self.assertTrue(result["ok"])
        self.assertEqual(profile_file.read_bytes(), before)
        self.assertTrue(profile_paths.companies_md(self.root).is_file())

    def test_cli_init_status_and_isolated_override(self):
        default_profile_existed = (Path(ROOT) / "my_profile").exists()
        result = run_cli("onboarding.py", "init", env=self.env)
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertTrue(payload["ok"])
        self.assertTrue(self.root.is_dir())
        self.assertTrue(profile_paths.answers_path(self.root).is_file())
        self.assertFalse(profile_paths.tracker_path(self.root).exists())

        status = run_cli("onboarding.py", "status", env=self.env)
        self.assertEqual(status.returncode, 0, status.stderr)
        report = json.loads(status.stdout)
        self.assertEqual(report["operations"]["tracker"]["status"], "Missing")
        self.assertTrue(report["operations"]["preferences"]["ready"])
        self.assertEqual(report["operations"]["preferences"]["status"], "Optional")
        self.assertEqual((Path(ROOT) / "my_profile").exists(), default_profile_existed)

    def test_validate_reports_missing_and_invalid_without_echoing_values(self):
        missing = profiles.validate_profile(root=self.root)
        self.assertFalse(missing["valid"])
        self.assertEqual(missing["status"], "Missing")
        profiles.initialize_profile(self.root)
        bad = profiles.validate_profile(
            {"schema_version": 1, "identity": ["not-an-object"],
             "secrets": {"ssn": "123-45-6789"}}, root=self.root
        )
        self.assertFalse(bad["valid"])
        self.assertTrue(any("identity must be an object" in error for error in bad["errors"]))
        text = json.dumps(bad)
        self.assertNotIn("123-45-6789", text)

        completeness = profiles.completeness(profiles.empty_profile(), root=self.root)
        self.assertIn("identity.legal_name", completeness["missing_required"])
        self.assertIn("identity.linkedin", completeness["optional_missing"])
        self.assertEqual(completeness["sections"]["preferences"]["status"], "Optional")


class ResumeSetupTests(TempProfileCase):
    def test_docx_extraction_review_artifact_and_no_profile_save(self):
        source = write_docx(Path(self.temp.name) / "resume.docx", RESUME_LINES)
        original_bytes = source.read_bytes()
        result = resume_service.create_review_artifact(source, self.root)
        self.assertTrue(result["ok"], result)
        self.assertTrue(result["requires_review"])
        self.assertFalse(result["confirmed"])
        artifact_path = Path(result["artifact"])
        self.assertTrue(artifact_path.is_file())
        master = Path(result["master_resume"])
        self.assertTrue(master.is_file())
        self.assertEqual(master.read_bytes(), original_bytes)
        self.assertEqual(source.read_bytes(), original_bytes)
        self.assertFalse(profile_paths.profile_json(self.root).exists())

        artifact = json.loads(artifact_path.read_text(encoding="utf-8"))
        self.assertEqual(artifact["status"], "needs_review")
        self.assertFalse(artifact["confirmed"])
        extracted = artifact["extracted"]
        self.assertEqual(extracted["identity"]["legal_name"], "FIXTURE USER")
        self.assertEqual(extracted["identity"]["email"], "fixture@example.com")
        self.assertIn("Python", extracted["skills"])
        self.assertIn("CANoe", extracted["skills"])
        self.assertIn("Fixture Motors", extracted["employers"])
        self.assertIn("ADAS Validation Engineer", extracted["job_titles"])
        self.assertIn("Jan 2022 - Present", extracted["employment_dates"])
        self.assertTrue(extracted["education"])
        self.assertTrue(extracted["projects"])
        self.assertTrue(extracted["certifications"])
        self.assertTrue(extracted["professional_experience"])
        self.assertNotIn("work_authorization", extracted)
        self.assertIn("work_authorization", artifact["not_inferred"])
        self.assertNotIn("salary", json.dumps(extracted).lower())

    def test_pdf_extraction_uses_pdf_parser(self):
        source = write_pdf(Path(self.temp.name) / "resume.pdf", RESUME_LINES)
        result = resume_service.extract_resume(source)
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["format"], "pdf")
        self.assertEqual(result["extracted"]["identity"]["legal_name"], "FIXTURE USER")
        self.assertIn("Python", result["extracted"]["skills"])

    def test_extraction_does_not_invent_missing_sections(self):
        source = Path(self.temp.name) / "minimal.txt"
        source.write_text("FIXTURE USER\nfixture@example.com\n", encoding="utf-8")
        result = resume_service.extract_resume(source)
        self.assertTrue(result["ok"])
        extracted = result["extracted"]
        self.assertEqual(extracted["identity"]["legal_name"], "FIXTURE USER")
        self.assertEqual(extracted["experience"], [])
        self.assertEqual(extracted["skills"], [])
        self.assertEqual(extracted["education"], [])
        self.assertIn("skills", extracted["missing_sections"])
        self.assertEqual(result["not_inferred"],
                         ["work_authorization", "sponsorship", "immigration_status",
                          "salary_expectations", "legal_declarations"])

    def test_unconfirmed_extraction_is_not_saved_and_approval_persists(self):
        profiles.initialize_profile(self.root)
        existing = profiles.load_profile(self.root)
        source = write_docx(Path(self.temp.name) / "resume.docx", RESUME_LINES)
        created = resume_service.create_review_artifact(source, self.root)
        self.assertTrue(created["ok"])
        self.assertEqual(profiles.load_profile(self.root), existing)

        refused = resume_service.confirm_review(self.root, approve=False)
        self.assertFalse(refused["ok"])
        self.assertEqual(profiles.load_profile(self.root), existing)

        confirmed = resume_service.confirm_review(self.root, approve=True)
        self.assertTrue(confirmed["ok"], confirmed)
        saved = profiles.load_profile(self.root)
        self.assertEqual(saved["identity"]["legal_name"], "FIXTURE USER")
        self.assertEqual(saved["identity"]["email"], "fixture@example.com")
        self.assertIn("Python", saved["skills"])
        self.assertEqual(saved["experience"][0]["employer"], "Fixture Motors")
        self.assertEqual(saved["work_authorization"], {})
        self.assertEqual(saved["preferences"], {})
        artifact = json.loads(Path(created["artifact"]).read_text(encoding="utf-8"))
        self.assertTrue(artifact["confirmed"])
        self.assertEqual(artifact["status"], "confirmed")
        again = resume_service.confirm_review(self.root, approve=True)
        self.assertTrue(again["ok"])
        self.assertTrue(again["already_confirmed"])

    def test_existing_master_resume_is_never_overwritten(self):
        profiles.initialize_profile(self.root)
        existing = profile_paths.resume_dir(self.root) / "master_resume.docx"
        existing.write_bytes(b"existing-master-resume")
        source = write_docx(Path(self.temp.name) / "new_resume.docx", RESUME_LINES)
        result = resume_service.create_review_artifact(source, self.root)
        self.assertFalse(result["ok"])
        self.assertIn("existing master resume preserved", result["error"])
        self.assertEqual(existing.read_bytes(), b"existing-master-resume")
        self.assertFalse(profile_paths.resume_review_artifact(self.root).exists())
        self.assertFalse(profile_paths.profile_json(self.root).read_text(
            encoding="utf-8").__contains__("FIXTURE USER"))


class AnswerBankTests(TempProfileCase):
    def test_empty_initialization_preserves_existing_bank(self):
        result = banks.initialize(root=self.root)
        self.assertTrue(result["ok"])
        self.assertTrue(result["created"])
        bank_file = profile_paths.answers_path(self.root)
        stored = json.loads(bank_file.read_text(encoding="utf-8"))
        self.assertEqual(set(stored), {"version", "updated_at", "answers"})
        self.assertEqual(stored["version"], 1)
        self.assertEqual(stored["answers"], {})
        before = bank_file.read_bytes()
        again = banks.initialize(root=self.root)
        self.assertFalse(again["created"])
        self.assertEqual(bank_file.read_bytes(), before)

    def test_add_search_update_delete_and_approval_cycle(self):
        banks.initialize(root=self.root)
        added = banks.add_question("Willing to relocate?", "Yes", root=self.root)
        self.assertTrue(added["ok"])
        self.assertEqual(added["status"], "needs_review")
        found = banks.find_similar("Willing to relocate?", root=self.root)
        self.assertEqual(found[0]["answer"], "Yes")
        self.assertEqual(found[0]["status"], "needs_review")
        self.assertTrue(found[0]["needs_confirmation"])
        self.assertEqual(banks.retrieve_approved_answers("Willing to relocate?", root=self.root), [])

        approved = banks.approve_answer("Willing to relocate?", root=self.root)
        self.assertTrue(approved["ok"])
        self.assertEqual(approved["status"], "approved")
        approved_matches = banks.retrieve_approved_answers(
            "Are you willing to relocate?", root=self.root
        )
        self.assertEqual(approved_matches[0]["answer"], "Yes")
        self.assertTrue(approved_matches[0]["approved"])
        self.assertGreater(approved_matches[0]["score"], 0)

        revoked = banks.revoke_approval("Willing to relocate?", root=self.root)
        self.assertTrue(revoked["ok"])
        self.assertEqual(revoked["status"], "needs_review")
        banks.approve_answer("Willing to relocate?", root=self.root)

        updated = banks.update_answer("Willing to relocate?", "No", root=self.root)
        self.assertTrue(updated["ok"])
        self.assertEqual(updated["status"], "needs_review")
        self.assertEqual(banks.find_similar("Willing to relocate?", root=self.root)[0]["answer"],
                         "No")
        self.assertEqual(banks.retrieve_approved_answers("Willing to relocate?", root=self.root), [])

        listed = banks.list_answers(root=self.root, status="needs_review")
        self.assertEqual(listed[0]["question"], "Willing to relocate?")
        self.assertTrue(listed[0]["created_at"])
        self.assertTrue(listed[0]["updated_at"])

        deleted = banks.delete_answer("Willing to relocate?", root=self.root)
        self.assertTrue(deleted["ok"])
        self.assertEqual(banks.count(root=self.root), 0)

    def test_matching_behavior_exact_containment_and_token_overlap(self):
        banks.initialize(root=self.root)
        banks.add_question("Do you require sponsorship?", "Yes", root=self.root)
        banks.add_question("Willing to relocate?", "Yes", root=self.root)
        exact = banks.score("Willing to relocate?", "Willing to relocate?")
        self.assertEqual(exact, 1.0)
        containment = banks.score("relocate", "Are you willing to relocate?")
        self.assertGreaterEqual(containment, 0.95)
        overlap = banks.score("Are you willing to relocate for this role?",
                              "Willing to relocate?")
        self.assertGreater(overlap, 0)
        self.assertLess(overlap, 0.95)

    def test_legacy_schema_is_preserved_and_never_auto_approved(self):
        path = profile_paths.answers_path(self.root)
        path.parent.mkdir(parents=True)
        legacy = {
            "version": 1,
            "updated_at": "2026-10-01",
            "answers": {
                "Willing to relocate?": "Yes",
                "Do you now or will you in the future require visa sponsorship?": "No",
            },
        }
        path.write_text(json.dumps(legacy), encoding="utf-8")
        before = path.read_bytes()
        self.assertEqual(banks.count(root=self.root), 2)
        entries = {entry["question"]: entry for entry in banks.list_answers(root=self.root)}
        self.assertEqual(entries["Willing to relocate?"]["status"], "needs_review")
        self.assertEqual(
            entries["Do you now or will you in the future require visa sponsorship?"]["status"],
            "restricted",
        )
        self.assertEqual(banks.retrieve_approved_answers("Willing to relocate?", root=self.root), [])
        self.assertEqual(path.read_bytes(), before)

        approved_sensitive = banks.approve_answer(
            "Do you now or will you in the future require visa sponsorship?", root=self.root
        )
        self.assertTrue(approved_sensitive["ok"])
        self.assertEqual(approved_sensitive["status"], "approved")
        self.assertTrue(approved_sensitive["approval_fingerprint"])
        stored = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(stored["answers"], legacy["answers"])
        self.assertEqual(stored["version"], 1)
        self.assertEqual(stored["metadata"]
                         ["Do you now or will you in the future require visa sponsorship?"]
                         ["status"], "approved")
        approved = banks.approve_answer("Willing to relocate?", root=self.root)
        self.assertTrue(approved["ok"])
        stored = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(stored["version"], 1)
        self.assertEqual(stored["answers"], legacy["answers"])
        self.assertEqual(stored["metadata"]["Willing to relocate?"]["status"], "approved")

    def test_application_lookup_and_explicit_new_answer_confirmation(self):
        banks.initialize(root=self.root)
        lookup = banks.answer_for_application("Willing to relocate?", root=self.root)
        self.assertFalse(lookup["approved"])
        self.assertTrue(lookup["requires_confirmation"])
        self.assertIsNone(lookup["answer"])
        self.assertIn("add_question", lookup["next_step"])

        saved = banks.confirm_new_answer("Willing to relocate?", "Yes", approve=False,
                                        root=self.root)
        self.assertTrue(saved["ok"])
        self.assertEqual(saved["status"], "needs_review")
        self.assertFalse(saved["approved"])
        self.assertTrue(banks.answer_for_application("Willing to relocate?",
                                                     root=self.root)["requires_confirmation"])

        confirmed = banks.confirm_new_answer("Willing to relocate?", "Yes", approve=True,
                                             root=self.root)
        self.assertEqual(confirmed["status"], "approved")
        self.assertTrue(confirmed["approved"])
        lookup = banks.answer_for_application("Are you willing to relocate?", root=self.root)
        self.assertTrue(lookup["approved"])
        self.assertFalse(lookup["requires_confirmation"])
        self.assertEqual(lookup["answer"], "Yes")

        sensitive = banks.confirm_new_answer("Do you require visa sponsorship?", "No",
                                             approve=True, root=self.root)
        self.assertEqual(sensitive["status"], "approved")
        self.assertTrue(sensitive["approved"])
        self.assertTrue(sensitive["approval_fingerprint"])
        sensitive_lookup = banks.answer_for_application("Do you require visa sponsorship?",
                                                        root=self.root)
        self.assertTrue(sensitive_lookup["approved"])
        self.assertEqual(sensitive_lookup["answer"], "No")

    def test_sensitive_questions_require_explicit_approval_then_can_be_reused(self):
        banks.initialize(root=self.root)
        sensitive = [
            ("Are you authorized to work in the United States?", "Yes"),
            ("Do you require H-1B visa sponsorship?", "No"),
            ("Have you ever been convicted of a felony?", "No"),
            ("What are your salary expectations?", "100000"),
            ("Do you consent to a background check?", "Yes"),
        ]
        for question, answer in sensitive:
            added = banks.add_question(question, answer, root=self.root)
            self.assertEqual(added["status"], "restricted", question)
            self.assertFalse(banks.answer_for_application(question, root=self.root)["approved"])
            approved = banks.approve_answer(question, root=self.root)
            self.assertTrue(approved["ok"], question)
            self.assertEqual(approved["status"], "approved", question)
            retrieved = banks.retrieve_approved_answers(question, root=self.root)
            self.assertEqual(len(retrieved), 1, question)
            self.assertEqual(retrieved[0]["answer"], answer)
        pending = banks.needs_review_questions(root=self.root)
        self.assertEqual(len(pending), 0)
        summary = banks.summary(root=self.root)
        self.assertEqual(summary["restricted_count"], 0)
        self.assertEqual(summary["approved_count"], len(sensitive))

    def test_answer_bank_cli_commands_and_missing_guidance(self):
        missing = run_cli("answers.py", "count", env=self.env)
        self.assertEqual(missing.returncode, 0)
        self.assertIn("answers bank not found", json.loads(missing.stdout)["setup"])
        self.assertFalse(profile_paths.answers_path(self.root).exists())

        init = run_cli("answers.py", "init", env=self.env)
        self.assertEqual(init.returncode, 0, init.stderr)
        added = run_cli("answers.py", "add", "Willing to relocate?", "Yes", env=self.env)
        self.assertEqual(added.returncode, 0, added.stderr)
        self.assertEqual(json.loads(added.stdout)["status"], "needs_review")
        approved_only = run_cli("answers.py", "find", "Willing to relocate?",
                                "--approved-only", env=self.env)
        self.assertEqual(json.loads(approved_only.stdout)["matches"], [])
        approve = run_cli("answers.py", "approve", "Willing to relocate?", env=self.env)
        self.assertEqual(approve.returncode, 0, approve.stderr)
        approved_only = run_cli("answers.py", "find", "relocate", "--approved-only", env=self.env)
        self.assertEqual(json.loads(approved_only.stdout)["matches"][0]["answer"], "Yes")
        sensitive = run_cli("answers.py", "add", "Do you require visa sponsorship?", "No",
                           env=self.env)
        self.assertEqual(json.loads(sensitive.stdout)["status"], "restricted")
        approved_sensitive = run_cli("answers.py", "approve", "Do you require visa sponsorship?",
                                     env=self.env)
        self.assertEqual(approved_sensitive.returncode, 0, approved_sensitive.stderr)
        self.assertEqual(json.loads(approved_sensitive.stdout)["status"], "approved")
        review = run_cli("answers.py", "review", env=self.env)
        self.assertEqual(len(json.loads(review.stdout)["answers"]), 2)


class PreferencesAndTrackerTests(TempProfileCase):
    def test_preferences_validation_and_save_preserve_profile(self):
        profiles.initialize_profile(self.root)
        validation = prefs.validate_preferences(root=self.root)
        self.assertTrue(validation["valid"])
        self.assertEqual(validation["status"], "Optional")
        saved = prefs.save_preferences(
            {"target_titles": ["ADAS Validation Engineer"], "locations": ["Detroit, MI"],
             "work_modes": ["hybrid"], "salary_floor": 1, "relocation": False},
            root=self.root,
        )
        self.assertTrue(saved["ok"], saved)
        loaded = prefs.load_preferences(self.root)
        self.assertEqual(loaded["target_titles"], ["ADAS Validation Engineer"])
        self.assertEqual(prefs.validate_preferences(loaded, root=self.root)["status"], "Ready")
        before = profile_paths.profile_json(self.root).read_bytes()
        bad = prefs.save_preferences({"target_titles": "not-a-list"}, root=self.root)
        self.assertFalse(bad["ok"])
        self.assertTrue(bad["errors"])
        self.assertEqual(profile_paths.profile_json(self.root).read_bytes(), before)
        updated = prefs.update_preferences({"locations": ["Remote"]}, root=self.root)
        self.assertTrue(updated["ok"])
        self.assertEqual(prefs.load_preferences(self.root)["target_titles"],
                         ["ADAS Validation Engineer"])
        self.assertEqual(prefs.load_preferences(self.root)["locations"], ["Remote"])
        profile = profiles.load_profile(self.root)
        self.assertEqual(profile["schema_version"], 1)

    def test_preferences_initialize_preserves_existing_company_list(self):
        profiles.initialize_profile(self.root)
        companies = profile_paths.companies_md(self.root)
        companies.write_text("# Existing companies\n", encoding="utf-8")
        before = companies.read_bytes()
        result = prefs.initialize_preferences(self.root)
        self.assertTrue(result["ok"])
        self.assertFalse(result["companies_md_created"])
        self.assertEqual(companies.read_bytes(), before)
        self.assertEqual(prefs.companies_status(self.root)["status"], "Missing")

    def test_tracker_initialization_only_when_requested_and_preserves_existing(self):
        profiles.initialize_profile(self.root)
        self.assertFalse(profile_paths.tracker_path(self.root).exists())
        missing = tracker_service.validate_tracker(self.root)
        self.assertEqual(missing["status"], "Missing")
        self.assertFalse(profile_paths.tracker_path(self.root).exists())

        created = tracker_service.initialize_tracker(self.root)
        self.assertTrue(created["ok"])
        self.assertTrue(created["created"])
        tracker_file = profile_paths.tracker_path(self.root)
        self.assertTrue(tracker_file.is_file())
        before = tracker_file.read_bytes()
        again = tracker_service.initialize_tracker(self.root)
        self.assertTrue(again["ok"])
        self.assertFalse(again["created"])
        self.assertEqual(tracker_file.read_bytes(), before)
        valid = tracker_service.validate_tracker(self.root)
        self.assertEqual(valid["status"], "Ready")
        self.assertTrue(valid["valid"])

        import openpyxl
        workbook = openpyxl.load_workbook(tracker_file)
        self.assertEqual(workbook.sheetnames, ["Applications", "Legend"])
        self.assertEqual(tuple(cell.value for cell in workbook["Applications"][1]),
                         ("Date Applied", "Company", "Job Title", "Job ID", "Job URL",
                          "Location", "Posted Date", "Fit Score", "Portal/ATS", "Status",
                          "Notes", "Match %"))
        self.assertTrue(any("J2:J1000" in str(rule.sqref)
                            for rule in workbook["Applications"].data_validations.dataValidation))
        workbook.close()

        added = tracker_service.add_application(
            "Fixture Motors", "ADAS Validation Engineer", root=self.root,
            job_id="123", status="Applied", match="80",
        )
        self.assertTrue(added["ok"])
        self.assertTrue(tracker_service.has_applied(
            "Fixture Motors", job_id="123", root=self.root)["applied"])
        updated = tracker_service.update_application(
            "Fixture Motors", job_id="123", status="Interview", root=self.root
        )
        self.assertTrue(updated["ok"])
        self.assertEqual(tracker_service.summary(self.root)["total"], 1)

    def test_invalid_tracker_is_reported_and_preserved(self):
        profiles.initialize_profile(self.root)
        tracker_file = profile_paths.tracker_path(self.root)
        tracker_file.parent.mkdir(parents=True, exist_ok=True)
        tracker_file.write_bytes(b"not-an-xlsx-workbook")
        status = tracker_service.validate_tracker(self.root)
        self.assertEqual(status["status"], "Invalid")
        self.assertFalse(status["valid"])
        result = tracker_service.initialize_tracker(self.root)
        self.assertFalse(result["ok"])
        self.assertFalse(result["created"])
        self.assertEqual(tracker_file.read_bytes(), b"not-an-xlsx-workbook")


class ReadinessAndPrivacyTests(TempProfileCase):
    def test_independent_operation_readiness(self):
        profiles.initialize_profile(self.root)
        banks.initialize(root=self.root)
        report = readiness.build_readiness_report(self.root)
        ops = report["operations"]
        self.assertEqual(ops["profile"]["status"], "Missing")
        self.assertEqual(ops["resume_tailoring"]["status"], "Missing")
        self.assertEqual(ops["job_scanning"]["status"], "Missing")
        self.assertEqual(ops["answer_bank_reuse"]["status"], "Missing")
        self.assertEqual(ops["tracker"]["status"], "Missing")
        self.assertEqual(ops["preferences"]["status"], "Optional")
        self.assertTrue(ops["preferences"]["ready"])

        self.ready_profile()
        banks.add_question("Willing to relocate?", "Yes", root=self.root)
        report = readiness.build_readiness_report(self.root)
        ops = report["operations"]
        self.assertEqual(ops["profile"]["status"], "Ready")
        self.assertEqual(ops["resume_tailoring"]["status"], "Ready")
        self.assertEqual(ops["job_scanning"]["status"], "Ready")
        self.assertEqual(ops["preferences"]["status"], "Ready")
        self.assertEqual(ops["answer_bank_reuse"]["status"], "Needs review")
        self.assertEqual(ops["tracker"]["status"], "Missing")
        self.assertNotEqual(ops["application_fill"]["status"], "Ready")

        # Missing tracker does not block unrelated operations.
        self.assertEqual(ops["profile"]["status"], "Ready")
        self.assertEqual(ops["resume_tailoring"]["status"], "Ready")
        self.assertEqual(ops["job_scanning"]["status"], "Ready")

        banks.approve_answer("Willing to relocate?", root=self.root)
        tracker_service.initialize_tracker(self.root)
        report = readiness.build_readiness_report(self.root)
        self.assertEqual(report["operations"]["answer_bank_reuse"]["status"], "Ready")
        self.assertEqual(report["operations"]["application_fill"]["status"], "Ready")

        # Missing Answer Bank does not block job scanning.
        profile_paths.answers_path(self.root).unlink()
        report = readiness.build_readiness_report(self.root)
        self.assertEqual(report["operations"]["job_scanning"]["status"], "Ready")
        self.assertEqual(report["operations"]["answer_bank_reuse"]["status"], "Missing")
        self.assertEqual(report["operations"]["application_fill"]["status"], "Missing")

    def test_needs_review_and_invalid_statuses(self):
        self.ready_profile()
        banks.initialize(root=self.root)
        banks.add_question("Willing to relocate?", "Yes", root=self.root)
        report = readiness.build_readiness_report(self.root)
        self.assertEqual(report["operations"]["answer_bank_reuse"]["status"], "Needs review")

        profile_paths.profile_json(self.root).write_text(
            json.dumps({"schema_version": 1, "identity": ["broken"]}), encoding="utf-8"
        )
        report = readiness.build_readiness_report(self.root)
        self.assertEqual(report["operations"]["profile"]["status"], "Invalid")
        self.assertTrue(report["checks"]["profile"]["errors"])

    def test_report_and_redaction_never_expose_values_or_secrets(self):
        self.ready_profile()
        banks.initialize(root=self.root)
        banks.add_question("Willing to relocate?", "Yes", root=self.root)
        secret_file = profile_paths.vault_path(self.root)
        secret_file.parent.mkdir(parents=True, exist_ok=True)
        secret_file.write_text("password = fixture-secret-value\n", encoding="utf-8")
        report = readiness.build_readiness_report(self.root)
        text = json.dumps(report) + readiness.render_report_text(report)
        for value in ("fixture-secret-value", "fixture@example.com", "555-010-0100",
                      "Fixture User", "FIXTURE USER", "Willing to relocate?"):
            self.assertNotIn(value, text)
        self.assertFalse(report["report_notes"]["vault_read"])
        self.assertFalse(report["report_notes"]["personal_values_included"])

        redacted = privacy.redact_secrets({
            "password": "hidden", "nested": {"api_key": "also-hidden", "name": "visible"},
            "text": "token = abc123",
        })
        self.assertEqual(redacted["password"], "[REDACTED]")
        self.assertEqual(redacted["nested"]["api_key"], "[REDACTED]")
        self.assertEqual(redacted["nested"]["name"], "visible")
        self.assertNotIn("abc123", redacted["text"])

    def test_cli_terminal_onboarding_flow(self):
        init = run_cli("onboarding.py", "init", env=self.env)
        self.assertEqual(init.returncode, 0, init.stderr)
        source = write_docx(Path(self.temp.name) / "resume.docx", RESUME_LINES)
        resume = run_cli("onboarding.py", "resume", str(source), env=self.env)
        self.assertEqual(resume.returncode, 0, resume.stderr)
        resume_payload = json.loads(resume.stdout)
        self.assertTrue(resume_payload["requires_review"])
        self.assertFalse(profile_paths.profile_json(self.root).read_text(
            encoding="utf-8").__contains__("FIXTURE USER"))

        unconfirmed = run_cli("onboarding.py", "confirm-resume", env=self.env)
        self.assertEqual(unconfirmed.returncode, 1)
        confirmed = run_cli("onboarding.py", "confirm-resume", "--approve", env=self.env)
        self.assertEqual(confirmed.returncode, 0, confirmed.stderr)
        self.assertIn("FIXTURE USER",
                      profile_paths.profile_json(self.root).read_text(encoding="utf-8"))

        pref = run_cli("onboarding.py", "preferences", "set", "target_titles",
                       '["ADAS Validation Engineer"]', env=self.env)
        self.assertEqual(pref.returncode, 0, pref.stderr)
        tracker = run_cli("onboarding.py", "tracker-init", env=self.env)
        self.assertEqual(tracker.returncode, 0, tracker.stderr)
        status = run_cli("onboarding.py", "tracker-status", env=self.env)
        self.assertEqual(status.returncode, 0, status.stderr)
        report = run_cli("onboarding.py", "status", env=self.env)
        self.assertEqual(report.returncode, 0, report.stderr)
        payload = json.loads(report.stdout)
        self.assertEqual(payload["operations"]["tracker"]["status"], "Ready")
        self.assertEqual(payload["operations"]["profile"]["status"], "Ready")


if __name__ == "__main__":
    unittest.main()
