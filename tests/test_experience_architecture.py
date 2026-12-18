"""End-to-end tests for the employer -> role -> projects experience architecture.

All fixtures are synthetic and use temporary profile roots only.
"""
from __future__ import annotations

import base64
import copy
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import unittest
import zipfile
from datetime import date
from pathlib import Path
from xml.sax.saxutils import escape

ROOT = Path(__file__).resolve().parents[1]
for sub in ("scripts", "scripts/runtime", "scripts/scan", "scripts/tailoring"):
    path = str(ROOT / sub)
    if path not in sys.path:
        sys.path.insert(0, path)

import profile_paths  # noqa: E402
import ui_server  # noqa: E402
from services import (  # noqa: E402
    candidate_evidence_service as evidence_service,
    experience_model,
    jd_analysis_service,
    matching_service,
    profile_service,
    resume_service,
    tracker_service,
    ui_api_service,
    workflow_service as wf,
    answer_bank_service as banks,
)

TODAY = date.today().isoformat()

FORD_RESUME = """Fixture User
fixture@example.com | 555-010-0100 | Detroit, MI
SKILLS
Python, CANoe, HIL, QNX, Android Automotive, ADAS validation, camera validation, vehicle integration
EXPERIENCE
Lead Software Validation Engineer
Ford Motor Company (Contractor) | February 2021 - Present
Verified role-level responsibility
FNV3 / FNV3.X | January 2023 - Present
- Android Automotive validation with QNX
- Built HIL automation in Python and CANoe
FNV4 | July 2024 - August 2025
- Camera validation and vehicle integration
- Validated gateway features
FNV2 / SYNC4 | March 2022 - December 2023
- QNX infotainment validation
- Ran regression tests
EDUCATION
B.S. Mechanical Engineering
PROJECTS
ADAS Sensor Test Rig | 2022
Built Python data acquisition harness
"""


def call(root, method: str, path: str, payload=None, **kwargs):
    return ui_api_service.dispatch(method, path, payload, root=root, **kwargs)


def assert_ok(result):
    status, payload = result
    assert status == 200 and payload.get("ok") is not False, (status, payload)
    return payload


def write_docx(path: Path, lines: list[str]) -> Path:
    paragraphs = "".join(
        f"<w:p><w:r><w:t>{escape(line)}</w:t></w:r></w:p>" for line in lines
    )
    document = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{paragraphs}</w:body></w:document>"
    )
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("word/document.xml", document)
    return path


def pdf_text(path: Path) -> str:
    from pypdf import PdfReader

    return "\n".join(page.extract_text() or "" for page in PdfReader(str(path)).pages)


def make_structured_profile(temp_dir: str) -> tuple[Path, Path, bytes]:
    root = Path(temp_dir) / "profile"
    assert profile_service.initialize_profile(root)["ok"]
    source = Path(temp_dir) / "ford_resume.txt"
    source.write_text(FORD_RESUME, encoding="utf-8")
    original = source.read_bytes()
    created = resume_service.create_review_artifact(source, root)
    assert created["ok"], created
    confirmed = resume_service.confirm_review(root, approve=True)
    assert confirmed["ok"], confirmed
    profile = profile_service.read_profile(root)["profile"]
    profile["work_authorization"] = {"status": "US citizen"}
    profile["preferences"] = {
        "target_titles": ["ADAS Validation Engineer"],
        "locations": ["Detroit, MI"],
        "work_modes": ["hybrid"],
    }
    saved = profile_service.save_profile(profile, root)
    assert saved["ok"], saved
    master = profile_paths.resume_dir(root) / source.name
    return root, master, original


def base_tailoring_config(summary: str, experience_projects: list[str]) -> dict:
    return {
        "summary": summary,
        "skills": [["Tools", "Python, CANoe"]],
        "project_order": [],
        "experience_project_order": experience_projects,
        "cover_paras": ["Fixture cover paragraph."],
        "cover_company": "Ford Motor Company",
        "cover_addr": "Detroit, MI",
    }


def render_resume_html(root: Path, config: dict, temp_dir: str) -> str:
    """Render resume HTML in a subprocess so module-level tailoring-base state is isolated."""
    cfg_path = Path(temp_dir) / "render_config.json"
    cfg_path.write_text(json.dumps(config), encoding="utf-8")
    env = {**os.environ, profile_paths.ENV_VAR: str(root),
           "PYTHONDONTWRITEBYTECODE": "1"}
    code = (
        "import json, sys; "
        f"sys.path.insert(0, {str(ROOT / 'scripts' / 'runtime')!r}); "
        f"sys.path.insert(0, {str(ROOT / 'scripts' / 'tailoring')!r}); "
        "import gen; "
        f"cfg=json.load(open({str(cfg_path)!r}, encoding='utf-8')); "
        "print(gen.render_resume(cfg))"
    )
    result = subprocess.run(
        [sys.executable, "-B", "-c", code], cwd=ROOT, env=env,
        capture_output=True, text=True, check=False,
    )
    return result


def install_tailoring_base(root: Path, data: dict) -> None:
    (profile_paths.resume_dir(root) / "tailoring-base.json").write_text(
        json.dumps(data), encoding="utf-8"
    )


def save_synthetic_profile(root: Path, experience, *, projects=None) -> dict:
    profile = profile_service.read_profile(root)["profile"]
    profile["identity"] = {
        "legal_name": "Fixture User",
        "email": "fixture@example.com",
        "phone": "555-010-0100",
    }
    profile["skills"] = ["Python", "CANoe", "HIL"]
    profile["experience"] = experience
    profile["education"] = ["B.S. Mechanical Engineering"]
    if projects is not None:
        profile["projects"] = projects
    saved = profile_service.save_profile(profile, root)
    assert saved["ok"], saved
    return saved


