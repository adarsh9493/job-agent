"""Phase 10 practical end-to-end acceptance tests using isolated synthetic profiles.

Covers fresh onboarding, offline adapter/discovery outcomes, matching tiers and legal constraints,
real tailored PDF generation and preservation/recovery, Answer Bank/question confirmation,
simulated user-approved submission with the fixed 12-column tracker, representative recovery paths,
and a full Chromium UI acceptance pass across every page including refresh persistence and API
failure recovery. No real profile, legacy data, network source, or application submission is used
by the automated suite; live read-only source probes are run separately and reported.
"""
from __future__ import annotations

import base64
import copy
import hashlib
import json
import sys
import tempfile
import threading
import unittest
import zipfile
from datetime import date, timedelta
from pathlib import Path
from unittest import mock
from xml.sax.saxutils import escape as xml_escape

ROOT = Path(__file__).resolve().parents[1]
for sub in ("scripts", "scripts/runtime", "scripts/scan", "scripts/tailoring"):
    path = str(ROOT / sub)
    if path not in sys.path:
        sys.path.insert(0, path)

import fresh_scan  # noqa: E402
import profile_paths  # noqa: E402
import ui_server  # noqa: E402
from services import (  # noqa: E402
    answer_bank_service as banks,
    matching_service as matching,
    profile_service,
    resume_service,
    tracker_service,
    ui_api_service as ui,
    workflow_service as wf,
)

TODAY = date.today()

STRONG_PROFILE = {
    "schema_version": 1,
    "identity": {
        "legal_name": "Fixture User",
        "email": "fixture@example.com",
        "phone": "555-010-0100",
        "location": "Detroit, MI",
    },
    "work_authorization": {"status": "authorized to work in the US"},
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
    "preferences": {
        "target_titles": ["ADAS Validation Engineer"],
        "locations": ["Detroit, MI"],
        "work_modes": ["hybrid"],
    },
}

STRONG_JD = """ADAS Validation Engineer
Fixture Motors - Detroit, MI (Hybrid)
Required Qualifications:
- 3+ years of experience in ADAS validation
- Python and CANoe required
- HIL testing and test automation required
- Analyze requirements and log defects
- Bachelor's degree in engineering
Preferred Qualifications:
- CANape preferred
Responsibilities:
- Develop and execute HIL test plans for ADAS features
- Analyze requirements and log defects
"""

POTENTIAL_JD = """ADAS Validation Engineer
Fixture Motors - Detroit, MI (Hybrid)
Required Qualifications:
- Python and CANoe required
- MATLAB and Simulink required
- Bachelor's degree in engineering
Responsibilities:
- Analyze requirements and log defects
"""

WEAK_JD = """Commercial Driver
Fixture Motors - Detroit, MI (Onsite)
Required Qualifications:
- 10+ years of welding and fabrication
- Commercial driver license required
- Extensive HVAC repair and plumbing maintenance
- Experience with SAP payroll administration
Responsibilities:
- Operate delivery vehicles and manage warehouse inventory
"""

COMPANIES_MD = (
    "# Target Companies\n\n"
    "| # | Company | Sector | Careers URL | ATS |\n"
    "|---|---|---|---|---|\n"
    "| 1 | Fixture Motors | Automotive | https://example.com/jobs | Workday |\n"
)

TAILORING_BASE = {
    "PROJECTS": {},
    "EXPERIENCE": (
        "<p><strong>ADAS Validation Engineer</strong>, Fixture Motors (2020 - Present)</p>"
        "<ul><li>Developed HIL test plans and test automation for ADAS features.</li>"
        "<li>Analyzed requirements and logged defects.</li></ul>"
    ),
    "EDUCATION": "<p>B.S. Mechanical Engineering</p>",
}

TAILORING_CONFIG = {
    "summary": "ADAS validation engineer with Python, CANoe, HIL test and test automation.",
    "skills": [["Tools", "Python, CANoe"], ["Validation", "HIL, ADAS validation"]],
    "project_order": [],
    "cover_paras": ["Fixture cover letter based on verified ADAS validation experience."],
    "cover_company": "Fixture Motors",
    "cover_addr": "Detroit, MI",
}

RESUME_TEXT = """Fixture User
fixture@example.com | 555-010-0100 | Detroit, MI
SKILLS
Python, CANoe, HIL, ADAS validation, test automation, requirements analysis
EXPERIENCE
ADAS Validation Engineer
Fixture Motors | 2020 - Present
Developed HIL test plans and test automation for ADAS features
Analyzed requirements and logged defects
EDUCATION
B.S. Mechanical Engineering
"""

RESUME_LINES = [
    "FIXTURE USER",
    "fixture@example.com | 555-010-0100 | Detroit, MI",
    "SKILLS",
    "Python, CANoe",
    "EXPERIENCE",
    "ADAS Validation Engineer",
    "Fixture Motors | Jan 2022 - Present",
    "Ran HIL tests",
    "EDUCATION",
    "B.S. Mechanical Engineering, Example University, 2021",
]


def docx_bytes(lines):
    paragraphs = "".join(
        f"<w:p><w:r><w:t>{xml_escape(line)}</w:t></w:r></w:p>" for line in lines
    )
    document = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        f"<w:body>{paragraphs}</w:body></w:document>"
    )
    path = Path(tempfile.mkdtemp()) / "fixture.docx"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("word/document.xml", document)
    data = path.read_bytes()
    path.unlink()
    try:
        path.parent.rmdir()
    except OSError:
        pass
    return data


def companies_md(*rows):
    lines = [
        "# Target Companies", "",
        "| # | Company | Sector | Careers URL | ATS |",
        "|---|---|---|---|---|",
    ]
    for index, (company, ats) in enumerate(rows, start=1):
        lines.append(
            f"| {index} | {company} | Automotive | https://example.com/jobs | {ats} |"
        )
    return "\n".join(lines) + "\n"


def make_root(temp_dir, *, profile=None, tracker=True, companies=COMPANIES_MD,
              master_resume=True, tailoring_base=True, bank=True):
    root = Path(temp_dir) / "profile"
    profile_service.initialize_profile(root)
    saved = profile_service.save_profile(copy.deepcopy(profile or STRONG_PROFILE), root)
    assert saved["ok"], saved
    if companies is not None:
        (root / "career" / "preferences").mkdir(parents=True, exist_ok=True)
        (root / "career" / "preferences" / "companies.md").write_text(
            companies, encoding="utf-8"
        )
    if bank:
        banks.initialize(root=root)
    if tracker:
        assert tracker_service.initialize_tracker(root)["ok"]
    if tailoring_base:
        (profile_paths.resume_dir(root) / "tailoring-base.json").write_text(
            json.dumps(TAILORING_BASE), encoding="utf-8"
        )
    if master_resume:
        source = Path(temp_dir) / "fixture_resume.md"
        source.write_text(RESUME_TEXT, encoding="utf-8")
        assert resume_service.create_review_artifact(source, root=root)["ok"]
        assert resume_service.confirm_review(root=root, approve=True)["ok"]
        saved = profile_service.save_profile(copy.deepcopy(profile or STRONG_PROFILE), root)
        assert saved["ok"], saved
    return root


def posting(title="ADAS Validation Engineer", company="Fixture Motors",
            posted=None, url="https://example.com/job/1", job_id="J1",
            jd_text=STRONG_JD, location="Detroit, MI", **extra):
    item = {
        "title": title,
        "company": company,
        "location": location,
        "posted": posted or TODAY.isoformat(),
        "url": url,
        "job_id": job_id,
        "source": "fixture-scanner",
        "jd_text": jd_text,
    }
    item.update(extra)
    return item


def call(root, method, path, payload=None, **kwargs):
    return ui.dispatch(method, path, payload, root=root, **kwargs)


def assert_ok(response):
    status, payload = response
    if status != 200 or not payload.get("ok"):
        raise AssertionError(f"expected ok response, got status={status} payload={payload}")
    return payload


def seed_opportunity(root, **posting_kwargs):
    discovered = wf.discover_jobs(root, [posting(**posting_kwargs)], today=TODAY)
    assert discovered["ok"], discovered
    return discovered["opportunities"][0]["workflow_key"]


def fake_builder(folder, root, *, fail=False, no_files=False, payload=b"%PDF-fixture-resume"):
    if fail:
        return {"ok": False, "error": "fixture renderer unavailable: invalid generated resume",
                "generated_files": []}
    folder = Path(folder)
    if no_files:
        return {"ok": True, "generated_files": []}
    resume = folder / "Fixture_User_Resume.pdf"
    cover = folder / "Fixture_User_CoverLetter.pdf"
    resume.write_bytes(payload)
    cover.write_bytes(b"%PDF-fixture-cover")
    generated_resume = profile_paths.generated_resumes(root) / folder.name / resume.name
    generated_cover = profile_paths.generated_cover_letters(root) / folder.name / cover.name
    generated_resume.parent.mkdir(parents=True, exist_ok=True)
    generated_cover.parent.mkdir(parents=True, exist_ok=True)
    generated_resume.write_bytes(resume.read_bytes())
    generated_cover.write_bytes(cover.read_bytes())
    return {"ok": True, "generated_files": [
        str(resume), str(cover), str(generated_resume), str(generated_cover),
    ]}


def prepare_ready(root, key, *, builder=fake_builder, approve=True):
    base = f"/api/opportunities/{key}"
    assert_ok(call(root, "POST", f"{base}/tailoring/brief", {}))
    assert_ok(call(root, "POST", f"{base}/tailoring/config", copy.deepcopy(TAILORING_CONFIG)))
    assert_ok(call(root, "POST", f"{base}/tailoring/generate", {},
                   resume_builder=builder))
    if approve:
        assert_ok(call(root, "POST", f"{base}/tailoring/approve", {"approve": True}))
        assert_ok(call(root, "POST", f"{base}/questions/reviewed", {"confirm": True}))