class ExperienceParsingTests(unittest.TestCase):
    def test_ford_role_with_projects_keeps_one_employment_and_project_metadata(self):
        parsed = resume_service.parse_resume_text(FORD_RESUME)
        self.assertEqual(len(parsed["experience"]), 1)
        role = parsed["experience"][0]
        self.assertEqual(role["title"], "Lead Software Validation Engineer")
        self.assertEqual(role["employer"], "Ford Motor Company (Contractor)")
        self.assertEqual(role["dates"], "February 2021 - Present")
        self.assertEqual(role["details"], ["Verified role-level responsibility"])
        self.assertEqual([p["name"] for p in role["projects"]],
                         ["FNV3 / FNV3.X", "FNV4", "FNV2 / SYNC4"])
        self.assertEqual([p["dates"] for p in role["projects"]], [
            "January 2023 - Present",
            "July 2024 - August 2025",
            "March 2022 - December 2023",
        ])
        self.assertEqual(role["projects"][0]["details"], [
            "Android Automotive validation with QNX",
            "Built HIL automation in Python and CANoe",
        ])
        self.assertEqual(parsed["employment_dates"], ["February 2021 - Present"])
        self.assertEqual(parsed["employers"], ["Ford Motor Company (Contractor)"])
        self.assertEqual(parsed["job_titles"], ["Lead Software Validation Engineer"])
        self.assertEqual(parsed["professional_experience"], [
            "Lead Software Validation Engineer | Ford Motor Company (Contractor) | February 2021 - Present"
        ])
        self.assertEqual(parsed["review_flags"], [])

    def test_multiple_employers_roles_and_date_formats(self):
        text = """Fixture User
fixture@example.com
EXPERIENCE
Senior Validation Engineer
Fixture Motors | February 2021 – Present
- Role bullet

FNV4 | July 2024 - August 2025
- Project bullet

ADAS Test Engineer
Fixture Motors | 01/2020 - 12/2022
- Prior role bullet

Systems Validation Engineer | Other Motors | 2023 to Present
- Other role bullet
"""
        parsed = resume_service.parse_resume_text(text)
        roles = parsed["experience"]
        self.assertEqual(len(roles), 3)
        self.assertEqual(roles[0]["title"], "Senior Validation Engineer")
        self.assertEqual(roles[0]["employer"], "Fixture Motors")
        self.assertEqual(roles[0]["dates"], "February 2021 – Present")
        self.assertEqual(len(roles[0]["projects"]), 1)
        self.assertEqual(roles[0]["projects"][0]["dates"], "July 2024 - August 2025")
        self.assertEqual(roles[1]["title"], "ADAS Test Engineer")
        self.assertEqual(roles[1]["dates"], "01/2020 - 12/2022")
        self.assertEqual(roles[2]["title"], "Systems Validation Engineer")
        self.assertEqual(roles[2]["employer"], "Other Motors")
        self.assertEqual(roles[2]["dates"], "2023 to Present")
        self.assertEqual(parsed["employment_dates"], [
            "February 2021 – Present", "01/2020 - 12/2022", "2023 to Present"])

    def test_role_without_projects_and_projects_without_dates(self):
        text = """Fixture User
fixture@example.com
EXPERIENCE
Validation Engineer
Fixture Motors | 2020 - Present
- Role bullet

Project: FNV5 Platform
- Project bullet without date
"""
        parsed = resume_service.parse_resume_text(text)
        self.assertEqual(len(parsed["experience"]), 1)
        role = parsed["experience"][0]
        self.assertEqual(role["details"], ["Role bullet"])
        self.assertEqual(role["projects"], [
            {"name": "FNV5 Platform", "dates": "", "details": ["Project bullet without date"]}
        ])

        no_projects = resume_service.parse_resume_text(
            "Fixture User\nEXPERIENCE\nValidation Engineer\nFixture Motors | 2020 - Present\n- Ran tests\n"
        )
        self.assertEqual(len(no_projects["experience"]), 1)
        self.assertNotIn("projects", no_projects["experience"][0])

    def test_dates_inside_descriptions_are_not_project_or_employment_timelines(self):
        text = """Fixture User
fixture@example.com
EXPERIENCE
Validation Engineer
Fixture Motors | 2020 - Present
- Reduced test time between January 2024 and March 2025
- Supported model years 2021 - 2024
Project: FNV4 | July 2024 - August 2025
- Validated gateway between 2024 - 2025
- Updated model year 2025 - 2026 roadmap
"""
        parsed = resume_service.parse_resume_text(text)
        self.assertEqual(len(parsed["experience"]), 1)
        role = parsed["experience"][0]
        self.assertEqual(role["details"], [
            "Reduced test time between January 2024 and March 2025",
            "Supported model years 2021 - 2024",
        ])
        self.assertEqual(len(role["projects"]), 1)
        project = role["projects"][0]
        self.assertEqual(project["name"], "FNV4")
        self.assertEqual(project["dates"], "July 2024 - August 2025")
        self.assertEqual(project["details"], [
            "Validated gateway between 2024 - 2025",
            "Updated model year 2025 - 2026 roadmap",
        ])

    def test_ambiguous_section_preserves_content_for_review_without_blank_roles(self):
        text = """Fixture User
fixture@example.com
EXPERIENCE
Some unlabelled experience content
2021 - 2023
More content without a clear employer
"""
        parsed = resume_service.parse_resume_text(text)
        self.assertEqual(parsed["experience"], [])
        self.assertTrue(parsed["review_flags"])
        self.assertEqual(parsed["unassigned_experience"], [
            "Some unlabelled experience content",
            "2021 - 2023",
            "More content without a clear employer",
        ])
        combined = " ".join(parsed["unassigned_experience"])
        self.assertIn("unlabelled experience content", combined)
        self.assertIn("More content", combined)

    def test_legacy_flat_resume_and_supported_formats_preserve_master_bytes(self):
        legacy = """FIXTURE USER
fixture@example.com | 555-010-0100 | Detroit, MI
SKILLS
Python, CANoe
EXPERIENCE
ADAS Validation Engineer
Fixture Motors | Jan 2022 - Present
Ran HIL regression tests and logged defects
EDUCATION
B.S. Mechanical Engineering
"""
        parsed = resume_service.parse_resume_text(legacy)
        self.assertEqual(parsed["experience"], [{
            "title": "ADAS Validation Engineer",
            "employer": "Fixture Motors",
            "dates": "Jan 2022 - Present",
            "details": ["Ran HIL regression tests and logged defects"],
        }])
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "profile"
            profile_service.initialize_profile(root)
            for filename, writer in [
                ("ford.txt", "txt"),
                ("ford.md", "md"),
                ("ford.docx", "docx"),
            ]:
                source = Path(temp_dir) / filename
                if writer == "docx":
                    write_docx(source, FORD_RESUME.splitlines())
                else:
                    source.write_text(FORD_RESUME, encoding="utf-8")
                raw = source.read_bytes()
                extracted = resume_service.extract_resume(source)
                self.assertTrue(extracted["ok"], extracted)
                self.assertEqual(len(extracted["extracted"]["experience"]), 1)
                self.assertEqual(len(extracted["extracted"]["experience"][0]["projects"]), 3)
                # Use separate roots per format to avoid master-resume preservation conflict.
                if filename != "ford.txt":
                    subroot = Path(temp_dir) / f"profile_{writer}"
                    profile_service.initialize_profile(subroot)
                    created = resume_service.create_review_artifact(source, subroot)
                    self.assertTrue(created["ok"], created)
                    self.assertEqual(Path(created["master_resume"]).read_bytes(), raw)
                    self.assertEqual(source.read_bytes(), raw)
            # Text format master preservation in a fresh root.
            txt_source = Path(temp_dir) / "ford.txt"
            subroot = Path(temp_dir) / "profile_txt"
            profile_service.initialize_profile(subroot)
            created = resume_service.create_review_artifact(txt_source, subroot)
            self.assertTrue(created["ok"], created)
            self.assertEqual(Path(created["master_resume"]).read_bytes(),
                             txt_source.read_bytes())