class OnboardingAcceptanceTests(unittest.TestCase):
    def test_fresh_profile_onboarding_resume_answer_bank_preferences_readiness(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "profile"
            startup_status, startup = call(root, "GET", "/api/startup")
            self.assertEqual(startup_status, 200)
            self.assertFalse(root.exists())
            self.assertEqual(startup["screen"], "onboarding")
            self.assertEqual(startup["step"], "welcome")
            self.assertFalse(startup["profile_exists"])
            self.assertNotIn(str(root), json.dumps(startup))

            initialized = assert_ok(call(root, "POST", "/api/onboarding/init", {}))
            self.assertTrue(profile_paths.profile_json(root).is_file())
            self.assertEqual(initialized["startup"]["step"], "resume")
            self.assertNotIn(str(root), json.dumps(initialized))

            raw = docx_bytes(RESUME_LINES)
            upload = assert_ok(call(root, "POST", "/api/resume/upload", {
                "filename": "fixture_resume.docx",
                "content": base64.b64encode(raw).decode("ascii"),
            }))
            self.assertTrue(upload["requires_review"])
            self.assertEqual(upload["extracted"]["identity"]["legal_name"], "FIXTURE USER")
            master = profile_paths.resume_dir(root) / "fixture_resume.docx"
            self.assertEqual(master.read_bytes(), raw)

            review = assert_ok(call(root, "GET", "/api/resume/review"))
            self.assertTrue(review["present"])
            self.assertFalse(review["artifact"]["confirmed"])
            draft = copy.deepcopy(review["extracted"])
            draft["identity"]["legal_name"] = "Fixture User"
            draft["identity"]["email"] = "fixture@example.com"
            draft["identity"]["phone"] = "555-010-0100"
            draft["skills"] = ["Python", "CANoe", "HIL", "ADAS validation", "test automation"]
            draft["education"] = ["B.S. Mechanical Engineering"]
            updated = assert_ok(call(root, "PUT", "/api/resume/review", {"extracted": draft}))
            self.assertFalse(updated["artifact"]["confirmed"])
            confirmed = assert_ok(call(root, "POST", "/api/resume/confirm", {"approve": True}))
            self.assertTrue(confirmed["confirmed"])
            # Work authorization is never inferred from resume extraction.
            stored = json.loads(profile_paths.profile_json(root).read_text(encoding="utf-8"))
            self.assertEqual(stored["identity"]["legal_name"], "Fixture User")
            self.assertEqual(stored.get("work_authorization") or {}, {})
            self.assertEqual(master.read_bytes(), raw)

            added = assert_ok(call(root, "POST", "/api/answers", {
                "question": "Willing to relocate?", "answer": "Yes",
            }))
            self.assertEqual(added["answer"]["status"], "needs_review")
            approved = assert_ok(call(root, "POST", "/api/answers/approve", {
                "question": "Willing to relocate?",
            }))
            self.assertEqual(approved["answer"]["status"], "approved")
            ready_ops = assert_ok(call(root, "GET", "/api/readiness"))["readiness"]["operations"]
            self.assertEqual(ready_ops["profile"]["status"], "Ready")
            self.assertEqual(ready_ops["resume_tailoring"]["status"], "Ready")
            self.assertEqual(ready_ops["answer_bank_reuse"]["status"], "Ready")
            stored_restricted = assert_ok(call(root, "POST", "/api/answers", {
                "question": "Do you require visa sponsorship?", "answer": "No",
            }))
            self.assertEqual(stored_restricted["answer"]["status"], "restricted")
            approved_restricted = assert_ok(call(root, "POST", "/api/answers/approve", {
                "question": "Do you require visa sponsorship?",
            }))
            self.assertEqual(approved_restricted["answer"]["status"], "approved")
            self.assertTrue(approved_restricted["answer"]["approval_fingerprint"])

            saved_prefs = assert_ok(call(root, "PUT", "/api/preferences", {
                "target_titles": ["ADAS Validation Engineer"],
                "locations": ["Detroit, MI"],
                "work_modes": ["hybrid"],
                "employment_types": ["full-time"],
                "relocation": True,
                "notice_period": "2 weeks",
            }))
            self.assertEqual(saved_prefs["validation"]["status"], "Ready")
            self.assertEqual(
                assert_ok(call(root, "GET", "/api/preferences"))["preferences"]["target_titles"],
                ["ADAS Validation Engineer"],
            )

            report = assert_ok(call(root, "GET", "/api/readiness"))["readiness"]
            ops = report["operations"]
            self.assertEqual(ops["profile"]["status"], "Ready")
            self.assertEqual(ops["resume_tailoring"]["status"], "Ready")
            # A sensitive legal answer can be explicitly approved and is then reusable.
            self.assertEqual(ops["answer_bank_reuse"]["status"], "Ready")
            self.assertEqual(ops["preferences"]["status"], "Ready")
            combined = json.dumps(report)
            self.assertNotIn(str(root), combined)
            self.assertNotIn("fixture@example.com", combined)


class DiscoveryAcceptanceTests(unittest.TestCase):
    def test_supported_adapter_parsers_offline_for_representative_sources(self):
        def fake_json(url, payload=None, **kwargs):
            if "boards-api.greenhouse.io" in url:
                return {"jobs": [{
                    "title": "ADAS Validation Engineer",
                    "location": {"name": "Detroit, MI"},
                    "updated_at": "2026-12-15T10:00:00-05:00",
                    "absolute_url": "https://example.com/greenhouse/1",
                    "id": 101,
                }]}
            if "api.lever.co" in url:
                return [{
                    "text": "ADAS Validation Engineer",
                    "categories": {"location": "Detroit, MI"},
                    "createdAt": 1765778400000,
                    "hostedUrl": "https://example.com/lever/1",
                    "id": "lev-1",
                }]
            if "api.ashbyhq.com" in url:
                return {"jobs": [{
                    "title": "ADAS Validation Engineer",
                    "location": "Detroit, MI",
                    "publishedAt": "2026-12-15T12:00:00Z",
                    "jobUrl": "https://example.com/ashby/1",
                    "id": "ash-1",
                }]}
            if "api.smartrecruiters.com" in url:
                return {"content": [{
                    "name": "ADAS Validation Engineer",
                    "location": {"city": "Detroit", "country": "us"},
                    "releasedDate": "2026-12-15T09:00:00Z",
                    "jobUrl": "https://example.com/sr/1",
                    "id": "sr-1",
                }]}
            if "myworkdayjobs.com" in url:
                return {"jobPostings": [{
                    "title": "ADAS Validation Engineer",
                    "locationsText": "5 Locations",
                    "postedOn": "Posted Today",
                    "externalPath": "/job/US-MI-Detroit/ADAS_REQ-9",
                    "id": "REQ-9",
                }]}
            raise AssertionError(f"unexpected URL: {url}")

        rss = (
            '<?xml version="1.0" encoding="UTF-8"?><rss><channel><item>'
            "<title>ADAS Validation Engineer (Detroit, MI)</title>"
            "<link>https://example.com/rss/1?source=rss</link>"
            "<pubDate>Mon, 15 Dec 2026 12:00:00 GMT</pubDate>"
            "</item></channel></rss>"
        )
        specs = [
            {"type": "greenhouse", "token": "fixture"},
            {"type": "lever", "token": "fixture"},
            {"type": "ashby", "token": "fixture"},
            {"type": "smartrecruiters", "token": "Fixture"},
            {"type": "workday", "host": "fixture.wd1.myworkdayjobs.com",
             "tenant": "fixture", "site": "External"},
            {"type": "successfactors_rss", "base": "https://jobs.example.com"},
        ]
        with mock.patch.object(fresh_scan, "http_json", side_effect=fake_json), \
                mock.patch.object(fresh_scan, "http_text", return_value=rss):
            for spec in specs:
                with self.subTest(adapter=spec["type"]):
                    jobs = fresh_scan.fetch_board(spec, diagnostics={})
                    self.assertIsInstance(jobs, list)
                    self.assertEqual(len(jobs), 1)
                    self.assertEqual(jobs[0]["title"], "ADAS Validation Engineer")
                    self.assertIn("Detroit", jobs[0]["location"])
                    self.assertTrue(jobs[0]["url"])
                    self.assertTrue(jobs[0]["posted"] or spec["type"] == "workday")
                    if spec["type"] != "successfactors_rss":
                        self.assertTrue(jobs[0]["job_id"])
                    else:
                        self.assertEqual(jobs[0]["url"], "https://example.com/rss/1")

    def test_discovery_outcomes_duplicates_freshness_and_unsupported(self):
        # Partial mixed run: success + freshness + duplicate tracker + unreachable + unsupported.
        with tempfile.TemporaryDirectory() as temp_dir:
            companies = companies_md(
                ("Lucid Motors", "Greenhouse"),
                ("Motional", "Greenhouse"),
                ("Honda", "Direct"),
            )
            root = make_root(temp_dir, companies=companies)
            tracker_service.add_application(
                "Lucid Motors", "ADAS Validation Engineer", root=root,
                job_id="DUP1", url="https://example.com/job/dup", status="Applied",
            )
            old = (TODAY - timedelta(days=30)).isoformat()

            def fetcher(spec):
                if spec.get("token") == "lucid":
                    return [
                        {"title": "ADAS Validation Engineer", "location": "Detroit, MI",
                         "posted": TODAY.isoformat(), "url": "https://example.com/job/fresh",
                         "job_id": "FRESH1"},
                        {"title": "ADAS Validation Engineer", "location": "Detroit, MI",
                         "posted": old, "url": "https://example.com/job/old",
                         "job_id": "OLD1"},
                        {"title": "ADAS Validation Engineer", "location": "Detroit, MI",
                         "posted": TODAY.isoformat(), "url": "https://example.com/job/dup",
                         "job_id": "DUP1"},
                    ]
                return None

            result = assert_ok(call(root, "POST", "/api/discovery/run",
                                     {"include_adjacent": False, "max_days": 7},
                                     scan_fetcher=fetcher))
            self.assertEqual(result["status"], "partial")
            self.assertEqual(result["scan"]["scanned_count"], 1)
            self.assertEqual(result["scan"]["failed_count"], 1)
            self.assertEqual(result["scan"]["unscanned_count"], 1)
            self.assertEqual(result["scan"]["outcomes"]["success"], 1)
            self.assertTrue(any("Motional" in warning for warning in result["warnings"]))
            self.assertTrue(any("Honda" in warning and "not searched" in warning
                                for warning in result["warnings"]))
            self.assertEqual(result["counts"]["reviewed"], 1)
            listing = assert_ok(call(root, "GET", "/api/opportunities"))
            self.assertEqual(len(listing["ranked"]), 1)
            self.assertEqual(listing["ranked"][0]["job"]["job_id"], "FRESH1")
            reasons = [item["reason"] for item in listing["filtered"]]
            self.assertTrue(any("older than 7 days" in reason for reason in reasons))
            self.assertTrue(any("duplicate" in reason for reason in reasons))
            self.assertEqual(listing["last_discovery"]["scan_report"]["status"], "partial")

        # Unsupported companies are reported clearly, never treated as silently searched.
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir, companies=companies_md(("Honda", "Direct")))
            result = assert_ok(call(root, "POST", "/api/discovery/run", {}))
            self.assertEqual(result["status"], "unsupported")
            self.assertTrue(result["scan"]["outcome"]["unsupported_only"])
            self.assertTrue(any("no automated scanner adapter" in warning
                                for warning in result["warnings"]))

        # Successful empty board response is distinct from no companies and from failure.
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir, companies=companies_md(("Lucid Motors", "Greenhouse")))
            result = assert_ok(call(root, "POST", "/api/discovery/run", {},
                                    scan_fetcher=lambda spec: []))
            self.assertEqual(result["status"], "empty")
            self.assertTrue(result["scan"]["outcome"]["empty_scan"])
            self.assertEqual(result["scan"]["posting_count"], 0)
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir, companies="# Target Companies\n")
            result = assert_ok(call(root, "POST", "/api/discovery/run", {}))
            self.assertEqual(result["status"], "empty")
            self.assertTrue(result["scan"]["outcome"]["no_companies"])

        # All supported companies failing gives error status with explicit warning.
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir, companies=companies_md(("Lucid Motors", "Greenhouse")))

            def failing_fetcher(spec):
                raise RuntimeError("fixture network failure")

            result = assert_ok(call(root, "POST", "/api/discovery/run", {},
                                    scan_fetcher=failing_fetcher))
            self.assertEqual(result["status"], "error")
            self.assertEqual(result["scan"]["failed_count"], 1)
            self.assertTrue(any("Lucid Motors" in warning for warning in result["warnings"]))

        # Successful supported board scan.
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir, companies=companies_md(("Lucid Motors", "Greenhouse")))

            def success_fetcher(spec):
                return [{"title": "ADAS Validation Engineer", "location": "Detroit, MI",
                         "posted": TODAY.isoformat(), "url": "https://example.com/job/ok",
                         "job_id": "OK1"}]

            result = assert_ok(call(root, "POST", "/api/discovery/run", {},
                                    scan_fetcher=success_fetcher))
            self.assertEqual(result["status"], "success")
            self.assertEqual(result["scan"]["scanned_count"], 1)
            self.assertEqual(result["scan"]["failed_count"], 0)
            self.assertEqual(result["counts"]["reviewed"], 1)


class MatchingAcceptanceTests(unittest.TestCase):
    def test_multiple_synthetic_jds_tiers_evidence_and_unknown_legal(self):
        base_job = {
            "title": "ADAS Validation Engineer", "company": "Fixture Motors",
            "location": "Detroit, MI", "url": "https://example.com/job/1", "job_id": "M1",
            "jd_text": STRONG_JD,
        }
        strong = matching.evaluate_job(base_job, profile=STRONG_PROFILE)
        self.assertEqual(strong["tier"], "A", strong["explanation"])
        self.assertTrue(strong["strong_matching_qualifications"])
        self.assertTrue(strong["preferred_qualification_gaps"])
        self.assertEqual(strong["status"], "Complete")

        reduced = copy.deepcopy(STRONG_PROFILE)
        reduced["skills"] = ["Python", "HIL", "ADAS validation"]
        reduced["experience"] = [{
            "title": "ADAS Validation Engineer", "employer": "Fixture Motors",
            "dates": "2020 - Present", "details": ["Ran HIL tests for ADAS validation"],
        }]
        potential = matching.evaluate_job(dict(base_job, jd_text=POTENTIAL_JD),
                                          profile=STRONG_PROFILE)
        self.assertEqual(potential["tier"], "B", potential["explanation"])
        self.assertTrue(potential["mandatory_requirement_gaps"])

        weak_profile = {
            "schema_version": 1,
            "skills": ["Marketing", "Copywriting"],
            "experience": [{"title": "Marketing Coordinator", "employer": "Fixture Co",
                            "details": ["Managed campaigns"]}],
            "education": ["B.A. History"], "projects": [], "certifications": [],
            "work_authorization": {"status": "US citizen"},
        }
        weak = matching.evaluate_job(dict(base_job, jd_text=WEAK_JD), profile=weak_profile)
        self.assertEqual(weak["tier"], "C", weak["explanation"])
        self.assertTrue(weak["mandatory_requirement_gaps"])

        incomplete = matching.evaluate_job(dict(base_job, jd_text=""), profile=STRONG_PROFILE)
        self.assertIsNone(incomplete["tier"])
        self.assertEqual(incomplete["analysis_completeness"], "missing")
        self.assertEqual(incomplete["status"], "Incomplete analysis")
        self.assertIsNone(incomplete["match_score"])

        transfer_jd = (
            "ADAS Validation Engineer\nRequirements:\n"
            "- Python required\n- CANoe required\n"
            "- Hardware validation required\n- Kubernetes required\n"
        )
        transfer_profile = {
            "skills": ["Python", "CANalyzer", "validation"],
            "experience": [], "education": [], "projects": [], "certifications": [],
            "work_authorization": {"status": "US citizen"},
        }
        transfer = matching.evaluate_job(dict(base_job, jd_text=transfer_jd),
                                         profile=transfer_profile)
        self.assertTrue(transfer["strong_matching_qualifications"])
        self.assertTrue(transfer["transferable_experience"])
        self.assertTrue(transfer["partially_matching_qualifications"])
        self.assertTrue(any("kubernetes" in item
                            for item in transfer["missing_qualifications"]))

        legal_jd = STRONG_JD + "\nAuthorized to work in the United States without sponsorship.\n"
        unknown_profile = copy.deepcopy(STRONG_PROFILE)
        unknown_profile.pop("work_authorization")
        unknown = matching.evaluate_job(dict(base_job, jd_text=legal_jd),
                                        profile=unknown_profile)
        self.assertEqual(unknown["status"], "Needs confirmation", unknown["explanation"])
        self.assertTrue(unknown["needs_confirmation"])
        self.assertFalse(unknown["hard_constraint"])
        self.assertTrue(any(item["status"] == "needs_confirmation"
                            for item in unknown["constraint_evaluations"]))
        self.assertNotEqual(unknown["tier"], "C")

        explicit_no_sponsor = copy.deepcopy(STRONG_PROFILE)
        explicit_no_sponsor["work_authorization"] = {"requires_sponsorship": True}
        blocked = matching.evaluate_job(
            dict(base_job, jd_text=STRONG_JD + "\nWe are unable to sponsor visas for this role.\n"),
            profile=explicit_no_sponsor,
        )
        self.assertTrue(blocked["hard_constraint"])
        self.assertEqual(blocked["tier"], "C")