class ExperienceReviewProfileTests(unittest.TestCase):
    def test_review_edit_save_reopen_confirm_persists_nested_experience(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "profile"
            profile_service.initialize_profile(root)
            source = Path(temp_dir) / "ford_resume.txt"
            source.write_text(FORD_RESUME, encoding="utf-8")
            original_bytes = source.read_bytes()
            created = resume_service.create_review_artifact(source, root)
            self.assertTrue(created["ok"], created)
            master = Path(created["master_resume"])
            self.assertEqual(master.read_bytes(), original_bytes)

            review = assert_ok(call(root, "GET", "/api/resume/review"))
            extracted = copy.deepcopy(review["extracted"])
            extracted["experience"][0]["legacy_metadata"] = "keep-role"
            extracted["experience"][0]["projects"][1]["source_metadata"] = "keep-project"
            extracted["experience"][0]["projects"][1]["dates"] = "August 2024 - September 2025"
            extracted["experience"][0]["projects"][1]["details"] = [
                "Camera validation and vehicle integration updated"
            ]
            # Deliberately stale derived arrays must not override structured experience.
            extracted["employers"] = ["STALE EMPLOYER"]
            extracted["employment_dates"] = ["STALE DATE"]
            updated = assert_ok(call(root, "PUT", "/api/resume/review", {"extracted": extracted}))
            cleaned = updated["artifact"]["extracted"]
            self.assertEqual(cleaned["employers"], ["Ford Motor Company (Contractor)"])
            self.assertEqual(cleaned["employment_dates"], ["February 2021 - Present"])
            self.assertEqual(cleaned["experience"][0]["legacy_metadata"], "keep-role")
            project = cleaned["experience"][0]["projects"][1]
            self.assertEqual(project["name"], "FNV4")
            self.assertEqual(project["dates"], "August 2024 - September 2025")
            self.assertEqual(project["details"],
                             ["Camera validation and vehicle integration updated"])
            self.assertEqual(project["source_metadata"], "keep-project")

            # Reopen after save.
            reopened = assert_ok(call(root, "GET", "/api/resume/review"))
            self.assertEqual(reopened["extracted"]["experience"][0]["projects"][1]["dates"],
                             "August 2024 - September 2025")
            self.assertEqual(len(reopened["extracted"]["experience"]), 1)
            self.assertEqual(len(reopened["extracted"]["experience"][0]["projects"]), 3)

            confirmed = assert_ok(call(root, "POST", "/api/resume/confirm", {"approve": True}))
            self.assertTrue(confirmed["confirmed"])
            stored = json.loads(profile_paths.profile_json(root).read_text(encoding="utf-8"))
            self.assertEqual(stored["schema_version"], 1)
            self.assertEqual(len(stored["experience"]), 1)
            role = stored["experience"][0]
            self.assertEqual(role["employer"], "Ford Motor Company (Contractor)")
            self.assertEqual(role["dates"], "February 2021 - Present")
            self.assertEqual(len(role["projects"]), 3)
            self.assertEqual(role["projects"][1]["dates"], "August 2024 - September 2025")
            self.assertEqual(role["legacy_metadata"], "keep-role")
            self.assertEqual(role["projects"][1]["source_metadata"], "keep-project")
            self.assertTrue(profile_service.validate_profile(stored)["valid"])
            self.assertEqual(stored.get("employers"), None)
            self.assertEqual(master.read_bytes(), original_bytes)
            self.assertEqual(source.read_bytes(), original_bytes)

    def test_malformed_optional_projects_are_rejected_safely_without_crashing(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "profile"
            profile_service.initialize_profile(root)
            source = Path(temp_dir) / "ford_resume.txt"
            source.write_text(FORD_RESUME, encoding="utf-8")
            self.assertTrue(resume_service.create_review_artifact(source, root)["ok"])
            review = assert_ok(call(root, "GET", "/api/resume/review"))
            bad = copy.deepcopy(review["extracted"])
            bad["experience"][0]["projects"] = "not-a-list"
            status, response = call(root, "PUT", "/api/resume/review", {"extracted": bad})
            self.assertEqual(status, 400)
            self.assertFalse(response["ok"])
            bad2 = copy.deepcopy(review["extracted"])
            bad2["experience"][0]["projects"] = ["not-an-object"]
            status2, response2 = call(root, "PUT", "/api/resume/review", {"extracted": bad2})
            self.assertEqual(status2, 400)
            self.assertFalse(response2["ok"])

            malformed_profile = profile_service.empty_profile()
            malformed_profile["identity"] = {"legal_name": "Fixture User"}
            malformed_profile["experience"] = [{
                "title": "Role",
                "projects": [{"name": 123, "details": "not-a-list"}],
            }]
            validation = profile_service.validate_profile(malformed_profile)
            self.assertFalse(validation["valid"])
            self.assertTrue(any("projects" in error for error in validation["errors"]))
            # Evidence/tailoring helpers tolerate malformed optional data without raising.
            evidence = evidence_service.build_candidate_evidence(malformed_profile)
            self.assertIsInstance(evidence["experience"], list)
            normalized = experience_model.normalize_experience_records(
                [{"title": "Role", "projects": "bad"}]
            )
            self.assertEqual(normalized[0]["projects"], [])


class ExperienceEvidenceMatchingTests(unittest.TestCase):
    def setUp(self):
        jd_analysis_service.clear_analysis_cache()

    def test_candidate_evidence_preserves_relationship_and_avoids_duplicate_details(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root, _master, _original = make_structured_profile(temp_dir)
            profile = profile_service.read_profile(root)["profile"]
            evidence = evidence_service.build_candidate_evidence(profile)
            self.assertTrue(evidence["usable"])
            self.assertEqual(len(evidence["experience"]), 1)
            role = evidence["experience"][0]
            self.assertEqual(role["employer"], "Ford Motor Company (Contractor)")
            self.assertEqual(role["dates"], "February 2021 - Present")
            self.assertEqual(len(role["projects"]), 3)
            self.assertEqual(role["projects"][0]["name"], "FNV3 / FNV3.X")
            self.assertIn("Android Automotive validation with QNX",
                          role["projects"][0]["details"])
            # Each role/project detail is represented once (no duplicate flattening).
            self.assertEqual(evidence["text"].count("Verified role-level responsibility"), 1)
            for detail in [
                "Android Automotive validation with QNX",
                "Built HIL automation in Python and CANoe",
                "Camera validation and vehicle integration",
                "QNX infotainment validation",
            ]:
                self.assertEqual(evidence["text"].count(detail), 1, detail)
            for term in ("python", "canoe", "qnx", "android automotive", "camera validation"):
                self.assertIn(term, evidence["normalized_text"])
            self.assertIsNone(evidence["experience_years"])
            self.assertEqual(evidence["titles"], ["Lead Software Validation Engineer"])
            self.assertEqual(evidence["employers"], ["Ford Motor Company (Contractor)"])

    def test_matching_structured_project_terms_and_baseline_preserved(self):
        baseline_profile = {
            "schema_version": 1,
            "identity": {"legal_name": "Fixture User", "email": "fixture@example.com",
                         "phone": "555-010-0100"},
            "work_authorization": {"status": "US citizen"},
            "skills": ["Python", "CANoe", "HIL", "ADAS validation", "test automation",
                       "requirements analysis"],
            "experience": [{
                "title": "ADAS Validation Engineer",
                "employer": "Fixture Motors",
                "dates": "2020 - Present",
                "details": [
                    "Developed HIL test plans and test automation for ADAS features",
                    "Analyzed requirements and logged defects",
                ],
            }],
            "education": ["B.S. Mechanical Engineering"],
            "projects": ["ADAS sensor test rig"],
            "certifications": ["Example Safety Certificate"],
            "years_experience": 5,
        }
        baseline_jd = """ADAS Validation Engineer
Fixture Motors - Detroit, MI (Hybrid)
Required Qualifications:
- 3+ years of experience in ADAS validation
- Strong Python and CANoe experience
- Experience with HIL testing and test automation
- Analyze requirements and log defects
- Bachelor's degree in engineering
Preferred Qualifications:
- CANape experience
- ISO 26262 knowledge
Responsibilities:
- Develop and execute HIL test plans for ADAS features
- Analyze requirements and log defects
"""
        baseline = matching_service.evaluate_job(
            {"jd_text": baseline_jd, "title": "ADAS Validation Engineer",
             "company": "Fixture Motors", "location": "Detroit, MI",
             "url": "https://example.com/job/1", "job_id": "J1"},
            profile=baseline_profile,
        )
        self.assertEqual(baseline["tier"], "A")
        self.assertEqual(baseline["match_score"], 86)
        self.assertEqual(baseline["status"], "Complete")

        with tempfile.TemporaryDirectory() as temp_dir:
            root, _master, _original = make_structured_profile(temp_dir)
            profile = profile_service.read_profile(root)["profile"]
            profile.pop("years_experience", None)
            profile.pop("total_experience_years", None)
            profile.pop("experience_years", None)
            jd = """ADAS Validation Engineer
Ford Motor Company - Detroit, MI (Hybrid)
Required Qualifications:
- 5+ years of experience in ADAS validation
- Python and CANoe required
- QNX and Android Automotive required
- Camera validation and vehicle integration required
- Bachelor's degree in engineering
Responsibilities:
- Validate infotainment and ADAS camera features
"""
            result = matching_service.evaluate_job(
                {"jd_text": jd, "title": "ADAS Validation Engineer",
                 "company": "Ford Motor Company", "location": "Detroit, MI",
                 "url": "https://example.com/job/2", "job_id": "J2"},
                profile=profile,
            )
            self.assertIn(result["tier"], ("A", "B"))
            joined = json.dumps(result)
            self.assertIn("qnx", joined.lower())
            self.assertIn("android automotive", joined.lower())
            self.assertIn("camera validation", joined.lower())
            # Project dates do not become experience years; missing explicit total years requires
            # confirmation instead of being inferred from project/employment timelines.
            self.assertIn("5+ years of experience in ADAS validation",
                          result["items_requiring_confirmation"])
            self.assertEqual(evidence_service.build_candidate_evidence(profile)["experience_years"],
                             None)


class ExperienceTailoringPipelineTests(unittest.TestCase):
    def _discover(self, root: Path, *, title: str, jd_text: str, job_id: str) -> str:
        posting = {
            "title": title,
            "company": "Ford Motor Company (Contractor)",
            "location": "Detroit, MI",
            "posted": TODAY,
            "url": f"https://example.com/jobs/{job_id}",
            "job_id": job_id,
            "source": "fixture-scanner",
            "jd_text": jd_text,
        }
        discovered = wf.discover_jobs(
            root, [posting], today=TODAY,
            companies=["Ford Motor Company (Contractor)", "Ford Motor Company"],
        )
        self.assertTrue(discovered["ok"], discovered)
        self.assertTrue(discovered["opportunities"], discovered)
        return discovered["opportunities"][0]["workflow_key"]

    def _prepare(self, root: Path, key: str, config: dict) -> Path:
        brief = wf.ensure_tailoring_brief(root, key)
        self.assertTrue(brief["ok"], brief)
        self.assertEqual(len(brief["brief"]["verified_evidence"]["experience"]), 1)
        self.assertEqual(len(brief["brief"]["verified_evidence"]["experience"][0]["projects"]), 3)
        saved = wf.save_tailoring_config(root, key, config)
        self.assertTrue(saved["ok"], saved)
        prepared = wf.prepare_resume(root, key)
        self.assertTrue(prepared["ok"], prepared)
        generated = [Path(path) for path in prepared["generated_files"]
                     if path.endswith("_Resume.pdf")]
        self.assertTrue(generated, prepared)
        return generated[0]

    def test_two_jds_generate_different_project_selection_with_same_employment_hierarchy(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root, master, original = make_structured_profile(temp_dir)
            profile_before = profile_paths.profile_json(root).read_bytes()
            master_hash = hashlib.sha256(master.read_bytes()).hexdigest()
            jd1 = """ADAS Validation Engineer
Ford Motor Company - Detroit, MI (Hybrid)
Required Qualifications:
- 3+ years of experience in ADAS validation
- QNX and Android Automotive required
- Python and CANoe required
- Bachelor's degree in engineering
Responsibilities:
- Validate infotainment features
"""
            jd2 = """ADAS Validation Engineer
Ford Motor Company - Detroit, MI (Hybrid)
Required Qualifications:
- 3+ years of experience in ADAS validation
- Camera validation and vehicle integration required
- Python and CANoe required
- Bachelor's degree in engineering
Responsibilities:
- Validate ADAS camera features
"""
            key1 = self._discover(root, title="ADAS Validation Engineer",
                                  jd_text=jd1, job_id="FORD1")
            key2 = self._discover(root, title="ADAS Validation Engineer",
                                  jd_text=jd2, job_id="FORD2")
            cfg1 = base_tailoring_config(
                "Infotainment validation engineer with QNX and Android Automotive experience.",
                ["FNV2 / SYNC4", "FNV3 / FNV3.X"],
            )
            cfg2 = base_tailoring_config(
                "ADAS validation engineer with camera validation and vehicle integration experience.",
                ["FNV4", "FNV3 / FNV3.X"],
            )
            pdf1 = self._prepare(root, key1, cfg1)
            pdf2 = self._prepare(root, key2, cfg2)
            text1 = pdf_text(pdf1)
            text2 = pdf_text(pdf2)

            for text in (text1, text2):
                self.assertEqual(text.count("Lead Software Validation Engineer"), 1)
                self.assertEqual(text.count("Ford Motor Company (Contractor)"), 1)
                self.assertEqual(text.count("February 2021 - Present"), 1)
                self.assertNotIn("January 2023 - Present February 2021", text)

            self.assertIn("FNV2 / SYNC4", text1)
            self.assertIn("FNV3 / FNV3.X", text1)
            self.assertNotIn("FNV4", text1)
            self.assertIn("March 2022 - December 2023", text1)
            self.assertIn("January 2023 - Present", text1)
            self.assertLess(text1.index("FNV2 / SYNC4"), text1.index("FNV3 / FNV3.X"))

            self.assertIn("FNV4", text2)
            self.assertIn("FNV3 / FNV3.X", text2)
            self.assertNotIn("FNV2 / SYNC4", text2)
            self.assertIn("July 2024 - August 2025", text2)
            self.assertIn("January 2023 - Present", text2)
            self.assertLess(text2.index("FNV4"), text2.index("FNV3 / FNV3.X"))

            self.assertEqual(profile_paths.profile_json(root).read_bytes(), profile_before)
            self.assertEqual(hashlib.sha256(master.read_bytes()).hexdigest(), master_hash)
            self.assertEqual(master.read_bytes(), original)

    def test_structured_html_dom_contains_one_role_and_nested_projects(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root, _master, _original = make_structured_profile(temp_dir)
            cfg = base_tailoring_config(
                "ADAS validation engineer with camera validation.",
                ["FNV4", "FNV3 / FNV3.X", "FNV2 / SYNC4"],
            )
            cfg_path = Path(temp_dir) / "tailoring.json"
            cfg_path.write_text(json.dumps(cfg), encoding="utf-8")
            env = {**os.environ, profile_paths.ENV_VAR: str(root),
                   "PYTHONDONTWRITEBYTECODE": "1"}
            code = (
                "import json, sys; "
                f"sys.path.insert(0, {str(ROOT / 'scripts' / 'runtime')!r}); "
                f"sys.path.insert(0, {str(ROOT / 'scripts' / 'tailoring')!r}); "
                "import gen; "
                f"cfg=json.load(open({str(cfg_path)!r}, encoding='utf-8')); "
                "print(gen.render_resume(cfg))"
            )
            result = subprocess.run(
                [sys.executable, "-B", "-c", code], cwd=ROOT, env=env,
                capture_output=True, text=True, check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            output = result.stdout
            self.assertEqual(output.count('<div class="job">'), 1)
            self.assertEqual(output.count('<div class="sub">'), 3)
            self.assertEqual(re.findall(r'<div class="job-title">([^<]+)</div>', output),
                             ["Lead Software Validation Engineer"])
            self.assertEqual(re.findall(r'<div class="job-meta">([^<]+)</div>', output),
                             ["February 2021 - Present"])
            self.assertEqual(re.findall(r'<div class="sub-name">([^<]+)</div>', output),
                             ["FNV4", "FNV3 / FNV3.X", "FNV2 / SYNC4"])
            self.assertEqual(re.findall(r'<div class="sub-meta">([^<]+)</div>', output), [
                "July 2024 - August 2025",
                "January 2023 - Present",
                "March 2022 - December 2023",
            ])
            self.assertNotIn("September 2025</div>\n        <div class=\"job-meta\">", output)

    def test_legacy_tailoring_base_and_project_order_still_generate_resume(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "profile"
            profile_service.initialize_profile(root)
            profile = profile_service.read_profile(root)["profile"]
            profile["identity"] = {
                "legal_name": "Fixture User",
                "email": "fixture@example.com",
                "phone": "555-010-0100",
            }
            profile["skills"] = ["Python"]
            profile["experience"] = [{
                "title": "Profile Flat Role",
                "employer": "Profile Employer",
                "dates": "2020 - Present",
                "details": ["Profile flat bullet"],
            }]
            profile["education"] = ["Profile Education"]
            profile_service.save_profile(profile, root)
            base = {
                "PROJECTS": {
                    "proj_a": {"name": "Legacy Project A", "meta": "2022",
                               "desc": "Legacy project A description"},
                    "proj_b": {"name": "Legacy Project B", "meta": "2023",
                               "desc": "Legacy project B description"},
                },
                "EXPERIENCE": (
                    "<p><strong>Legacy Role Marker</strong>, Legacy Employer</p>"
                    "<ul><li>Legacy HTML bullet</li></ul>"
                ),
                "EDUCATION": "<p>Legacy Education Marker</p>",
            }
            (profile_paths.resume_dir(root) / "tailoring-base.json").write_text(
                json.dumps(base), encoding="utf-8")
            job = profile_paths.current_dir(root) / "Fixture_Legacy_2026"
            job.mkdir(parents=True, exist_ok=True)
            (job / "job-description.md").write_text(
                "ADAS Validation Engineer — Python", encoding="utf-8")
            config = {
                "key": "fixture_legacy", "folder": job.name,
                "summary": "Legacy summary.",
                "skills": [["Tools", "Python"]],
                "project_order": ["proj_b", "proj_a"],
                "experience_project_order": [],
                "cover_paras": ["Legacy cover letter."],
                "cover_company": "Fixture Motors", "cover_addr": "Detroit, MI",
            }
            (job / "tailoring.json").write_text(json.dumps(config), encoding="utf-8")
            env = {**os.environ, profile_paths.ENV_VAR: str(root),
                   "PYTHONDONTWRITEBYTECODE": "1"}
            result = subprocess.run(
                [sys.executable, "-B", str(ROOT / "scripts" / "tailoring" / "build_all.py"),
                 "fixture_legacy"],
                cwd=ROOT, env=env, capture_output=True, text=True, check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            text = pdf_text(job / "Fixture_User_Resume.pdf")
            # Confirmed flat profile employment is authoritative; legacy EXPERIENCE HTML is ignored.
            self.assertIn("Profile Flat Role", text)
            self.assertIn("Profile Employer", text)
            self.assertIn("Profile flat bullet", text)
            self.assertNotIn("Legacy Role Marker", text)
            self.assertNotIn("Legacy HTML bullet", text)
            # Legacy EDUCATION and PROJECTS/project_order remain supported separately.
            self.assertIn("Legacy Education Marker", text)
            self.assertIn("Legacy Project B", text)
            self.assertIn("Legacy Project A", text)
            self.assertLess(text.index("Legacy Project B"), text.index("Legacy Project A"))

    def test_legacy_experience_html_is_used_only_when_confirmed_employment_is_empty(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "profile"
            profile_service.initialize_profile(root)
            profile = profile_service.read_profile(root)["profile"]
            profile["identity"] = {
                "legal_name": "Fixture User",
                "email": "fixture@example.com",
                "phone": "555-010-0100",
            }
            profile["skills"] = ["Python"]
            profile["experience"] = []
            profile_service.save_profile(profile, root)
            base = {
                "PROJECTS": {
                    "proj_a": {"name": "Legacy Project A", "meta": "2022",
                               "desc": "Legacy project A description"},
                },
                "EXPERIENCE": (
                    "<p><strong>Legacy Role Marker</strong>, Legacy Employer</p>"
                    "<ul><li>Legacy HTML bullet</li></ul>"
                ),
                "EDUCATION": "<p>Legacy Education Marker</p>",
            }
            (profile_paths.resume_dir(root) / "tailoring-base.json").write_text(
                json.dumps(base), encoding="utf-8")
            job = profile_paths.current_dir(root) / "Fixture_Legacy_Empty_2026"
            job.mkdir(parents=True, exist_ok=True)
            (job / "job-description.md").write_text(
                "ADAS Validation Engineer — Python", encoding="utf-8")
            config = {
                "key": "fixture_legacy_empty", "folder": job.name,
                "summary": "Legacy summary.",
                "skills": [["Tools", "Python"]],
                "project_order": ["proj_a", "proj_a"],
                "experience_project_order": [],
                "cover_paras": ["Legacy cover letter."],
                "cover_company": "Fixture Motors", "cover_addr": "Detroit, MI",
            }
            (job / "tailoring.json").write_text(json.dumps(config), encoding="utf-8")
            env = {**os.environ, profile_paths.ENV_VAR: str(root),
                   "PYTHONDONTWRITEBYTECODE": "1"}
            result = subprocess.run(
                [sys.executable, "-B", str(ROOT / "scripts" / "tailoring" / "build_all.py"),
                 "fixture_legacy_empty"],
                cwd=ROOT, env=env, capture_output=True, text=True, check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            text = pdf_text(job / "Fixture_User_Resume.pdf")
            self.assertIn("Legacy Role Marker", text)
            self.assertIn("Legacy HTML bullet", text)
            self.assertIn("Legacy Education Marker", text)
            self.assertEqual(text.count("Legacy Project A"), 1)

    def test_pdf_verifier_detects_duplicate_missing_and_misassociated_structure(self):
        import verify_pdf
        experience = [{
            "title": "Lead Software Validation Engineer",
            "employer": "Ford Motor Company (Contractor)",
            "dates": "February 2021 - Present",
            "details": ["Verified role-level responsibility"],
            "projects": [{
                "name": "FNV4",
                "dates": "July 2024 - August 2025",
                "details": ["Camera validation and vehicle integration"],
            }],
        }]
        good = (
            "Fixture User Lead Software Validation Engineer February 2021 - Present "
            "Ford Motor Company (Contractor) Verified role-level responsibility "
            "FNV4 July 2024 - August 2025 Camera validation and vehicle integration " + "A" * 150
        )
        valid, errors = verify_pdf.verify_text(
            good, "Fixture User", 1, structured_experience=experience)
        self.assertTrue(valid, errors)
        duplicate = good + " Lead Software Validation Engineer February 2021 - Present"
        valid, errors = verify_pdf.verify_text(
            duplicate, "Fixture User", 1, structured_experience=experience)
        self.assertFalse(valid)
        self.assertTrue(any("duplicate employment" in error for error in errors))
        missing_date = good.replace("February 2021 - Present", "")
        valid, errors = verify_pdf.verify_text(
            missing_date, "Fixture User", 1, structured_experience=experience)
        self.assertFalse(valid)
        self.assertTrue(any("employment dates" in error for error in errors))
        misassociated = good.replace(
            "FNV4 July 2024 - August 2025", "FNV4")
        valid, errors = verify_pdf.verify_text(
            misassociated, "Fixture User", 1, structured_experience=experience)
        self.assertFalse(valid)
        self.assertTrue(any("project dates" in error for error in errors))


class ExperienceBackwardCompatibilityTests(unittest.TestCase):
    def test_legacy_flat_profile_shapes_evidence_and_review_artifacts(self):
        legacy_profile = profile_service.empty_profile()
        legacy_profile["identity"] = {"legal_name": "Fixture User"}
        legacy_profile["skills"] = ["Python"]
        legacy_profile["experience"] = [
            "Legacy String Role",
            {"title": "Legacy Dict Role", "employer": "Fixture Motors",
             "dates": "2020 - Present", "details": ["Legacy detail"]},
        ]
        legacy_profile["projects"] = ["Legacy standalone project"]
        self.assertTrue(profile_service.validate_profile(legacy_profile)["valid"])
        evidence = evidence_service.build_candidate_evidence(legacy_profile)
        self.assertTrue(evidence["usable"])
        self.assertEqual(evidence["titles"], ["Legacy String Role", "Legacy Dict Role"])
        self.assertEqual(evidence["employers"], ["Fixture Motors"])
        self.assertIn("Legacy detail", evidence["text"])
        self.assertEqual(evidence["projects"], ["Legacy standalone project"])
        normalized = experience_model.normalize_experience_records(
            legacy_profile["experience"])
        self.assertEqual(normalized[0]["title"], "Legacy String Role")
        self.assertEqual(normalized[1]["projects"], [])

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "profile"
            profile_service.initialize_profile(root)
            artifact_path = profile_paths.resume_review_artifact(root)
            artifact_path.write_text(json.dumps({
                "schema_version": 1, "status": "needs_review", "confirmed": False,
                "source_resume": {"filename": "legacy.txt", "format": "txt", "sha256": ""},
                "extracted": {
                    "identity": {"legal_name": "Fixture User"},
                    "experience": [
                        {"title": "Legacy Role", "employer": "Fixture Motors",
                         "dates": "2020 - Present", "details": ["Legacy bullet"]},
                    ],
                    "skills": ["Python"], "education": [], "projects": [],
                    "certifications": [], "employers": ["Fixture Motors"],
                    "job_titles": ["Legacy Role"],
                    "employment_dates": ["2020 - Present"],
                    "professional_experience": ["Legacy Role | Fixture Motors | 2020 - Present"],
                    "missing_sections": [],
                },
            }), encoding="utf-8")
            review = assert_ok(call(root, "GET", "/api/resume/review"))
            edited = copy.deepcopy(review["extracted"])
            edited["experience"][0]["details"] = ["Legacy bullet updated"]
            updated = assert_ok(call(root, "PUT", "/api/resume/review", {"extracted": edited}))
            self.assertEqual(updated["artifact"]["extracted"]["experience"][0]["details"],
                             ["Legacy bullet updated"])
            self.assertEqual(updated["artifact"]["extracted"]["employment_dates"],
                             ["2020 - Present"])
            confirmed = assert_ok(call(root, "POST", "/api/resume/confirm", {"approve": True}))
            self.assertTrue(confirmed["confirmed"])
            stored = profile_service.read_profile(root)["profile"]
            self.assertEqual(stored["experience"][0]["title"], "Legacy Role")
            self.assertEqual(stored["experience"][0]["details"], ["Legacy bullet updated"])

    def test_tracker_schema_and_structured_master_preservation(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root, master, original = make_structured_profile(temp_dir)
            self.assertTrue(tracker_service.initialize_tracker(root)["ok"])
            import openpyxl
            workbook = openpyxl.load_workbook(profile_paths.tracker_path(root))
            try:
                header = tuple(next(workbook["Applications"].iter_rows(
                    min_row=1, max_row=1, values_only=True)))
                self.assertEqual(header, (
                    "Date Applied", "Company", "Job Title", "Job ID", "Job URL", "Location",
                    "Posted Date", "Fit Score", "Portal/ATS", "Status", "Notes", "Match %",
                ))
                self.assertEqual(len(header), 12)
            finally:
                workbook.close()
            self.assertEqual(master.read_bytes(), original)
            profile = profile_service.read_profile(root)["profile"]
            self.assertEqual(len(profile["experience"][0]["projects"]), 3)


class ExperiencePrecedenceAndSelectionTests(unittest.TestCase):
    def test_confirmed_profile_employment_precedence_already_covered_for_all_shapes(self):
        flat_dict = {
            "title": "Flat Dict Role",
            "employer": "Flat Dict Employer",
            "dates": "2020 - Present",
            "details": ["Flat dict responsibility"],
        }
        nested = {
            "title": "Nested Role",
            "employer": "Nested Employer",
            "dates": "2021 - Present",
            "details": ["Nested role responsibility"],
            "projects": [{
                "name": "Nested Project One",
                "dates": "January 2022 - Present",
                "details": ["Nested project detail"],
            }],
        }
        flat_string_role = {"title": "Flat String Role"}
        cases = [
            ("flat_string", ["Flat String Role"], ["Flat String Role"]),
            ("flat_dict", [flat_dict], ["Flat Dict Role", "Flat Dict Employer",
                                       "Flat dict responsibility"]),
            ("mixed", [flat_dict, nested], [
                "Flat Dict Role", "Flat dict responsibility", "Nested Role",
                "Nested Employer", "Nested role responsibility",
                "Nested Project One", "Nested project detail",
            ]),
            ("nested_flat_string_mix", [flat_string_role, nested], [
                "Flat String Role", "Nested Role", "Nested Project One",
            ]),
        ]
        for label, experience, markers in cases:
            with self.subTest(shape=label), tempfile.TemporaryDirectory() as temp_dir:
                root = Path(temp_dir) / "profile"
                profile_service.initialize_profile(root)
                save_synthetic_profile(root, experience)
                install_tailoring_base(root, {
                    "PROJECTS": {},
                    "EXPERIENCE": (
                        "<p><strong>Legacy HTML Role Marker</strong></p>"
                        "<ul><li>Legacy HTML bullet</li></ul>"
                    ),
                    "EDUCATION": "<p>Legacy Education Marker</p>",
                })
                config = {
                    "key": "precedence", "folder": "Fixture_Precedence",
                    "summary": "Fixture summary.",
                    "skills": [["Tools", "Python, CANoe"]],
                    "project_order": [],
                    "experience_project_order": [],
                    "cover_paras": ["Fixture cover."],
                    "cover_company": "Fixture Motors",
                    "cover_addr": "Detroit, MI",
                }
                result = render_resume_html(root, config, temp_dir)
                self.assertEqual(result.returncode, 0, result.stderr)
                output = result.stdout
                for marker in markers:
                    self.assertIn(marker, output)
                self.assertNotIn("Legacy HTML Role Marker", output)
                self.assertNotIn("Legacy HTML bullet", output)
                self.assertEqual(output.count('<div class="job">'), len(experience))

    def test_global_explicit_allowlist_preserves_order_roles_and_details(self):
        experience = [
            {
                "title": "Role One",
                "employer": "Employer One",
                "dates": "2020 - Present",
                "details": ["Role one responsibility"],
                "projects": [
                    {"name": "Alpha Project", "dates": "2021",
                     "details": ["Alpha detail"]},
                    {"name": "Beta Project", "dates": "2022",
                     "details": ["Beta detail"]},
                ],
            },
            {
                "title": "Role Two",
                "employer": "Employer Two",
                "dates": "2019 - 2020",
                "details": ["Role two responsibility"],
                "projects": [
                    {"name": "Gamma Project", "dates": "2019",
                     "details": ["Gamma detail"]},
                    {"name": "Delta Project", "dates": "2020",
                     "details": ["Delta detail"]},
                ],
            },
        ]
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "profile"
            profile_service.initialize_profile(root)
            save_synthetic_profile(root, experience)
            install_tailoring_base(root, {
                "PROJECTS": {},
                "EXPERIENCE": "<p>Legacy marker</p>",
                "EDUCATION": "<p>Education</p>",
            })
            config = {
                "key": "selection", "folder": "Fixture_Selection",
                "summary": "Selection summary.",
                "skills": [["Tools", "Python"]],
                "project_order": [],
                "experience_project_order": [
                    "gamma project", "BETA PROJECT", "alpha project",
                    "Gamma Project",
                ],
                "cover_paras": ["Cover."],
                "cover_company": "Fixture Motors",
                "cover_addr": "Detroit, MI",
            }
            result = render_resume_html(root, config, temp_dir)
            self.assertEqual(result.returncode, 0, result.stderr)
            output = result.stdout
            self.assertEqual(output.count('<div class="job">'), 2)
            blocks = output.split('<div class="job">')[1:]
            role_one, role_two = blocks
            self.assertIn("Role one responsibility", role_one)
            self.assertIn("Role two responsibility", role_two)
            self.assertNotIn("Delta Project", output)
            self.assertNotIn("Delta detail", output)
            # Each allowlisted project stays under its own employer role in allowlist order.
            self.assertIn("Beta Project", role_one)
            self.assertIn("Alpha Project", role_one)
            self.assertNotIn("Gamma Project", role_one)
            self.assertLess(role_one.index("Beta Project"), role_one.index("Alpha Project"))
            self.assertIn("Gamma Project", role_two)
            self.assertNotIn("Beta Project", role_two)
            self.assertNotIn("Alpha Project", role_two)
            self.assertEqual(output.count("Gamma Project"), 1)

    def test_unknown_experience_project_names_raise_clear_errors(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "profile"
            profile_service.initialize_profile(root)
            experience = [{
                "title": "Role One", "employer": "Employer One",
                "dates": "2020 - Present", "details": ["Role detail"],
                "projects": [{"name": "Alpha Project", "dates": "2021",
                              "details": ["Alpha detail"]}],
            }]
            save_synthetic_profile(root, experience)
            install_tailoring_base(root, {
                "PROJECTS": {}, "EXPERIENCE": "", "EDUCATION": "<p>Education</p>"})
            config = {
                "key": "typo", "folder": "Fixture_Typo",
                "summary": "Summary.", "skills": [["Tools", "Python"]],
                "project_order": [],
                "experience_project_order": ["Alpha Project", "Alpah Project"],
                "cover_paras": ["Cover."], "cover_company": "Fixture Motors",
                "cover_addr": "Detroit, MI",
            }
            result = render_resume_html(root, config, temp_dir)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("unknown experience_project_order", result.stderr)
            self.assertIn("Alpah Project", result.stderr)
            evidence = evidence_service.build_candidate_evidence(
                profile_service.read_profile(root)["profile"])
            validation = wf.validate_tailoring_config(config, evidence)
            self.assertFalse(validation["valid"])
            self.assertEqual(validation["invalid_project_names"], ["Alpah Project"])
            self.assertIn("Alpah Project", validation["error"])

        with tempfile.TemporaryDirectory() as temp_dir:
            root, _master, _original = make_structured_profile(temp_dir)
            posting = {
                "title": "ADAS Validation Engineer",
                "company": "Ford Motor Company (Contractor)",
                "location": "Detroit, MI", "posted": TODAY,
                "url": "https://example.com/jobs/TYPO1", "job_id": "TYPO1",
                "source": "fixture-scanner",
                "jd_text": "ADAS Validation Engineer\nPython and CANoe required.",
            }
            discovered = wf.discover_jobs(
                root, [posting], today=TODAY,
                companies=["Ford Motor Company (Contractor)"])
            self.assertTrue(discovered["ok"], discovered)
            key = discovered["opportunities"][0]["workflow_key"]
            cfg = base_tailoring_config("Fixture summary.", ["FNV4", "Typo Project"])
            saved = wf.save_tailoring_config(root, key, cfg)
            self.assertFalse(saved["ok"])
            self.assertEqual(saved["invalid_project_names"], ["Typo Project"])
            self.assertIn("unknown experience_project_order", saved["error"])

    def test_empty_or_omitted_selection_keeps_automatic_order_and_legacy_keys_stay_separate(self):
        experience = [{
            "title": "Role One", "employer": "Employer One",
            "dates": "2020 - Present", "details": ["Role detail"],
            "projects": [
                {"name": "Alpha Project", "dates": "2021",
                 "details": ["camera validation work"]},
                {"name": "Beta Project", "dates": "2022",
                 "details": ["qnx infotainment work"]},
            ],
        }]
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "profile"
            profile_service.initialize_profile(root)
            save_synthetic_profile(root, experience)
            install_tailoring_base(root, {
                "PROJECTS": {
                    "legacy_key": {"name": "Legacy Key Project", "meta": "2023",
                                   "desc": "Legacy key description"},
                },
                "EXPERIENCE": "<p>Legacy marker</p>",
                "EDUCATION": "<p>Education</p>",
            })
            job = profile_paths.current_dir(root) / "Fixture_Automatic_2026"
            job.mkdir(parents=True, exist_ok=True)
            (job / "job-description.md").write_text(
                "ADAS role requiring QNX infotainment experience.", encoding="utf-8")
            base_config = {
                "key": "auto", "folder": job.name,
                "summary": "Summary.", "skills": [["Tools", "Python"]],
                "project_order": ["legacy_key"],
                "cover_paras": ["Cover."], "cover_company": "Fixture Motors",
                "cover_addr": "Detroit, MI",
            }
            for order_setting in (None, []):
                config = copy.deepcopy(base_config)
                if order_setting is not None:
                    config["experience_project_order"] = order_setting
                result = render_resume_html(root, config, temp_dir)
                self.assertEqual(result.returncode, 0, result.stderr)
                output = result.stdout
                self.assertIn("Role detail", output)
                self.assertIn("Alpha Project", output)
                self.assertIn("Beta Project", output)
                # JD relevance puts QNX project first when no explicit global allowlist is set.
                self.assertLess(output.index("Beta Project"), output.index("Alpha Project"))
                # Legacy project_order remains separate from nested project selection.
                self.assertIn("Legacy Key Project", output)
                self.assertEqual(output.count("Legacy Key Project"), 1)

    def test_duplicate_projects_are_deduped_in_role_legacy_and_standalone_sections(self):
        experience = [{
            "title": "Role One", "employer": "Employer One",
            "dates": "2020 - Present", "details": ["Role detail"],
            "projects": [
                {"name": "FNV4", "dates": "July 2024 - August 2025",
                 "details": ["Camera validation"]},
                {"name": " fnv4 ", "dates": "August 2024 - August 2025",
                 "details": ["Camera validation", "Extra merged detail"]},
                {"name": "FNV4 Extended", "dates": "2024",
                 "details": ["Extended detail"]},
            ],
        }]
        standalone_projects = [
            "FNV4 | 2024 - duplicate standalone identity",
            "FNV4 Extended | 2024 - duplicate extended standalone",
            "FNV4 Extended Platform | 2024 - distinct similar project",
            "FNV4 Extended Platform | 2024 - distinct similar project",
        ]
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "profile"
            profile_service.initialize_profile(root)
            save_synthetic_profile(root, experience, projects=standalone_projects)
            install_tailoring_base(root, {
                "PROJECTS": {
                    "legacy_fnv4": {"name": "fnv4", "meta": "2024",
                                    "desc": "duplicate nested legacy"},
                    "legacy_other": {"name": "Other Legacy Project", "meta": "2023",
                                     "desc": "Other legacy description"},
                },
                "EXPERIENCE": "<p>Legacy marker</p>",
                "EDUCATION": "<p>Education</p>",
            })
            legacy_config = {
                "key": "dupes_legacy", "folder": "Fixture_Dupes",
                "summary": "Summary.", "skills": [["Tools", "Python"]],
                "project_order": [
                    "legacy_fnv4", "legacy_fnv4", "legacy_other", "legacy_other",
                ],
                "experience_project_order": [],
                "cover_paras": ["Cover."], "cover_company": "Fixture Motors",
                "cover_addr": "Detroit, MI",
            }
            result = render_resume_html(root, legacy_config, temp_dir)
            self.assertEqual(result.returncode, 0, result.stderr)
            output = result.stdout
            self.assertEqual(output.count('<div class="sub-name">FNV4</div>'), 1)
            self.assertEqual(output.count('<div class="sub-name">FNV4 Extended</div>'), 1)
            self.assertEqual(output.count("Camera validation"), 1)
            self.assertEqual(output.count("Extra merged detail"), 1)
            self.assertEqual(output.count("Other Legacy Project"), 1)
            self.assertEqual(output.count("Other legacy description"), 1)
            self.assertNotIn("duplicate nested legacy", output)
            self.assertEqual(output.count('<div class="proj">'), 1)
            # Similar but distinct project is retained.
            self.assertIn("FNV4 Extended Platform", render_resume_html(
                root, {**legacy_config, "project_order": []}, temp_dir).stdout)

            standalone_config = {**legacy_config, "project_order": []}
            standalone_output = render_resume_html(root, standalone_config, temp_dir).stdout
            self.assertEqual(standalone_output.count('<div class="proj">'), 1)
            self.assertEqual(standalone_output.count("FNV4 Extended Platform |"), 1)
            self.assertNotIn("duplicate standalone identity", standalone_output)
            self.assertNotIn("duplicate extended standalone", standalone_output)

    def test_multi_employer_explicit_selection_builds_real_pdf_and_verifier_accepts(self):
        experience = [
            {
                "title": "Role One", "employer": "Employer One",
                "dates": "2020 - Present", "details": ["Role one responsibility"],
                "projects": [
                    {"name": "Alpha Project", "dates": "2021",
                     "details": ["Alpha detail"]},
                    {"name": "Beta Project", "dates": "2022",
                     "details": ["Beta detail"]},
                ],
            },
            {
                "title": "Role Two", "employer": "Employer Two",
                "dates": "2019 - 2020", "details": ["Role two responsibility"],
                "projects": [
                    {"name": "Gamma Project", "dates": "2019",
                     "details": ["Gamma detail"]},
                    {"name": "Delta Project", "dates": "2020",
                     "details": ["Delta detail"]},
                ],
            },
            {
                "title": "Role Three", "employer": "Employer Three",
                "dates": "2018 - 2019", "details": ["Role three flat responsibility"],
            },
        ]
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "profile"
            profile_service.initialize_profile(root)
            save_synthetic_profile(root, experience)
            install_tailoring_base(root, {
                "PROJECTS": {},
                "EXPERIENCE": "<p>Legacy marker</p>",
                "EDUCATION": "<p>Education</p>",
            })
            job = profile_paths.current_dir(root) / "Fixture_Multi_Employer_2026"
            job.mkdir(parents=True, exist_ok=True)
            (job / "job-description.md").write_text(
                "ADAS Validation Engineer with Python and CANoe experience.", encoding="utf-8")
            config = {
                "key": "multi_employer", "folder": job.name,
                "summary": "ADAS validation engineer with Python and CANoe experience.",
                "skills": [["Tools", "Python, CANoe"]],
                "project_order": [],
                "experience_project_order": ["Gamma Project", "Beta Project"],
                "cover_paras": ["Fixture cover paragraph."],
                "cover_company": "Fixture Motors",
                "cover_addr": "Detroit, MI",
            }
            (job / "tailoring.json").write_text(json.dumps(config), encoding="utf-8")
            env = {**os.environ, profile_paths.ENV_VAR: str(root),
                   "PYTHONDONTWRITEBYTECODE": "1"}
            result = subprocess.run(
                [sys.executable, "-B", str(ROOT / "scripts" / "tailoring" / "build_all.py"),
                 "multi_employer"],
                cwd=ROOT, env=env, capture_output=True, text=True, check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
            text = pdf_text(job / "Fixture_User_Resume.pdf")
            for expected in ("Role One", "Employer One", "Role one responsibility",
                             "Role Two", "Employer Two", "Role two responsibility",
                             "Role Three", "Employer Three",
                             "Role three flat responsibility",
                             "Beta Project", "Gamma Project", "Beta detail", "Gamma detail"):
                self.assertIn(expected, text)
            self.assertNotIn("Alpha Project", text)
            self.assertNotIn("Delta Project", text)
            self.assertNotIn("Legacy marker", text)


class ExperienceVerificationRemediationTests(unittest.TestCase):
    ROLES = [
        {
            "title": "Lead Software Validation Engineer",
            "employer": "Ford Motor Company (Contractor)",
            "dates": "February 2021 - Present",
            "details": ["Verified role-level responsibility"],
            "projects": [{
                "name": "FNV4",
                "dates": "July 2024 - August 2025",
                "details": ["Camera validation and vehicle integration"],
            }],
        },
        {
            "title": "ADAS Validation Engineer",
            "employer": "Fixture Motors",
            "dates": "January 2020 - December 2022",
            "details": ["Flat role detail"],
        },
        {
            "title": "Legacy Flat String Role",
            "employer": "",
            "dates": "",
            "details": [],
            "projects": [],
        },
    ]

    @classmethod
    def good_text(cls):
        return (
            "Fixture User Lead Software Validation Engineer February 2021 - Present "
            "Ford Motor Company (Contractor) Verified role-level responsibility "
            "FNV4 July 2024 - August 2025 Camera validation and vehicle integration "
            "ADAS Validation Engineer January 2020 - December 2022 Fixture Motors "
            "Flat role detail Legacy Flat String Role " + "A" * 150
        )

    @staticmethod
    def make_html(roles, key_project_names=()):
        blocks = []
        for role in roles:
            lines = ['<div class="job">', '<div class="job-head">']
            if role.get("title"):
                lines.append(f'<div class="job-title">{escape(role["title"])}</div>')
            if role.get("dates"):
                lines.append(f'<div class="job-meta">{escape(role["dates"])}</div>')
            lines.append("</div>")
            if role.get("employer"):
                lines.append(f'<div class="job-company">{escape(role["employer"])}</div>')
            if role.get("details"):
                lines.append('<ul class="bullets">')
                lines.extend(f"<li>{escape(detail)}</li>" for detail in role["details"])
                lines.append("</ul>")
            for project in role.get("projects", []):
                lines.append('<div class="sub"><div class="sub-head">')
                lines.append(f'<div class="sub-name">{escape(project.get("name", ""))}</div>')
                if project.get("dates"):
                    lines.append(f'<div class="sub-meta">{escape(project["dates"])}</div>')
                lines.append("</div>")
                if project.get("details"):
                    lines.append('<ul class="bullets">')
                    lines.extend(f"<li>{escape(detail)}</li>"
                                 for detail in project["details"])
                    lines.append("</ul>")
                lines.append("</div>")
            lines.append("</div>")
            blocks.append("\n".join(lines))
        key_projects = "".join(
            f'<div class="proj"><div class="proj-name">{escape(name)}</div></div>'
            for name in key_project_names
        )
        return (
            "<!doctype html><html><body>"
            "<h2>Key Projects &amp; Programs</h2>" + key_projects
            + "<h2>Professional Experience</h2>" + "".join(blocks)
            + "<h2>Education</h2><p>Education</p></body></html>"
        )

    def test_pdf_text_verifier_covers_flat_roles_no_project_roles_and_negative_cases(self):
        import verify_pdf

        good = self.good_text()
        valid, errors = verify_pdf.verify_text(
            good, "Fixture User", 1, structured_experience=self.ROLES)
        self.assertTrue(valid, errors)

        missing_flat = good.replace(
            "ADAS Validation Engineer January 2020 - December 2022 Fixture Motors "
            "Flat role detail", "")
        valid, errors = verify_pdf.verify_text(
            missing_flat, "Fixture User", 1, structured_experience=self.ROLES)
        self.assertFalse(valid)
        self.assertTrue(any("missing employment title" in error for error in errors))

        wrong_flat_dates = good.replace(
            "January 2020 - December 2022", "January 2019 - December 2022")
        valid, errors = verify_pdf.verify_text(
            wrong_flat_dates, "Fixture User", 1, structured_experience=self.ROLES)
        self.assertFalse(valid)
        self.assertTrue(any("employment dates" in error for error in errors))

        missing_flat_detail = good.replace("Flat role detail", "")
        valid, errors = verify_pdf.verify_text(
            missing_flat_detail, "Fixture User", 1, structured_experience=self.ROLES)
        self.assertFalse(valid)
        self.assertTrue(any("role detail" in error for error in errors))

        duplicate_different_date = good + (
            " ADAS Validation Engineer March 2020 - Present Fixture Motors Flat role detail"
        )
        valid, errors = verify_pdf.verify_text(
            duplicate_different_date, "Fixture User", 1, structured_experience=self.ROLES)
        self.assertFalse(valid)
        self.assertTrue(any("duplicate" in error and "employment" in error
                            for error in errors))

        project_date_as_employment = good.replace(
            "February 2021 - Present", "July 2024 - August 2025")
        valid, errors = verify_pdf.verify_text(
            project_date_as_employment, "Fixture User", 1,
            structured_experience=self.ROLES)
        self.assertFalse(valid)
        self.assertTrue(any("employment dates" in error for error in errors))

        wrong_employer_association = good.replace(
            "February 2021 - Present Ford Motor Company (Contractor)",
            "February 2021 - Present Fixture Motors",
        ).replace(
            "January 2020 - December 2022 Fixture Motors",
            "January 2020 - December 2022 Ford Motor Company (Contractor)",
        )
        valid, errors = verify_pdf.verify_text(
            wrong_employer_association, "Fixture User", 1,
            structured_experience=self.ROLES)
        self.assertFalse(valid)
        self.assertTrue(any("does not associate" in error for error in errors),
                        errors)

        expected_date_near_title = good.replace(
            "Lead Software Validation Engineer February 2021 - Present",
            "Lead Software Validation Engineer March 2021 - Present "
            "February 2021 - Present",
        )
        valid, errors = verify_pdf.verify_text(
            expected_date_near_title, "Fixture User", 1,
            structured_experience=self.ROLES)
        self.assertFalse(valid)

        wrong_project_role = good.replace(
            "FNV4 July 2024 - August 2025 Camera validation and vehicle integration ",
            "",
        ).replace(
            "Legacy Flat String Role",
            "Legacy Flat String Role FNV4 July 2024 - August 2025 "
            "Camera validation and vehicle integration",
        )
        valid, errors = verify_pdf.verify_text(
            wrong_project_role, "Fixture User", 1, structured_experience=self.ROLES)
        self.assertFalse(valid)
        self.assertTrue(any("not associated" in error or "wrong" in error
                            for error in errors), errors)

        duplicate_project = good + " FNV4 July 2024 - August 2025"
        valid, errors = verify_pdf.verify_text(
            duplicate_project, "Fixture User", 1, structured_experience=self.ROLES)
        self.assertFalse(valid)
        self.assertTrue(any("duplicate project" in error for error in errors))

        selected_without_projects = copy.deepcopy(self.ROLES)
        selected_without_projects[0]["projects"] = []
        no_project_text = good.replace(
            "FNV4 July 2024 - August 2025 Camera validation and vehicle integration ", "")
        valid, errors = verify_pdf.verify_text(
            no_project_text, "Fixture User", 1,
            structured_experience=selected_without_projects)
        self.assertTrue(valid, errors)

    def test_html_dom_verifier_checks_flat_nested_roles_and_key_project_duplicates(self):
        import verify_pdf

        valid_html = self.make_html(self.ROLES)
        self.assertEqual(
            verify_pdf.verify_structured_html(valid_html, self.ROLES), [])
        valid, errors = verify_pdf.verify_text(
            self.good_text(), "Fixture User", 1,
            structured_experience=self.ROLES, structured_html=valid_html)
        self.assertTrue(valid, errors)

        wrong_dates_html = valid_html.replace(
            "February 2021 - Present", "July 2024 - August 2025", 1)
        errors = verify_pdf.verify_structured_html(wrong_dates_html, self.ROLES)
        self.assertTrue(errors)
        self.assertTrue(any("employment dates" in error for error in errors))

        duplicate_html = valid_html.replace(
            "<h2>Education</h2>",
            '<div class="job"><div class="job-head">'
            '<div class="job-title">ADAS Validation Engineer</div>'
            '<div class="job-meta">March 2020 - Present</div></div>'
            '<div class="job-company">Fixture Motors</div>'
            '<ul class="bullets"><li>Flat role detail</li></ul></div>'
            "<h2>Education</h2>",
        )
        errors = verify_pdf.verify_structured_html(duplicate_html, self.ROLES)
        self.assertTrue(any("duplicate employment" in error for error in errors), errors)

        missing_flat_html = valid_html.replace(
            '<div class="job">\n<div class="job-head">\n'
            '<div class="job-title">ADAS Validation Engineer</div>\n'
            '<div class="job-meta">January 2020 - December 2022</div>\n</div>\n'
            '<div class="job-company">Fixture Motors</div>\n'
            '<ul class="bullets">\n<li>Flat role detail</li>\n</ul>\n</div>',
            "",
        )
        self.assertNotEqual(missing_flat_html, valid_html)
        errors = verify_pdf.verify_structured_html(missing_flat_html, self.ROLES)
        self.assertTrue(any("missing employment entry" in error for error in errors), errors)

        # Move the nested project from role one underneath role two (wrong association).
        project_fragment = (
            '<div class="sub"><div class="sub-head">\n'
            '<div class="sub-name">FNV4</div>\n'
            '<div class="sub-meta">July 2024 - August 2025</div>\n</div>\n'
            '<ul class="bullets">\n<li>Camera validation and vehicle integration</li>\n'
            '</ul>\n</div>\n'
        )
        role_two_start = (
            '<div class="job">\n<div class="job-head">\n'
            '<div class="job-title">ADAS Validation Engineer</div>'
        )
        self.assertIn(project_fragment, valid_html)
        duplicate_sub_html = valid_html.replace(
            project_fragment, project_fragment + project_fragment, 1)
        errors = verify_pdf.verify_structured_html(duplicate_sub_html, self.ROLES)
        self.assertTrue(any("duplicate or unexpected project" in error
                            for error in errors), errors)

        self.assertIn(role_two_start, valid_html)
        wrong_association_html = valid_html.replace(project_fragment, "", 1).replace(
            role_two_start, project_fragment + role_two_start, 1)
        errors = verify_pdf.verify_structured_html(wrong_association_html, self.ROLES)
        self.assertTrue(errors)
        self.assertTrue(any("project" in error for error in errors), errors)

        duplicate_key_html = self.make_html(self.ROLES, key_project_names=("FNV4",))
        errors = verify_pdf.verify_structured_html(duplicate_key_html, self.ROLES)
        self.assertTrue(any("duplicate project" in error and "Key Projects" in error
                            for error in errors), errors)

        duplicate_key_twice_html = self.make_html(
            self.ROLES, key_project_names=("Distinct Key Project", "distinct key project"))
        errors = verify_pdf.verify_structured_html(duplicate_key_twice_html, self.ROLES)
        self.assertTrue(any("multiple times in Key Projects" in error
                            for error in errors), errors)

        # DOM failures are enforced through verify_text when HTML is supplied.
        valid, errors = verify_pdf.verify_text(
            self.good_text(), "Fixture User", 1,
            structured_experience=self.ROLES, structured_html=wrong_dates_html)
        self.assertFalse(valid)
        self.assertTrue(any("employment dates" in error for error in errors))

    def test_selection_aware_verifier_keeps_roles_and_ignores_legacy_project_order(self):
        import verify_pdf

        experience = [
            {
                "title": "Role One", "employer": "Employer One",
                "dates": "2020 - Present", "details": ["Role one detail"],
                "projects": [
                    {"name": "Alpha Project", "dates": "2021", "details": ["Alpha"]},
                    {"name": "Beta Project", "dates": "2022", "details": ["Beta"]},
                ],
            },
            {
                "title": "Role Two", "employer": "Employer Two",
                "dates": "2019 - 2020", "details": ["Role two detail"],
                "projects": [],
            },
        ]
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir) / "job"
            folder.mkdir()
            (folder / "tailoring.json").write_text(json.dumps({
                "experience_project_order": ["alpha project"],
                "project_order": ["beta_legacy_key"],
            }), encoding="utf-8")
            selected = verify_pdf._selected_structured_experience(experience, folder)
            self.assertEqual(len(selected), 2)
            self.assertEqual([p["name"] for p in selected[0]["projects"]],
                             ["Alpha Project"])
            self.assertEqual(selected[0]["details"], ["Role one detail"])
            self.assertEqual(selected[1]["title"], "Role Two")
            self.assertEqual(selected[1]["projects"], [])
            self.assertEqual(selected[1]["details"], ["Role two detail"])

            (folder / "tailoring.json").write_text(json.dumps({
                "experience_project_order": [],
                "project_order": ["Alpha Project"],
            }), encoding="utf-8")
            unfiltered = verify_pdf._selected_structured_experience(experience, folder)
            self.assertEqual([p["name"] for p in unfiltered[0]["projects"]],
                             ["Alpha Project", "Beta Project"])

            (folder / "tailoring.json").write_text(json.dumps({
                "experience_project_order": ["Typo Project"],
            }), encoding="utf-8")
            with self.assertRaises(ValueError):
                verify_pdf._selected_structured_experience(experience, folder)


class ExperienceBrowserUiTests(unittest.TestCase):
    def test_browser_review_and_profile_edit_nested_projects_and_clear_stats_ui_regression(self):
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            self.skipTest("playwright is not installed")
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "profile"
            source = Path(temp_dir) / "ford_resume.txt"
            source.write_text(FORD_RESUME, encoding="utf-8")
            server = ui_server.create_server(root=root, port=0)
            port = server.server_address[1]
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with sync_playwright() as playwright:
                    try:
                        browser = playwright.chromium.launch(headless=True)
                    except Exception:
                        self.skipTest("Chromium is not available")
                    page = browser.new_page()
                    errors = []
                    page.on("pageerror", lambda error: errors.append(str(error)))
                    page.set_default_timeout(15000)
                    page.goto(f"http://127.0.0.1:{port}/", wait_until="networkidle")
                    page.wait_for_selector("text=Welcome to Job Agent")
                    page.get_by_role("button", name="Create local profile & continue").click()
                    page.wait_for_selector("text=Add your master resume")
                    page.set_input_files("input[type=file]", str(source))
                    page.get_by_role("button", name="Upload resume").click()
                    page.wait_for_selector("text=Review extracted information", timeout=15000)
                    self.assertEqual(page.locator(".role-card").count(), 1)
                    self.assertEqual(page.locator(".nested-project-card").count(), 3)
                    role_card = page.locator(".role-card").first
                    self.assertEqual(
                        role_card.locator("input[aria-label='Role 1 job title']").input_value(),
                        "Lead Software Validation Engineer",
                    )
                    self.assertEqual(
                        role_card.locator("input[aria-label='Role 1 employer']").input_value(),
                        "Ford Motor Company (Contractor)",
                    )
                    self.assertEqual(
                        role_card.locator("input[aria-label='Role 1 employment dates']")
                        .input_value(),
                        "February 2021 - Present",
                    )
                    # Edit project 2 (FNV4) dates/details.
                    project2 = page.locator(
                        ".nested-project-card[data-project-index='2']").first
                    self.assertEqual(project2.locator("input").nth(0).input_value(), "FNV4")
                    project2.locator("input[aria-label='Role 1 project 2 dates']").fill(
                        "August 2024 - September 2025")
                    project2.locator("textarea").fill("Updated camera validation detail")
                    # Add then remove an extra project.
                    role_card.get_by_role("button", name="Add project").click()
                    self.assertEqual(page.locator(".nested-project-card").count(), 4)
                    new_project = page.locator(
                        ".nested-project-card[data-project-index='4']").first
                    new_project.locator("input[aria-label='Role 1 project 4 name']").fill(
                        "Temporary Project")
                    page.locator(
                        ".nested-project-card[data-project-index='4']"
                    ).get_by_role("button", name="Remove project").click()
                    self.assertEqual(page.locator(".nested-project-card").count(), 3)
                    page.get_by_role("button", name="Save draft").click()
                    page.wait_for_selector("text=Review draft saved", timeout=10000)
                    self.assertEqual(page.locator(".role-card").count(), 1)
                    self.assertEqual(page.locator(".nested-project-card").count(), 3)
                    # Navigate away and back; structured review persists after reload.
                    page.locator("a[data-onboarding-step='preferences']").click()
                    page.wait_for_selector("text=Target job titles")
                    page.locator("a[data-onboarding-step='review']").click()
                    page.wait_for_selector("text=Review extracted information")
                    self.assertEqual(
                        page.locator("input[aria-label='Role 1 project 2 dates']")
                        .input_value(),
                        "August 2024 - September 2025",
                    )
                    self.assertEqual(
                        page.locator("textarea[aria-label='Role 1 project 2 details']")
                        .input_value(),
                        "Updated camera validation detail",
                    )
                    page.get_by_role("button", name="Confirm profile details").click()
                    page.wait_for_selector("text=Questionnaire progress", timeout=15000)
                    # Confirmed profile editor shows nested projects and keeps them editable.
                    page.locator("a[data-onboarding-step='profile']").click()
                    page.wait_for_selector("text=Complete your profile")
                    self.assertEqual(page.locator(".role-card").count(), 1)
                    self.assertEqual(page.locator(".nested-project-card").count(), 3)
                    self.assertEqual(
                        page.locator("input[aria-label='Role 1 project 2 dates']")
                        .input_value(),
                        "August 2024 - September 2025",
                    )
                    self.assertEqual(
                        page.locator("textarea[aria-label='Role 1 project 2 details']")
                        .input_value(),
                        "Updated camera validation detail",
                    )
                    self.assertEqual(errors, [])
                    browser.close()
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)


if __name__ == "__main__":
    unittest.main()