class ResumeTailoringAcceptanceTests(unittest.TestCase):
    def test_real_generation_only_confirmed_evidence_preserves_master_and_recovers(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            key = seed_opportunity(root)
            masters = resume_service.list_master_resumes(root)
            self.assertEqual(len(masters), 1)
            master = masters[0]
            master_sha = hashlib.sha256(master.read_bytes()).hexdigest()

            brief = assert_ok(call(root, "POST", f"/api/opportunities/{key}/tailoring/brief", {}))
            self.assertTrue(brief["brief_created"])
            self.assertIn("verified_evidence", brief["brief_data"])
            self.assertTrue(brief["brief_data"]["recommendations"]["do_not_add"])

            unsupported = copy.deepcopy(TAILORING_CONFIG)
            unsupported["summary"] = "Expert in CANape, MATLAB and CANoe validation."
            rejected_config = call(root, "POST",
                                   f"/api/opportunities/{key}/tailoring/config", unsupported)
            self.assertEqual(rejected_config[0], 400)
            self.assertIn("unsupported", rejected_config[1]["error"].lower())
            saved = assert_ok(call(root, "POST",
                                   f"/api/opportunities/{key}/tailoring/config",
                                   copy.deepcopy(TAILORING_CONFIG)))
            self.assertTrue(saved["saved"])

            # Real build_all/render_pdf/verify_pdf path producing actual PDFs.
            generated = assert_ok(call(root, "POST",
                                       f"/api/opportunities/{key}/tailoring/generate", {}))
            self.assertTrue(generated["generated"])
            docs = generated["documents"]
            names = {doc["name"] for doc in docs}
            self.assertEqual(names, {"Fixture_User_Resume.pdf", "Fixture_User_CoverLetter.pdf"})
            folder = Path(profile_paths.current_dir(root)
                          / generated["documents"][0]["name"]).parent

            # Locate generated PDF files and verify extracted content.
            from pypdf import PdfReader
            info = wf.inspect_opportunity(root, key)
            folder = Path(info["resume"]["generated_files"][0]).parent
            self.assertTrue(folder.is_dir())
            resume_pdf = None
            cover_pdf = None
            for doc in docs:
                status, _, body = self._download(root, key, doc["name"])
                self.assertEqual(status, 200)
                temp_pdf = Path(temp_dir) / doc["name"]
                temp_pdf.write_bytes(body)
                text = "\n".join(page.extract_text() or ""
                                 for page in PdfReader(str(temp_pdf)).pages)
                if "Resume" in doc["name"]:
                    resume_pdf = (body, text)
                else:
                    cover_pdf = (body, text)
            self.assertIsNotNone(resume_pdf)
            self.assertIsNotNone(cover_pdf)
            self.assertTrue(resume_pdf[0].startswith(b"%PDF"))
            self.assertGreaterEqual(len(resume_pdf[1].strip()), 200)
            self.assertIn("Fixture User", resume_pdf[1])
            self.assertIn("Python", resume_pdf[1])
            self.assertNotIn("CANape", resume_pdf[1])
            self.assertNotIn("MATLAB", resume_pdf[1])
            self.assertTrue(cover_pdf[0].startswith(b"%PDF"))
            self.assertIn("Fixture cover letter", cover_pdf[1])

            # Master resume untouched and workflow requires explicit approval.
            self.assertEqual(hashlib.sha256(master.read_bytes()).hexdigest(), master_sha)
            before_docs = {p.name: p.read_bytes() for p in folder.glob("*.pdf")}
            self.assertTrue(before_docs)
            detail = assert_ok(call(root, "GET", f"/api/opportunities/{key}"))
            self.assertTrue(detail["resume"]["prepared"])
            self.assertFalse(detail["resume"]["reviewed"])

            # Rejection returns to editing, keeps documents, and blocks approval.
            rejected = assert_ok(call(root, "POST",
                                      f"/api/opportunities/{key}/tailoring/reject",
                                      {"note": "Needs stronger summary"}))
            self.assertTrue(rejected["rejected"])
            approve_after_reject = call(root, "POST",
                                        f"/api/opportunities/{key}/tailoring/approve",
                                        {"approve": True})
            self.assertEqual(approve_after_reject[0], 400)
            self.assertEqual({p.name: p.read_bytes() for p in folder.glob("*.pdf")}, before_docs)

            # Regeneration archives previous version and approval then failure preserves it.
            regenerated = assert_ok(call(root, "POST",
                                         f"/api/opportunities/{key}/tailoring/generate", {},
                                         resume_builder=lambda f, r: fake_builder(
                                             f, r, payload=b"%PDF-fixture-resume-v2")))
            self.assertTrue(regenerated["generated"])
            info = wf.inspect_opportunity(root, key)
            self.assertTrue(info["resume"]["previous_versions"])
            version = info["resume"]["previous_versions"][-1]["version"]
            archived = folder / "versions" / version / "Fixture_User_Resume.pdf"
            self.assertEqual(archived.read_bytes(), before_docs["Fixture_User_Resume.pdf"])
            approved = assert_ok(call(root, "POST",
                                      f"/api/opportunities/{key}/tailoring/approve",
                                      {"approve": True}))
            self.assertTrue(approved["approved"])
            v2_bytes = (folder / "Fixture_User_Resume.pdf").read_bytes()
            self.assertEqual(v2_bytes, b"%PDF-fixture-resume-v2")
            failed = call(root, "POST", f"/api/opportunities/{key}/tailoring/generate", {},
                          resume_builder=lambda f, r: fake_builder(f, r, fail=True))
            self.assertEqual(failed[0], 400)
            self.assertIn("invalid generated resume", failed[1]["error"])
            self.assertEqual((folder / "Fixture_User_Resume.pdf").read_bytes(), v2_bytes)
            self.assertTrue(wf.inspect_opportunity(root, key)["resume"]["reviewed"])
            self.assertEqual(hashlib.sha256(master.read_bytes()).hexdigest(), master_sha)

    @staticmethod
    def _download(root, key, name):
        document = ui.read_generated_document(key, name, root=root)
        return 200, document["content_type"], document["bytes"]


class AnswerBankAcceptanceTests(unittest.TestCase):
    def test_approved_low_relevance_needs_review_restricted_and_jd_change_invalidation(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            key = seed_opportunity(root)
            base = f"/api/opportunities/{key}"

            banks.add_question("Willing to relocate?", "Yes", root=root)
            assert banks.approve_answer("Willing to relocate?", root=root)["ok"]
            banks.add_question("Are you comfortable with travel?", "Sometimes", root=root)
            added = assert_ok(call(root, "POST", "/api/answers", {
                "question": "Do you require visa sponsorship?", "answer": "No",
            }))
            self.assertEqual(added["answer"]["status"], "restricted")

            approved = assert_ok(call(root, "POST", f"{base}/questions/review", {
                "question": "Willing to relocate?",
            }))
            self.assertEqual(approved["status"], "approved")
            self.assertTrue(approved["auto_reusable"])
            self.assertEqual(approved["proposed_answer"], "Yes")

            needs_review = assert_ok(call(root, "POST", f"{base}/questions/review", {
                "question": "Are you comfortable with travel?",
            }))
            self.assertNotEqual(needs_review["status"], "approved")
            self.assertTrue(needs_review["requires_user_confirmation"])
            self.assertFalse(needs_review["auto_reusable"])
            self.assertEqual(needs_review["proposed_answer"], "Sometimes")

            low = assert_ok(call(root, "POST", f"{base}/questions/review", {
                "question": "What is your favorite color?",
            }))
            self.assertEqual(low["status"], "new_question")
            self.assertIsNone(low["proposed_answer"])
            self.assertTrue(low["requires_user_confirmation"])

            restricted = assert_ok(call(root, "POST", f"{base}/questions/review", {
                "question": "Do you require visa sponsorship?",
            }))
            self.assertEqual(restricted["status"], "restricted")
            self.assertTrue(restricted["sensitive"])
            self.assertFalse(restricted["auto_reusable"])
            no_answer = call(root, "POST", f"{base}/questions/approve", {
                "question": "Do you require visa sponsorship?", "approve": True,
            })
            self.assertEqual(no_answer[0], 400)
            self.assertEqual(no_answer[1]["code"], "answer_required")
            saved_restricted = assert_ok(call(root, "POST", f"{base}/questions/answer", {
                "question": "Do you require visa sponsorship?", "answer": "No",
            }))
            self.assertEqual(saved_restricted["status"], "restricted")
            approved_app = assert_ok(call(root, "POST", f"{base}/questions/approve", {
                "question": "Do you require visa sponsorship?", "approve": True,
            }))
            self.assertEqual(approved_app["status"], "approved")
            self.assertFalse(approved_app["record"]["auto_reusable"])
            self.assertEqual(approved_app["scope"], "application")
            confirmed = assert_ok(call(root, "POST", f"{base}/questions/confirm", {
                "question": "Do you require visa sponsorship?", "approve": True, "answer": "No",
            }))
            self.assertEqual(confirmed["status"], "confirmed_for_job")
            self.assertFalse(confirmed["record"]["auto_reusable"])
            self.assertTrue(confirmed["record"]["confirmed_for_job"])
            bank_entry = next(item for item in banks.list_answers(root=root)
                              if item["question"] == "Do you require visa sponsorship?")
            self.assertEqual(bank_entry["status"], "restricted")

            for question, answer in (
                ("Are you comfortable with travel?", "Sometimes"),
                ("What is your favorite color?", "Blue"),
            ):
                resolved = assert_ok(call(root, "POST", f"{base}/questions/confirm", {
                    "question": question, "approve": True, "answer": answer,
                }))
                self.assertIn(resolved["status"], ("approved", "confirmed_for_job"))

            prepare_ready(root, key, approve=False)
            assert_ok(call(root, "POST", f"{base}/tailoring/approve", {"approve": True}))
            assert_ok(call(root, "POST", f"{base}/questions/reviewed", {"confirm": True}))
            approved_submission = assert_ok(call(root, "POST", f"{base}/submission/approve",
                                                 {"approve": True}))
            self.assertTrue(approved_submission["human_approved"])
            detail_before = assert_ok(call(root, "GET", base))
            fingerprint_before = detail_before["jd_meta"]["fingerprint"]
            legal_record = detail_before["questions"][-1]
            self.assertEqual(legal_record["jd_fingerprint"], fingerprint_before)

            # Changing the JD invalidates prior resume, question, legal, and submission approvals.
            changed = assert_ok(call(root, "POST", f"{base}/jd", {
                "jd_text": STRONG_JD + "\nAdditional preferred qualification: C++.\n",
            }))
            self.assertTrue(changed["jd_changed"])
            self.assertTrue(changed["approvals_invalidated"])
            detail_after = assert_ok(call(root, "GET", base))
            self.assertFalse(detail_after["resume"]["prepared"])
            self.assertFalse(detail_after["resume"]["reviewed"])
            self.assertFalse(detail_after["questions_reviewed"])
            self.assertFalse(detail_after["submission"]["approved"])
            self.assertNotEqual(detail_after["jd_meta"]["fingerprint"], fingerprint_before)
            stale = next(item for item in detail_after["questions"]
                         if item["question"] == "Do you require visa sponsorship?")
            self.assertFalse(stale.get("confirmed_for_job"))
            self.assertEqual(stale.get("status"), "restricted")
            self.assertTrue(stale.get("requires_user_confirmation"))
            self.assertEqual(detail_after.get("legal_confirmations") or {}, {})


class WorkflowTrackerAcceptanceTests(unittest.TestCase):
    def test_simulated_user_approved_submission_12_columns_protection_and_idempotency(self):
        import openpyxl
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            key = seed_opportunity(root)
            base = f"/api/opportunities/{key}"
            prepare_ready(root, key, approve=True)
            review = assert_ok(call(root, "GET", f"{base}/submission"))
            self.assertTrue(review["ready_for_submission"], review["blockers"])
            self.assertFalse(review["automatic_submission"])
            self.assertFalse(review["human_approved"])
            no_approve = call(root, "POST", f"{base}/submission/approve", {"approve": False})
            self.assertEqual(no_approve[0], 400)
            self.assertEqual(tracker_service.list_applications(root)["applications"], [])

            approved = assert_ok(call(root, "POST", f"{base}/submission/approve",
                                      {"approve": True, "note": "reviewed fixture application"}))
            self.assertTrue(approved["human_approved"])
            self.assertFalse(approved["automatic_submission"])
            no_confirm = call(root, "POST", f"{base}/submission/record", {"confirm": False})
            self.assertEqual(no_confirm[0], 400)
            self.assertEqual(tracker_service.list_applications(root)["applications"], [])

            # Explicit simulated user submission recording (never a real portal submission).
            recorded = assert_ok(call(root, "POST", f"{base}/submission/record", {
                "confirm": True,
                "note": "Synthetic acceptance test submission recorded by user",
            }))
            self.assertTrue(recorded["submitted_by_user"])
            self.assertTrue(recorded["tracker_recorded"])
            self.assertEqual(recorded["workflow_state"], "Submitted by user")
            rows = tracker_service.list_applications(root)["applications"]
            self.assertEqual(len(rows), 1)
            row = rows[0]
            self.assertEqual(row["company"], "Fixture Motors")
            self.assertEqual(row["job_title"], "ADAS Validation Engineer")
            self.assertEqual(row["status"], "Applied")
            self.assertEqual(row["job_id"], "J1")
            self.assertEqual(row["job_url"], "https://example.com/job/1")

            tracker_path = profile_paths.tracker_path(root)
            workbook = openpyxl.load_workbook(tracker_path)
            try:
                applications = workbook["Applications"]
                header = tuple(next(applications.iter_rows(min_row=1, max_row=1,
                                                           values_only=True)))
                self.assertEqual(header, (
                    "Date Applied", "Company", "Job Title", "Job ID", "Job URL", "Location",
                    "Posted Date", "Fit Score", "Portal/ATS", "Status", "Notes", "Match %",
                ))
                self.assertEqual(len(header), 12)
                data_rows = [row for row in applications.iter_rows(
                    min_row=2, values_only=True) if row and row[1]]
                self.assertEqual(len(data_rows), 1)
                self.assertEqual(data_rows[0][0] is not None, True)
                self.assertEqual(data_rows[0][1], "Fixture Motors")
                self.assertEqual(data_rows[0][2], "ADAS Validation Engineer")
                self.assertEqual(data_rows[0][3], "J1")
                self.assertEqual(data_rows[0][9], "Applied")
            finally:
                workbook.close()

            # Duplicate recording is idempotent.
            repeated = assert_ok(call(root, "POST", f"{base}/submission/record",
                                      {"confirm": True}))
            self.assertTrue(repeated["already_recorded"])
            self.assertTrue(repeated["tracker_recorded"])
            self.assertEqual(len(tracker_service.list_applications(root)["applications"]), 1)

            # Follow-up retains protection and prevents accidental regression.
            followed = assert_ok(call(root, "POST", f"{base}/follow-up",
                                      {"note": "Synthetic recruiter screen scheduled"}))
            self.assertEqual(followed["workflow_state"], "Follow-up / completed")
            blocked_reject = call(root, "POST", f"{base}/tailoring/reject", {})
            self.assertIn(blocked_reject[0], (400, 409))
            blocked_approve = call(root, "POST", f"{base}/tailoring/approve",
                                   {"approve": True})
            self.assertIn(blocked_approve[0], (400, 409))
            blocked_jd = call(root, "POST", f"{base}/jd", {"jd_text": STRONG_JD + "x"})
            detail_after_jd = assert_ok(call(root, "GET", base))
            self.assertEqual(detail_after_jd["workflow_state"], "Follow-up / completed")
            self.assertTrue(detail_after_jd["submission"]["submitted"])
            self.assertEqual(blocked_jd[0], 200)

            # Tracker status update keeps schema and row count stable.
            updated = assert_ok(call(root, "POST", "/api/tracker/update", {
                "company": "Fixture Motors", "job_id": "J1",
                "title": "ADAS Validation Engineer", "status": "Interview",
                "note": "Phone screen scheduled",
            }))
            self.assertTrue(updated["updated"]["changed"])
            apps = assert_ok(call(root, "GET", "/api/applications"))
            self.assertEqual(len(apps["applications"]), 1)
            self.assertEqual(apps["applications"][0]["source"], "workflow+tracker")
            self.assertEqual(apps["applications"][0]["tracker"]["status"], "Interview")
            workbook = openpyxl.load_workbook(tracker_path)
            try:
                sheet = workbook["Applications"]
                header = tuple(next(sheet.iter_rows(min_row=1, max_row=1, values_only=True)))
                self.assertEqual(len(header), 12)
                populated_rows = [row for row in sheet.iter_rows(
                    min_row=2, values_only=True) if row and row[1]]
                self.assertEqual(len(populated_rows), 1)
                self.assertEqual(populated_rows[0][9], "Interview")
                self.assertEqual(populated_rows[0][1], "Fixture Motors")
            finally:
                workbook.close()
            dashboard = assert_ok(call(root, "GET", "/api/dashboard"))
            self.assertEqual(dashboard["applications"]["tracker"]["total"], 1)
            self.assertNotIn(str(root), json.dumps(dashboard))


class RecoveryAcceptanceTests(unittest.TestCase):
    def test_missing_malformed_jd_and_invalid_generation_recovery(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir, tracker=False)
            key = seed_opportunity(root, jd_text="", job_id="INC1",
                                   url="https://example.com/job/incomplete")
            base = f"/api/opportunities/{key}"
            detail = assert_ok(call(root, "GET", base))
            self.assertFalse(detail["jd_available"])
            self.assertEqual(detail["jd_completeness"], "missing")
            self.assertEqual(detail["workflow_state"], "Discovered")

            empty_attach = call(root, "POST", f"{base}/jd", {"jd_text": "   "})
            self.assertEqual(empty_attach[0], 400)
            self.assertEqual(assert_ok(call(root, "GET", base))["job"]["url"],
                             "https://example.com/job/incomplete")
            bad_upload = call(root, "POST", f"{base}/jd", {
                "filename": "../bad.exe",
                "content": base64.b64encode(b"not a job description").decode("ascii"),
            })
            self.assertEqual(bad_upload[0], 400)
            still = assert_ok(call(root, "GET", base))
            self.assertEqual(still["job"]["url"], "https://example.com/job/incomplete")
            self.assertFalse(still["jd_available"])

            # Malformed/nonsense text is handled without inventing tiers; valid JD then repairs it.
            malformed = assert_ok(call(root, "POST", f"{base}/jd", {
                "jd_text": "asdf qwer zxcv",
            }))
            self.assertIn(malformed["match"]["analysis_completeness"],
                          ("incomplete", "partial", "complete"))
            repaired = assert_ok(call(root, "POST", f"{base}/jd", {
                "jd_text": STRONG_JD,
            }))
            self.assertEqual(repaired["match"]["tier"], "A")
            self.assertEqual(repaired["match"]["analysis_completeness"], "complete")

            masters = resume_service.list_master_resumes(root)
            master_sha = hashlib.sha256(masters[0].read_bytes()).hexdigest()
            assert_ok(call(root, "POST", f"{base}/tailoring/brief", {}))
            assert_ok(call(root, "POST", f"{base}/tailoring/config",
                           copy.deepcopy(TAILORING_CONFIG)))
            no_files = call(root, "POST", f"{base}/tailoring/generate", {},
                            resume_builder=lambda f, r: fake_builder(f, r, no_files=True))
            self.assertEqual(no_files[0], 400)
            self.assertIn("generated no files", no_files[1]["error"].lower())
            workspace = assert_ok(call(root, "GET", f"{base}/tailoring"))
            self.assertFalse(workspace["resume"]["prepared"])
            self.assertEqual(workspace["documents"], [])

            failed = call(root, "POST", f"{base}/tailoring/generate", {},
                          resume_builder=lambda f, r: fake_builder(f, r, fail=True))
            self.assertEqual(failed[0], 400)
            workspace = assert_ok(call(root, "GET", f"{base}/tailoring"))
            self.assertFalse(workspace["resume"]["prepared"])
            self.assertTrue(workspace["resume"]["last_error"])
            self.assertEqual(hashlib.sha256(masters[0].read_bytes()).hexdigest(), master_sha)

    def test_unavailable_tracker_interrupted_workflow_malformed_state_and_repeats(self):
        # Unavailable tracker preserves submission and syncs once after tracker initialization.
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir, tracker=False)
            key = seed_opportunity(root)
            base = f"/api/opportunities/{key}"
            prepare_ready(root, key, approve=True)
            assert_ok(call(root, "POST", f"{base}/submission/approve", {"approve": True}))
            recorded = assert_ok(call(root, "POST", f"{base}/submission/record",
                                      {"confirm": True}))
            self.assertTrue(recorded["submitted_by_user"])
            self.assertFalse(recorded["tracker_recorded"])
            self.assertTrue(recorded["recovery"])
            self.assertEqual(recorded["workflow_state"], "Submitted by user")
            assert_ok(call(root, "POST", "/api/tracker/init", {}))
            synced = assert_ok(call(root, "POST", f"{base}/submission/record",
                                    {"confirm": True}))
            self.assertTrue(synced["already_recorded"])
            self.assertTrue(synced["tracker_recorded"])
            repeat = assert_ok(call(root, "POST", f"{base}/submission/record",
                                    {"confirm": True}))
            self.assertTrue(repeat["already_recorded"])
            self.assertEqual(len(tracker_service.list_applications(root)["applications"]), 1)

        # Interrupted mid-workflow state resumes without losing prepared documents/master.
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            key = seed_opportunity(root)
            base = f"/api/opportunities/{key}"
            prepare_ready(root, key, approve=False)
            master = resume_service.list_master_resumes(root)[0]
            master_sha = hashlib.sha256(master.read_bytes()).hexdigest()
            # Reload from disk as a fresh process/restart would.
            state = wf.load_workflow_state(root)
            entry = state["opportunities"][key]
            self.assertTrue(entry["resume"]["prepared"])
            self.assertFalse(entry["resume"]["reviewed"])
            resumed = assert_ok(call(root, "POST", f"{base}/tailoring/approve",
                                     {"approve": True}))
            self.assertTrue(resumed["approved"])
            assert_ok(call(root, "POST", f"{base}/questions/reviewed", {"confirm": True}))
            assert_ok(call(root, "POST", f"{base}/submission/approve", {"approve": True}))
            recorded = assert_ok(call(root, "POST", f"{base}/submission/record",
                                      {"confirm": True}))
            self.assertTrue(recorded["tracker_recorded"])
            self.assertEqual(len(tracker_service.list_applications(root)["applications"]), 1)
            self.assertEqual(hashlib.sha256(master.read_bytes()).hexdigest(), master_sha)

            # Repeated discovery of the same posting is idempotent.
            before_order = len(wf.load_workflow_state(root)["order"])
            repeated = wf.discover_jobs(root, [posting()], today=TODAY)
            self.assertTrue(repeated["ok"])
            self.assertEqual(len(wf.load_workflow_state(root)["order"]), before_order)

        # Malformed workflow state is preserved as a corrupt backup and recovers safely.
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            key = seed_opportunity(root)
            master = resume_service.list_master_resumes(root)[0]
            master_sha = hashlib.sha256(master.read_bytes()).hexdigest()
            state_path = profile_paths.workflow_path(root)
            corrupt = b"{not valid json"
            state_path.write_bytes(corrupt)
            recovered = wf.load_workflow_state(root)
            self.assertEqual(recovered["opportunities"], {})
            backups = list(state_path.parent.glob("workflow.corrupt-*.json"))
            self.assertEqual(len(backups), 1)
            self.assertEqual(backups[0].read_bytes(), corrupt)
            again = wf.discover_jobs(root, [posting()], today=TODAY)
            self.assertTrue(again["ok"])
            self.assertEqual(len(wf.load_workflow_state(root)["order"]), 1)
            self.assertEqual(backups[0].read_bytes(), corrupt)
            self.assertEqual(hashlib.sha256(master.read_bytes()).hexdigest(), master_sha)
            # UI API also reports healthy recovered state rather than crashing.
            dashboard = assert_ok(call(root, "GET", "/api/dashboard"))
            self.assertEqual(dashboard["opportunities"]["total"], 1)


class UiAcceptanceBrowserTests(unittest.TestCase):
    def test_full_ui_acceptance_onboarding_pages_refresh_and_api_failure(self):
        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            self.skipTest("playwright is not installed")
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "profile"
            resume_path = Path(temp_dir) / "resume.docx"
            resume_path.write_bytes(docx_bytes(RESUME_LINES))
            server = ui_server.create_server(root=root, port=0)
            port = server.server_address[1]
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with sync_playwright() as playwright:
                    try:
                        browser = playwright.chromium.launch(headless=True)
                    except Exception:
                        self.skipTest("Chromium is not available for browser acceptance test")
                    page = browser.new_page()
                    page_errors = []
                    console_errors = []
                    failed_responses = []
                    page.on("pageerror", lambda error: page_errors.append(str(error)))
                    page.on("console", lambda message: console_errors.append(message.text)
                            if message.type == "error" else None)
                    page.on("response", lambda response: failed_responses.append(
                        (response.status, response.url)) if response.status >= 400 else None)
                    page.set_default_timeout(25000)
                    page.goto(f"http://127.0.0.1:{port}/", wait_until="networkidle")

                    # Fresh onboarding through the real UI.
                    self.assertIn("Welcome to Job Agent", page.content())
                    page.get_by_role("button", name="Create local profile & continue").click()
                    page.wait_for_selector("text=Add your master resume")
                    page.set_input_files("input[type=file]", str(resume_path))
                    page.get_by_role("button", name="Upload resume").click()
                    page.wait_for_selector("text=Review extracted information", timeout=15000)
                    contact = page.locator(".card", has_text="Contact information").first
                    contact.locator("input").nth(0).fill("Fixture User")
                    page.get_by_role("button", name="Confirm profile details").click()
                    preferred_card = page.locator(
                        "[data-question-id='personal.preferred_name']"
                    )
                    preferred_card.locator("input[type='text']").fill("Fixture Preferred")
                    preferred_card.get_by_role("button", name="Save", exact=True).click()
                    page.wait_for_selector(
                        "[data-question-id='personal.preferred_name']"
                        "[data-status='answered_needs_review']",
                        timeout=10000,
                    )
                    preferred_card = page.locator(
                        "[data-question-id='personal.preferred_name']"
                    )
                    preferred_card.get_by_role("button", name="Approve", exact=True).click()
                    page.wait_for_selector(
                        "[data-question-id='personal.preferred_name']"
                        "[data-status='answered_approved']",
                        timeout=10000,
                    )
                    page.get_by_role("button", name="Continue to preferences").click()
                    page.wait_for_selector("text=Target job titles", timeout=10000)
                    page.locator("textarea[aria-label='Target job titles (optional)']").fill(
                        "ADAS Validation Engineer"
                    )
                    page.locator("textarea[aria-label='Preferred locations (optional)']").fill(
                        "Detroit, MI"
                    )
                    page.get_by_role("button", name="Save preferences").click()
                    page.wait_for_selector("text=Preferences saved and validated.", timeout=10000)
                    page.get_by_role("button", name="Continue to readiness").click()
                    page.wait_for_selector("text=Profile readiness", timeout=10000)
                    page.wait_for_selector("text=Enter Job Agent", timeout=10000)
                    page.get_by_role("button", name="Enter Job Agent").click()
                    page.wait_for_selector("text=Dashboard", timeout=5000)
                    page.wait_for_selector("text=Discovered opportunities", timeout=10000)

                    # Seed a synthetic opportunity + prepared docs + submitted record through
                    # backend services while the same UI server is running, then reload UI.
                    existing = profile_service.read_profile(root)["profile"]
                    existing["skills"] = list(STRONG_PROFILE["skills"])
                    existing["experience"] = copy.deepcopy(STRONG_PROFILE["experience"])
                    existing["education"] = list(STRONG_PROFILE["education"])
                    existing["projects"] = list(STRONG_PROFILE["projects"])
                    existing["certifications"] = list(STRONG_PROFILE["certifications"])
                    existing["years_experience"] = STRONG_PROFILE["years_experience"]
                    saved_existing = profile_service.save_profile(existing, root)
                    assert saved_existing["ok"], saved_existing
                    (root / "career" / "preferences").mkdir(parents=True, exist_ok=True)
                    (root / "career" / "preferences" / "companies.md").write_text(
                        COMPANIES_MD, encoding="utf-8"
                    )
                    (profile_paths.resume_dir(root) / "tailoring-base.json").write_text(
                        json.dumps(TAILORING_BASE), encoding="utf-8"
                    )
                    tracker_service.initialize_tracker(root)
                    banks.add_question("Do you require visa sponsorship?", "No", root=root)
                    discovered = wf.discover_jobs(root, [posting()], today=TODAY)
                    key = discovered["opportunities"][0]["workflow_key"]
                    prepare_ready(root, key, approve=True)
                    base = f"/api/opportunities/{key}"
                    assert_ok(call(root, "POST", f"{base}/submission/approve",
                                   {"approve": True}))
                    assert_ok(call(root, "POST", f"{base}/submission/record",
                                   {"confirm": True,
                                    "note": "Synthetic UI acceptance submission"}))

                    page.reload(wait_until="networkidle")
                    page.wait_for_selector("text=Discovered opportunities", timeout=15000)
                    self.assertIn("Dashboard", page.content())

                    # Find Jobs + Opportunity workspace.
                    page.get_by_role("button", name="Find Jobs", exact=True).click()
                    page.wait_for_selector("text=Run job discovery", timeout=15000)
                    page.wait_for_selector("text=ADAS Validation Engineer", timeout=15000)
                    self.assertIn("Approved companies", page.content())
                    page.locator(".opportunity-card", has_text="ADAS Validation Engineer") \
                        .first.get_by_role("button", name="Open opportunity").click()
                    page.wait_for_selector("text=Opportunity workspace", timeout=15000)
                    page.wait_for_selector("text=Match analysis", timeout=15000)
                    self.assertIn("This application is already submitted", page.content())
                    self.assertIn("Strong matching qualifications", page.content())
                    page.get_by_role("button", name="Back to opportunities").click()
                    page.wait_for_selector("text=Run job discovery", timeout=15000)

                    # My Applications.
                    page.get_by_role("button", name="My Applications", exact=True).click()
                    page.wait_for_selector(".application-card", timeout=15000)
                    card = page.locator(".application-card").first
                    self.assertIn("Fixture Motors", card.inner_text())
                    self.assertIn("Submitted", card.inner_text())

                    # My Resume.
                    page.get_by_role("button", name="My Resume", exact=True).click()
                    page.wait_for_selector("text=Tailored resumes", timeout=15000)
                    self.assertIn("Master", page.content())
                    self.assertIn("never overwritten", page.content())
                    self.assertIn("Fixture_User_Resume.pdf", page.content())
                    self.assertGreater(page.locator("a", has_text="Preview").count(), 0)
                    self.assertGreater(page.locator("a", has_text="Download").count(), 0)

                    # Answer Bank: canonical main questionnaire + legacy unlinked section.
                    page.get_by_role("button", name="Answer Bank", exact=True).click()
                    page.wait_for_selector("text=Questionnaire progress", timeout=15000)
                    page.wait_for_selector("[data-question-id='personal.preferred_name']", timeout=15000)
                    preferred_card = page.locator("[data-question-id='personal.preferred_name']")
                    self.assertIn(
                        "Approved",
                        preferred_card.locator(".questionnaire-question-badges").inner_text(),
                    )
                    self.assertIn("Fixture Preferred", preferred_card.inner_text())
                    page.wait_for_selector("#legacy-answer-bank", timeout=15000)
                    page.wait_for_selector("text=Do you require visa sponsorship?", timeout=15000)
                    answer_text = page.locator("#legacy-answer-bank .answer-list").inner_text()
                    self.assertIn("restricted", answer_text)

                    # Job Preferences persisted values from onboarding.
                    page.get_by_role("button", name="Job Preferences", exact=True).click()
                    page.wait_for_selector("text=Target job titles", timeout=15000)
                    titles = page.locator("textarea[aria-label='Target job titles (optional)']")
                    self.assertEqual(titles.input_value().strip(), "ADAS Validation Engineer")
                    locations = page.locator(
                        "textarea[aria-label='Preferred locations (optional)']"
                    )
                    self.assertEqual(locations.input_value().strip(), "Detroit, MI")

                    # Profile Settings reflects confirmed profile and never invented work auth.
                    page.get_by_role("button", name="Profile Settings", exact=True).click()
                    page.wait_for_selector("text=Contact information", timeout=15000)
                    self.assertEqual(
                        page.locator("input[aria-label='Full legal name']")
                        .input_value().strip(),
                        "Fixture User",
                    )
                    self.assertEqual(
                        page.locator("input[aria-label='Work authorization status']")
                        .input_value().strip(),
                        "",
                    )

                    # Dashboard refresh persistence + simulated API failure/Retry behavior.
                    page.reload(wait_until="networkidle")
                    page.wait_for_selector("text=Discovered opportunities", timeout=15000)
                    self.assertIn("Items requiring your review", page.content())
                    self.assertNotIn("Loading dashboard", page.locator("body").inner_text())
                    failed_once = {"done": False}

                    def dashboard_route(route):
                        if not failed_once["done"]:
                            failed_once["done"] = True
                            route.fulfill(
                                status=500,
                                content_type="application/json",
                                body=json.dumps({
                                    "ok": False,
                                    "error": "simulated dashboard failure",
                                    "code": "fixture_error",
                                }),
                            )
                        else:
                            route.continue_()

                    page.route("**/api/dashboard", dashboard_route)
                    page.get_by_role("button", name="Dashboard", exact=True).click()
                    page.wait_for_selector("text=simulated dashboard failure", timeout=10000)
                    page.get_by_role("button", name="Retry", exact=True).click()
                    page.wait_for_selector("text=Discovered opportunities", timeout=15000)
                    page.unroute("**/api/dashboard", dashboard_route)

                    # Only the deliberate simulated 500 may appear; no console/page errors.
                    unexpected_failed = [
                        (status, url) for status, url in failed_responses
                        if not (status == 500 and url.endswith("/api/dashboard"))
                    ]
                    self.assertEqual(unexpected_failed, [])
                    self.assertEqual(page_errors, [])
                    unexpected_console = [
                        message for message in console_errors
                        if "500" not in message and "Failed to load resource" not in message
                    ]
                    self.assertEqual(unexpected_console, [])
                    browser.close()
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)


if __name__ == "__main__":
    unittest.main()
