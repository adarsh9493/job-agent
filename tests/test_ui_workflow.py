"""Phase 8 UI API and service tests: discovery, review, tailoring, questions, workflow, tracker.

All tests use temporary profile roots, offline fixtures, and synthetic data. No real profile,
legacy `data/`, or network access is used; discovery uses an injected fetcher.
"""
from __future__ import annotations

import base64
import copy
import hashlib
import http.client
import json
import os
import sys
import tempfile
import threading
import unittest
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for sub in ("scripts", "scripts/runtime", "scripts/scan", "scripts/tailoring"):
    path = str(ROOT / sub)
    if path not in sys.path:
        sys.path.insert(0, path)

import profile_paths  # noqa: E402
from services import (  # noqa: E402
    answer_bank_service as banks,
    preferences_service,
    profile_service,
    readiness,
    resume_service,
    scanning_service,
    tracker_service,
    ui_api_service as ui,
    workflow_service as wf,
)
import ui_server  # noqa: E402

STRONG_PROFILE = {
    "schema_version": 1,
    "identity": {
        "legal_name": "Fixture User",
        "email": "fixture@example.com",
        "phone": "555-010-0100",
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

POTENTIAL_JD = """ADAS Validation Engineer
Fixture Motors - Detroit, MI (Hybrid)
Required Qualifications:
- Python and CANoe required
- MATLAB and Simulink required
- C++ and QNX required
- Bachelor's degree in engineering
Responsibilities:
- Analyze requirements and log defects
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


def make_root(temp_dir: str, *, profile: dict | None = None, tracker: bool = True,
              companies: str | None = COMPANIES_MD, bank: bool = True,
              master_resume: bool = True, tailoring_base: bool = True) -> Path:
    root = Path(temp_dir) / "profile"
    profile_service.initialize_profile(root)
    saved = profile_service.save_profile(copy.deepcopy(profile or STRONG_PROFILE), root)
    assert saved["ok"], saved
    if companies is not None:
        (root / "career" / "preferences" / "companies.md").write_text(
            companies, encoding="utf-8"
        )
    if bank:
        banks.initialize(root=root)
    if tracker:
        tracker_service.initialize_tracker(root)
    if tailoring_base:
        (profile_paths.resume_dir(root) / "tailoring-base.json").write_text(
            json.dumps(TAILORING_BASE), encoding="utf-8"
        )
    if master_resume:
        source = Path(temp_dir) / "fixture_resume.md"
        source.write_text(RESUME_TEXT, encoding="utf-8")
        artifact = resume_service.create_review_artifact(source, root=root)
        assert artifact["ok"], artifact
        confirmed = resume_service.confirm_review(root=root, approve=True)
        assert confirmed["ok"], confirmed
        # Keep the deterministic strong fixture profile after confirming the review.
        saved = profile_service.save_profile(copy.deepcopy(profile or STRONG_PROFILE), root)
        assert saved["ok"], saved
    return root


def posting(title="ADAS Validation Engineer", company="Fixture Motors",
            posted=None, url="https://example.com/job/1", job_id="J1",
            jd_text=STRONG_JD, **extra) -> dict:
    item = {
        "title": title,
        "company": company,
        "location": "Detroit, MI",
        "posted": posted or date.today().isoformat(),
        "url": url,
        "job_id": job_id,
        "source": "fixture-scanner",
        "jd_text": jd_text,
    }
    item.update(extra)
    return item


def call(root, method: str, path: str, payload=None, **kwargs):
    return ui.dispatch(method, path, payload, root=root, **kwargs)


def assert_ok(response):
    status, payload = response
    if status != 200 or not payload.get("ok"):
        raise AssertionError(f"expected ok response, got status={status} payload={payload}")
    return payload


def all_keys(value):
    keys = set()
    if isinstance(value, dict):
        for key, nested in value.items():
            keys.add(key)
            keys.update(all_keys(nested))
    elif isinstance(value, list):
        for item in value:
            keys.update(all_keys(item))
    return keys


def fake_builder(folder, root, *, fail=False):
    if fail:
        return {"ok": False, "error": "fixture renderer unavailable", "generated_files": []}
    folder = Path(folder)
    resume = folder / "Fixture_User_Resume.pdf"
    cover = folder / "Fixture_User_CoverLetter.pdf"
    resume.write_bytes(b"%PDF-fixture-resume")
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


def seed_opportunity(root: Path, **posting_kwargs):
    discovered = wf.discover_jobs(root, [posting(**posting_kwargs)], today=date.today())
    assert discovered["ok"], discovered
    return discovered["opportunities"][0]["workflow_key"]


def prepare_generated(root: Path, key: str, *, approve: bool = True,
                      config: dict | None = None, builder=None) -> None:
    assert_ok_unittest(call(root, "POST", f"/api/opportunities/{key}/tailoring/brief", {}))
    if config is None:
        config = copy.deepcopy(TAILORING_CONFIG)
    assert_ok_unittest(call(root, "POST", f"/api/opportunities/{key}/tailoring/config", config))
    assert_ok_unittest(call(root, "POST", f"/api/opportunities/{key}/tailoring/generate", {},
                           resume_builder=builder or fake_builder))
    if approve:
        assert_ok_unittest(call(root, "POST", f"/api/opportunities/{key}/tailoring/approve",
                                {"approve": True}))
        assert_ok_unittest(call(root, "POST", f"/api/opportunities/{key}/questions/reviewed",
                                {"confirm": True}))


def assert_ok_unittest(response):
    status, payload = response
    assert status == 200 and payload.get("ok"), payload
    return payload


class DiscoveryApiTests(unittest.TestCase):
    def test_scanning_service_partial_unscanned_and_unreachable_results(self):
        fetched = {"Lucid Motors": [{
            "title": "ADAS Validation Engineer", "location": "Detroit, MI",
            "posted": date.today().isoformat(), "url": "https://example.com/job/9",
            "job_id": "L1",
        }]}

        def fetcher(spec):
            if spec.get("token") == "lucid":
                return fetched["Lucid Motors"]
            return None  # Motional unreachable; Honda has no adapter at all

        result = scanning_service.scan_approved_companies(
            companies=["Lucid Motors", "Motional", "Honda"], fetcher=fetcher
        )
        self.assertTrue(result["ok"])
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["scanned_count"], 1)
        self.assertEqual(result["failed_count"], 1)
        self.assertEqual(result["unscanned_count"], 1)
        self.assertEqual(len(result["postings"]), 1)
        self.assertEqual(result["postings"][0]["company"], "Lucid Motors")
        self.assertEqual(result["postings"][0]["source"], "fresh_scan:greenhouse")
        statuses = {item["company"]: item["status"] for item in result["companies"]}
        self.assertEqual(statuses, {
            "Lucid Motors": "scanned", "Motional": "unreachable", "Honda": "unscanned",
        })
        self.assertTrue(any("Motional" in warning for warning in result["warnings"]))
        self.assertTrue(any("Honda" in warning for warning in result["warnings"]))

    def test_discovery_controls_partial_results_and_persisted_scan(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            companies = (
                "# Target Companies\n\n"
                "| # | Company | Sector | Careers URL | ATS |\n"
                "|---|---|---|---|---|\n"
                "| 1 | Lucid Motors | Automotive | https://example.com | Greenhouse |\n"
                "| 2 | Motional | Automotive | https://example.com | Greenhouse |\n"
                "| 3 | Honda | Automotive | https://example.com | Direct |\n"
            )
            root = make_root(temp_dir, companies=companies, master_resume=False)
            today = date.today().isoformat()
            old = (date.today() - timedelta(days=30)).isoformat()
            calls = []

            def fetcher(spec):
                calls.append(spec.get("token"))
                if spec.get("token") == "lucid":
                    return [
                        {"title": "ADAS Validation Engineer", "location": "Detroit, MI",
                         "posted": today, "url": "https://example.com/job/1", "job_id": "L1"},
                        {"title": "ADAS Validation Engineer", "location": "Detroit, MI",
                         "posted": old, "url": "https://example.com/job/old", "job_id": "L0"},
                        {"title": "ADAS Validation Manager", "location": "Detroit, MI",
                         "posted": today, "url": "https://example.com/job/mgr", "job_id": "L2"},
                        {"title": "ADAS Systems Engineer", "location": "Detroit, MI",
                         "posted": today, "url": "https://example.com/job/adj", "job_id": "L3"},
                    ]
                return None

            payload = assert_ok(call(root, "POST", "/api/discovery/run",
                                     {"include_adjacent": False, "max_days": 7},
                                     scan_fetcher=fetcher))
            self.assertEqual(payload["status"], "partial")
            self.assertEqual(payload["scan"]["scanned_count"], 1)
            self.assertEqual(payload["scan"]["failed_count"], 1)
            self.assertEqual(payload["scan"]["unscanned_count"], 1)
            self.assertEqual(payload["scan"]["posting_count"], 4)
            self.assertEqual(payload["counts"]["reviewed"], 1)
            self.assertEqual(payload["counts"]["filtered"], 3)
            self.assertTrue(any("Motional" in warning for warning in payload["warnings"]))
            self.assertTrue(any("Honda" in warning for warning in payload["warnings"]))

            listing = assert_ok(call(root, "GET", "/api/opportunities"))
            self.assertEqual(len(listing["ranked"]), 1)
            self.assertIsNone(listing["ranked"][0]["tier"])
            self.assertEqual(listing["ranked"][0]["analysis_completeness"], "missing")
            self.assertEqual(listing["ranked"][0]["company"], "Lucid Motors")
            reasons = [item["reason"] for item in listing["filtered"]]
            self.assertTrue(any("older than 7 days" in reason for reason in reasons))
            self.assertTrue(any("excluded" in reason for reason in reasons))
            self.assertTrue(any("adjacent-title" in reason for reason in reasons))
            self.assertEqual(listing["last_discovery"]["scan_report"]["status"], "partial")

            # Adjacent-title option explicitly includes the adjacent role.
            adjacent = assert_ok(call(root, "POST", "/api/discovery/run",
                                      {"include_adjacent": True, "max_days": 7},
                                      scan_fetcher=fetcher))
            self.assertEqual(adjacent["counts"]["reviewed"], 2)
            listing = assert_ok(call(root, "GET", "/api/opportunities"))
            self.assertEqual(len(listing["ranked"]), 2)
            self.assertTrue(listing["last_discovery"]["filters"]["include_adjacent"])
            # Validate input types server-side.
            bad = call(root, "POST", "/api/discovery/run", {"include_adjacent": "yes"})
            self.assertEqual(bad[0], 400)
            bad_days = call(root, "POST", "/api/discovery/run", {"max_days": 999})
            self.assertEqual(bad_days[0], 400)

    def test_discovery_success_status_when_all_companies_scanned(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            companies = (
                "# Target Companies\n\n"
                "| # | Company | Sector | Careers URL | ATS |\n"
                "|---|---|---|---|---|\n"
                "| 1 | Lucid Motors | Automotive | https://example.com | Greenhouse |\n"
            )
            root = make_root(temp_dir, master_resume=False, companies=companies)
            today = date.today().isoformat()

            def fetcher(spec):
                return [{"title": "ADAS Validation Engineer", "location": "Detroit, MI",
                         "posted": today, "url": "https://example.com/job/success",
                         "job_id": "S1"}]

            result = assert_ok(call(root, "POST", "/api/discovery/run", {},
                                    scan_fetcher=fetcher))
            self.assertEqual(result["status"], "success")
            self.assertEqual(result["scan"]["scanned_count"], 1)
            self.assertEqual(result["scan"]["failed_count"], 0)
            self.assertEqual(result["scan"]["unscanned_count"], 0)
            self.assertFalse(any("Lucid Motors" in warning for warning in result["warnings"]))
            self.assertEqual(result["counts"]["reviewed"], 1)
            listing = assert_ok(call(root, "GET", "/api/opportunities"))
            self.assertEqual(listing["ranked"][0]["company"], "Lucid Motors")
            self.assertEqual(listing["last_discovery"]["scan_report"]["status"], "success")

    def test_discovery_empty_error_and_duplicate_handling(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir, master_resume=False, companies=None)
            empty = assert_ok(call(root, "GET", "/api/discovery"))
            self.assertEqual(empty["approved_companies"], [])
            result = assert_ok(call(root, "POST", "/api/discovery/run", {}))
            self.assertEqual(result["status"], "empty")
            self.assertEqual(result["counts"]["reviewed"], 0)
            self.assertEqual(result["scan"]["approved_company_count"], 0)

        with tempfile.TemporaryDirectory() as temp_dir:
            companies = (
                "# Target Companies\n\n"
                "| # | Company | Sector | Careers URL | ATS |\n"
                "|---|---|---|---|---|\n"
                "| 1 | Lucid Motors | Automotive | https://example.com | Greenhouse |\n"
            )
            root = make_root(temp_dir, master_resume=False, companies=companies)
            def failing_fetcher(spec):
                raise RuntimeError("fixture network failure")
            failed = assert_ok(call(root, "POST", "/api/discovery/run", {},
                                    scan_fetcher=failing_fetcher))
            self.assertEqual(failed["status"], "error")
            self.assertEqual(failed["scan"]["failed_count"], 1)
            self.assertTrue(any("Lucid Motors" in warning for warning in failed["warnings"]))

        with tempfile.TemporaryDirectory() as temp_dir:
            companies = (
                "# Target Companies\n\n"
                "| # | Company | Sector | Careers URL | ATS |\n"
                "|---|---|---|---|---|\n"
                "| 1 | Lucid Motors | Automotive | https://example.com | Greenhouse |\n"
            )
            root = make_root(temp_dir, master_resume=False, companies=companies)
            tracker_service.add_application(
                "Lucid Motors", "ADAS Validation Engineer", root=root,
                job_id="DUP1", url="https://example.com/job/dup", status="Applied",
            )
            today = date.today().isoformat()
            def fetcher(spec):
                return [{"title": "ADAS Validation Engineer", "location": "Detroit, MI",
                         "posted": today, "url": "https://example.com/job/dup",
                         "job_id": "DUP1"}]
            result = assert_ok(call(root, "POST", "/api/discovery/run", {},
                                    scan_fetcher=fetcher))
            self.assertEqual(result["counts"]["reviewed"], 0)
            self.assertEqual(result["counts"]["filtered"], 1)
            listing = assert_ok(call(root, "GET", "/api/opportunities"))
            self.assertTrue(any("duplicate" in item["reason"]
                                for item in listing["filtered"]))

    def test_companies_add_remove_and_config_and_scan_adapter_info(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir, master_resume=False, companies=None)
            added = assert_ok(call(root, "POST", "/api/companies", {"name": "Lucid Motors"}))
            self.assertTrue(added["added"])
            info = {item["company"]: item for item in added["approved_companies"]}
            self.assertTrue(info["Lucid Motors"]["supported"])
            self.assertIn("greenhouse", info["Lucid Motors"]["adapter"])
            duplicate = assert_ok(call(root, "POST", "/api/companies", {"name": "lucid motors"}))
            self.assertTrue(duplicate["duplicate"])
            self.assertEqual(len(duplicate["approved_companies"]), 1)
            assert_ok(call(root, "POST", "/api/companies", {"name": "Honda"}))
            config = assert_ok(call(root, "GET", "/api/discovery"))
            honda = next(item for item in config["approved_companies"]
                         if item["company"] == "Honda")
            self.assertFalse(honda["supported"])
            self.assertEqual(config["companies_status"]["status"], "Ready")
            removed = assert_ok(call(root, "DELETE", "/api/companies", {"name": "Honda"}))
            self.assertTrue(removed["removed"])
            self.assertEqual([item["company"] for item in removed["approved_companies"]],
                             ["Lucid Motors"])
            missing = call(root, "DELETE", "/api/companies", {"name": "Nonexistent"})
            self.assertEqual(missing[0], 404)
            bad = call(root, "POST", "/api/companies", {"name": ""})
            self.assertEqual(bad[0], 400)
            injected = call(root, "POST", "/api/companies", {
                "name": "Lucid Motors", "product_root": "ignored",
            })
            # Unknown extra keys are ignored; explicit path keys are rejected.
            self.assertEqual(injected[0], 200)
            path_injected = call(root, "POST", "/api/companies", {
                "name": "Lucid Motors", "path": "C:/secret",
            })
            self.assertEqual(path_injected[0], 400)
            self.assertFalse((root / "product_root").exists())

    def test_opportunity_listing_tiers_detail_filters_and_path_redaction(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            postings = [
                posting(job_id="A1", url="https://example.com/job/a"),
                posting(title="Validation Engineer", job_id="B1",
                        url="https://example.com/job/b", jd_text=POTENTIAL_JD),
                posting(title="Validation Engineer", job_id="C1",
                        url="https://example.com/job/c", jd_text=WEAK_JD),
                posting(title="ADAS Test Engineer", job_id="I1",
                        url="https://example.com/job/i", jd_text=""),
                posting(title="ADAS Validation Engineer", company="Unapproved Co",
                        job_id="X1", url="https://example.com/job/x"),
            ]
            discovered = wf.discover_jobs(root, postings, today=date.today())
            self.assertTrue(discovered["ok"])
            listing = assert_ok(call(root, "GET", "/api/opportunities"))
            ranked = listing["ranked"]
            by_id = {item["job"]["job_id"]: item for item in ranked}
            self.assertEqual(by_id["A1"]["tier"], "A")
            self.assertEqual(by_id["B1"]["tier"], "B")
            self.assertEqual(by_id["C1"]["tier"], "C")
            self.assertEqual(by_id["I1"]["tier"], None)
            self.assertEqual(by_id["I1"]["analysis_completeness"], "missing")
            self.assertNotIn("X1", by_id)
            self.assertEqual(len(ranked), 4)
            self.assertTrue(any("company not in approved list" in item["reason"]
                                for item in listing["filtered"]))
            # Compact filtered entries must not expose full JD text.
            self.assertNotIn("jd_text", json.dumps(listing["filtered"]))
            # Query filters preserve omitted entries explicitly.
            only_a = assert_ok(call(root, "GET", "/api/opportunities?tiers=A"))
            self.assertEqual([item["job"]["job_id"] for item in only_a["ranked"]], ["A1"])
            self.assertEqual(len(only_a["omitted"]), len(ranked) - 1)
            without_incomplete = assert_ok(call(
                root, "GET", "/api/opportunities?include_incomplete=false"
            ))
            self.assertTrue(all(item["tier"] for item in without_incomplete["ranked"]))
            self.assertTrue(any(item["tier"] is None
                                for item in without_incomplete["omitted"]))
            bad_filter = call(root, "GET", "/api/opportunities?tiers=Z")
            self.assertEqual(bad_filter[0], 400)

            key_a = by_id["A1"]["workflow_key"]
            detail = assert_ok(call(root, "GET", f"/api/opportunities/{key_a}"))
            self.assertTrue(detail["jd_available"])
            self.assertEqual(detail["jd_text"], STRONG_JD)
            self.assertEqual(detail["job"]["url"], "https://example.com/job/a")
            self.assertIn("strong_matching_qualifications", detail["match"])
            self.assertIn("constraint_evaluations", detail["match"])
            self.assertFalse(detail["profile"]["unconfirmed_resume_review"])
            combined = json.dumps(listing) + json.dumps(detail)
            self.assertNotIn(str(root), combined)
            self.assertNotIn(str(root).replace("\\", "/"), combined)
            keys = all_keys(listing) | all_keys(detail)
            for forbidden in ("profile_root", "folder", "path", "jd_path", "job_folder"):
                self.assertNotIn(forbidden, keys)
            missing = call(root, "GET", "/api/opportunities/does-not-exist")
            self.assertEqual(missing[0], 404)
            traversal = call(root, "GET", "/api/opportunities/..%2F..%2Fsecret")
            self.assertEqual(traversal[0], 404)

    def test_jd_attach_paste_upload_validation_and_failure_preserves_state(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            key = seed_opportunity(root, jd_text="", job_id="INC1",
                                   url="https://example.com/job/incomplete")
            detail = assert_ok(call(root, "GET", f"/api/opportunities/{key}"))
            self.assertFalse(detail["jd_available"])
            self.assertEqual(detail["jd_completeness"], "missing")

            empty = call(root, "POST", f"/api/opportunities/{key}/jd", {"jd_text": "   "})
            self.assertEqual(empty[0], 400)
            too_long = call(root, "POST", f"/api/opportunities/{key}/jd",
                            {"jd_text": "x" * (ui.MAX_JD_CHARS + 1)})
            self.assertEqual(too_long[0], 413)
            path_field = call(root, "POST", f"/api/opportunities/{key}/jd", {
                "jd_text": STRONG_JD, "path": "C:/secret.md",
            })
            self.assertEqual(path_field[0], 400)
            bad_name = call(root, "POST", f"/api/opportunities/{key}/jd", {
                "filename": "../job.md", "content": base64.b64encode(b"JD").decode(),
            })
            self.assertEqual(bad_name[0], 400)
            bad_ext = call(root, "POST", f"/api/opportunities/{key}/jd", {
                "filename": "virus.exe", "content": base64.b64encode(b"JD").decode(),
            })
            self.assertEqual(bad_ext[0], 400)

            attached = assert_ok(call(root, "POST", f"/api/opportunities/{key}/jd", {
                "jd_text": STRONG_JD,
            }))
            self.assertEqual(attached["match"]["tier"], "A")
            detail = assert_ok(call(root, "GET", f"/api/opportunities/{key}"))
            self.assertTrue(detail["jd_available"])
            self.assertEqual(detail["jd_completeness"], "complete")
            self.assertEqual(detail["job"]["url"], "https://example.com/job/incomplete")
            self.assertEqual(detail["workflow_state"], "Ready for review")

            # Uploading a text JD also works and preserves source metadata.
            uploaded = assert_ok(call(root, "POST", f"/api/opportunities/{key}/jd", {
                "filename": "complete-jd.md",
                "content": base64.b64encode(STRONG_JD.encode("utf-8")).decode("ascii"),
            }))
            self.assertEqual(uploaded["match"]["tier"], "A")
            # A failed attach must not destroy existing retrieved information.
            failed = call(root, "POST", f"/api/opportunities/{key}/jd", {"jd_text": ""})
            self.assertEqual(failed[0], 400)
            detail_after = assert_ok(call(root, "GET", f"/api/opportunities/{key}"))
            self.assertTrue(detail_after["jd_available"])
            self.assertEqual(detail_after["jd_completeness"], "complete")
            self.assertEqual(detail_after["job"]["url"], "https://example.com/job/incomplete")
            unknown = call(root, "POST", "/api/opportunities/nope/jd", {"jd_text": STRONG_JD})
            self.assertEqual(unknown[0], 404)


class ResumeTailoringApiTests(unittest.TestCase):
    def test_tailoring_brief_config_validation_generation_approval_download(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            key = seed_opportunity(root)
            master = resume_service.list_master_resumes(root)
            self.assertEqual(len(master), 1)
            master_sha = hashlib.sha256(master[0].read_bytes()).hexdigest()
            master_name = master[0].name

            workspace = assert_ok(call(root, "GET", f"/api/opportunities/{key}/tailoring"))
            self.assertIsNone(workspace["brief_data"])
            self.assertTrue(workspace["tailoring_base_present"])

            brief = assert_ok(call(root, "POST", f"/api/opportunities/{key}/tailoring/brief", {}))
            self.assertTrue(brief["brief_created"])
            brief_data = brief["brief_data"]
            self.assertIn("verified_evidence", brief_data)
            self.assertIn("recommendations", brief_data)
            self.assertTrue(brief_data["recommendations"]["emphasize"])
            self.assertTrue(any("Python" in item["item"] or "python" in item["item"].lower()
                                for item in brief_data["recommendations"]["emphasize"]))
            self.assertTrue(brief_data["recommendations"]["do_not_add"])
            self.assertNotIn(str(root), json.dumps(brief))

            # Unsupported technical term rejected by evidence validation.
            bad_config = copy.deepcopy(TAILORING_CONFIG)
            bad_config["summary"] = "Expert in CANape, MATLAB and CANoe validation."
            rejected = call(root, "POST", f"/api/opportunities/{key}/tailoring/config", bad_config)
            self.assertEqual(rejected[0], 400)
            self.assertIn("unsupported", rejected[1]["error"].lower())
            unknown_field = call(root, "POST", f"/api/opportunities/{key}/tailoring/config", {
                "summary": "x", "injected": "y",
            })
            self.assertEqual(unknown_field[0], 400)

            saved = assert_ok(call(root, "POST", f"/api/opportunities/{key}/tailoring/config",
                                   TAILORING_CONFIG))
            self.assertTrue(saved["saved"])
            self.assertEqual(saved["config_data"]["summary"], TAILORING_CONFIG["summary"])
            self.assertNotIn(str(root), json.dumps(saved))

            # Generation failure is reported honestly and preserves resumability.
            failed = call(root, "POST", f"/api/opportunities/{key}/tailoring/generate", {},
                          resume_builder=lambda folder, root: fake_builder(folder, root, fail=True))
            self.assertEqual(failed[0], 400)
            self.assertIn("fixture renderer unavailable", failed[1]["error"])
            workspace = assert_ok(call(root, "GET", f"/api/opportunities/{key}/tailoring"))
            self.assertFalse(workspace["resume"]["prepared"])
            self.assertEqual(workspace["documents"], [])
            self.assertTrue(workspace["resume"]["last_error"])
            self.assertNotIn(str(root), json.dumps(workspace))

            generated = assert_ok(call(root, "POST", f"/api/opportunities/{key}/tailoring/generate",
                                       {}, resume_builder=fake_builder))
            self.assertTrue(generated["generated"])
            self.assertTrue(generated["resume"]["prepared"])
            self.assertFalse(generated["resume"]["reviewed"])
            names = {doc["name"] for doc in generated["documents"]}
            self.assertEqual(names, {"Fixture_User_Resume.pdf", "Fixture_User_CoverLetter.pdf"})
            for doc in generated["documents"]:
                self.assertTrue(doc["preview_url"].startswith("/api/opportunities/"))
                self.assertNotIn(str(root), json.dumps(doc))
            # Master resume is byte-for-byte unchanged.
            self.assertEqual(master[0].name, master_name)
            self.assertEqual(hashlib.sha256(master[0].read_bytes()).hexdigest(), master_sha)

            # Explicit approval gate.
            no_approval = call(root, "POST", f"/api/opportunities/{key}/tailoring/approve", {})
            self.assertEqual(no_approval[0], 400)
            false_approval = call(root, "POST", f"/api/opportunities/{key}/tailoring/approve",
                                  {"approve": False})
            self.assertEqual(false_approval[0], 400)
            approved = assert_ok(call(root, "POST", f"/api/opportunities/{key}/tailoring/approve",
                                      {"approve": True}))
            self.assertTrue(approved["approved"])
            self.assertTrue(approved["resume"]["reviewed"])

            # Preview/download returns the generated PDF bytes and blocks traversal.
            document = ui.read_generated_document(key, "Fixture_User_Resume.pdf", root=root)
            self.assertEqual(document["content_type"], "application/pdf")
            self.assertEqual(document["bytes"], b"%PDF-fixture-resume")
            missing_doc = call(root, "GET", f"/api/opportunities/{key}/documents/nope.pdf")
            self.assertEqual(missing_doc[0], 404)
            with self.assertRaises(ui.UIError) as caught:
                ui.read_generated_document(key, "../Fixture_User_Resume.pdf", root=root)
            self.assertEqual(caught.exception.status, 404)
            with self.assertRaises(ui.UIError):
                ui.read_generated_document("../x", "Fixture_User_Resume.pdf", root=root)

            # My Resume lists the generated documents linked to the job.
            overview = assert_ok(call(root, "GET", "/api/resumes"))
            self.assertEqual(overview["master"]["status"], "Ready")
            self.assertIn(master_name, overview["master"]["files"])
            self.assertTrue(overview["review"]["confirmed"])
            self.assertEqual(len(overview["generated"]), 1)
            generated_job = overview["generated"][0]
            self.assertEqual(generated_job["company"], "Fixture Motors")
            self.assertTrue(generated_job["resume"]["reviewed"])
            self.assertEqual({doc["name"] for doc in generated_job["documents"]}, names)
            self.assertNotIn(str(root), json.dumps(overview))

    def test_reject_returns_to_editing_and_blocks_approval_until_regenerated(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            key = seed_opportunity(root)
            prepare_generated(root, key, approve=False)
            rejected = assert_ok(call(root, "POST", f"/api/opportunities/{key}/tailoring/reject",
                                      {"note": "needs stronger summary"}))
            self.assertTrue(rejected["rejected"])
            self.assertFalse(rejected["resume"]["prepared"])
            self.assertFalse(rejected["resume"]["reviewed"])
            self.assertEqual(rejected["workflow_state"], "Ready for review")
            approve_after = call(root, "POST", f"/api/opportunities/{key}/tailoring/approve",
                                 {"approve": True})
            self.assertEqual(approve_after[0], 400)
            rejected_again = call(root, "POST", f"/api/opportunities/{key}/tailoring/reject", {})
            self.assertEqual(rejected_again[0], 400)
            # Regenerate and approve explicitly.
            generated = assert_ok(call(root, "POST", f"/api/opportunities/{key}/tailoring/generate",
                                       {}, resume_builder=fake_builder))
            self.assertTrue(generated["resume"]["prepared"])
            self.assertFalse(generated["resume"]["rejected_at"])
            approved = assert_ok(call(root, "POST", f"/api/opportunities/{key}/tailoring/approve",
                                      {"approve": True}))
            self.assertTrue(approved["resume"]["reviewed"])

    def test_tailoring_requires_jd_and_generated_files_are_per_job_unique(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir, tailoring_base=False)
            key_missing = seed_opportunity(root, jd_text="", job_id="NOJD",
                                           url="https://example.com/nojd")
            missing = call(root, "POST", f"/api/opportunities/{key_missing}/tailoring/brief", {})
            self.assertEqual(missing[0], 400)
            self.assertIn("job description", missing[1]["error"].lower())
            detail = assert_ok(call(root, "GET", f"/api/opportunities/{key_missing}"))
            self.assertFalse(detail["tailoring"]["tailoring_base_present"])

        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            key1 = seed_opportunity(root, title="ADAS Validation Engineer", job_id="J1",
                                    url="https://example.com/job/1")
            key2 = seed_opportunity(root, title="ADAS Test Engineer", job_id="J2",
                                    url="https://example.com/job/2")
            prepare_generated(root, key1, approve=True)
            prepare_generated(root, key2, approve=True)
            docs1 = assert_ok(call(root, "GET", f"/api/opportunities/{key1}/documents"))
            docs2 = assert_ok(call(root, "GET", f"/api/opportunities/{key2}/documents"))
            self.assertTrue(docs1["documents"])
            self.assertTrue(docs2["documents"])
            path1 = profile_paths.current_dir(root)
            folders = sorted(path.name for path in path1.iterdir() if path.is_dir())
            self.assertEqual(len(folders), 2)
            self.assertNotEqual(folders[0], folders[1])


class QuestionsApiTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = make_root(self.temp.name)
        banks.add_question("Willing to relocate?", "Yes", root=self.root)
        assert banks.approve_answer("Willing to relocate?", root=self.root)["ok"]
        banks.add_question("Are you comfortable with travel?", "Sometimes", root=self.root)
        banks.add_question("Do you require sponsorship?", "No", root=self.root)
        self.key = seed_opportunity(self.root, job_id="Q1")

    def tearDown(self):
        self.temp.cleanup()

    def base(self):
        return f"/api/opportunities/{self.key}"

    def test_approved_unapproved_low_relevance_and_new_question_behavior(self):
        approved = assert_ok(call(self.root, "POST", f"{self.base()}/questions/review", {
            "question": "Are you willing to relocate?",
        }))
        self.assertEqual(approved["status"], "approved")
        self.assertTrue(approved["auto_reusable"])
        self.assertFalse(approved["requires_user_confirmation"])
        self.assertEqual(approved["proposed_answer"], "Yes")
        self.assertEqual(approved["source"]["status"], "approved")

        unapproved = assert_ok(call(self.root, "POST", f"{self.base()}/questions/review", {
            "question": "Are you comfortable with travel?",
        }))
        self.assertNotEqual(unapproved["status"], "approved")
        self.assertTrue(unapproved["requires_user_confirmation"])
        self.assertFalse(unapproved["auto_reusable"])
        self.assertEqual(unapproved["proposed_answer"], "Sometimes")

        low = assert_ok(call(self.root, "POST", f"{self.base()}/questions/review", {
            "question": "What is your favorite color?",
        }))
        self.assertEqual(low["status"], "new_question")
        self.assertIsNone(low["proposed_answer"])
        self.assertTrue(low["requires_user_confirmation"])
        self.assertFalse(low["auto_reusable"])

        saved = assert_ok(call(self.root, "POST", f"{self.base()}/questions/answer", {
            "question": "What is your notice period?", "answer": "2 weeks",
            "approve": True,  # browser-supplied approval must be ignored
        }))
        self.assertEqual(saved["status"], "needs_review")
        self.assertFalse(saved["auto_reusable"])
        self.assertEqual(saved["answer_bank"]["status"], "needs_review")
        self.assertEqual(saved["scope"], "application")
        self.assertFalse(saved["stored_in_answer_bank"])
        bank_questions = {item["question"] for item in banks.list_answers(root=self.root)}
        self.assertNotIn("What is your notice period?", bank_questions)

        refused = call(self.root, "POST", f"{self.base()}/questions/approve", {
            "question": "What is your notice period?", "approve": False,
        })
        self.assertEqual(refused[0], 400)
        approved_answer = assert_ok(call(self.root, "POST", f"{self.base()}/questions/approve", {
            "question": "What is your notice period?", "approve": True,
        }))
        self.assertEqual(approved_answer["status"], "approved")
        self.assertIn("approved for this application only", approved_answer["record"]["reason"])
        bank_questions = {item["question"] for item in banks.list_answers(root=self.root)}
        self.assertNotIn("What is your notice period?", bank_questions)

        edited = assert_ok(call(self.root, "POST", f"{self.base()}/questions/edit", {
            "question": "What is your notice period?", "answer": "3 weeks",
        }))
        self.assertEqual(edited["status"], "needs_review")
        self.assertEqual(edited["record"]["proposed_answer"], "3 weeks")
        bank_questions = {item["question"] for item in banks.list_answers(root=self.root)}
        self.assertNotIn("What is your notice period?", bank_questions)

    def test_review_api_preserves_existing_answer_and_returns_separate_suggestion(self):
        bank_path = profile_paths.answers_path(self.root)
        bank_before = bank_path.read_bytes()
        bank_entries_before = copy.deepcopy(banks.list_answers(root=self.root))

        saved = assert_ok(call(self.root, "POST", f"{self.base()}/questions/answer", {
            "question": "Are you willing to relocate?", "answer": "No",
        }))
        self.assertEqual(saved["status"], "needs_review")
        entry_before = copy.deepcopy(
            wf.load_workflow_state(self.root)["opportunities"][self.key]
        )
        reviewed = assert_ok(call(self.root, "POST", f"{self.base()}/questions/review", {
            "question": "Are you willing to relocate?",
        }))
        self.assertTrue(reviewed["application_answer_present"])
        self.assertTrue(reviewed["existing_application_answer"])
        self.assertEqual(reviewed["status"], "needs_review")
        self.assertEqual(reviewed["proposed_answer"], "No")
        self.assertEqual(reviewed["source"]["type"], "user")
        self.assertFalse(reviewed["auto_reusable"])
        self.assertTrue(reviewed["requires_user_confirmation"])
        self.assertTrue(reviewed["suggestion"]["read_only"])
        self.assertTrue(reviewed["suggestion"]["available"])
        self.assertEqual(reviewed["suggestion"]["answer"], "Yes")
        self.assertTrue(reviewed["suggestion"]["requires_explicit_user_action"])
        self.assertFalse(reviewed["suggestion"]["auto_reusable"])
        self.assertEqual(reviewed["answer_bank_suggestion"], reviewed["suggestion"])
        self.assertEqual(
            wf.load_workflow_state(self.root)["opportunities"][self.key],
            entry_before,
        )
        self.assertEqual(bank_path.read_bytes(), bank_before)

        confirmed = assert_ok(call(self.root, "POST", f"{self.base()}/questions/confirm", {
            "question": "Are you willing to relocate?", "approve": True, "answer": "Yes",
        }))
        self.assertEqual(confirmed["status"], "confirmed_for_job")
        self.assertEqual(confirmed["answer"], "Yes")
        self.assertFalse(confirmed["auto_reusable"])
        self.assertEqual(confirmed["record"]["source"]["type"], "per_use_confirmation")
        self.assertEqual(bank_path.read_bytes(), bank_before)

        saved_restricted = assert_ok(call(
            self.root, "POST", f"{self.base()}/questions/answer", {
                "question": "Do you require sponsorship?", "answer": "Yes",
            }))
        self.assertEqual(saved_restricted["status"], "restricted")
        restricted_before = copy.deepcopy(
            wf.load_workflow_state(self.root)["opportunities"][self.key]
        )
        reviewed_restricted = assert_ok(call(
            self.root, "POST", f"{self.base()}/questions/review", {
                "question": "Do you require sponsorship?",
            }))
        self.assertTrue(reviewed_restricted["application_answer_present"])
        self.assertEqual(reviewed_restricted["status"], "restricted")
        self.assertEqual(reviewed_restricted["proposed_answer"], "Yes")
        self.assertEqual(reviewed_restricted["source"]["type"], "user")
        self.assertFalse(reviewed_restricted["auto_reusable"])
        self.assertEqual(reviewed_restricted["suggestion"]["answer"], "No")
        self.assertEqual(reviewed_restricted["suggestion"]["status"], "restricted")
        self.assertTrue(reviewed_restricted["suggestion"]["read_only"])
        self.assertEqual(
            wf.load_workflow_state(self.root)["opportunities"][self.key],
            restricted_before,
        )
        self.assertEqual(bank_path.read_bytes(), bank_before)
        self.assertEqual(banks.list_answers(root=self.root), bank_entries_before)

    def test_review_api_preserves_legacy_user_input_answer_and_returns_suggestion(self):
        question = "Are you willing to relocate?"
        state = wf.load_workflow_state(self.root)
        state["opportunities"][self.key]["questions"] = [{
            "question": question,
            "proposed_answer": "No",
            "source": {"type": "user_input", "status": "legacy"},
            "status": "needs_review",
            "requires_user_confirmation": True,
            "auto_reusable": False,
            "confirmed_for_job": False,
        }]
        wf.save_workflow_state(state, self.root)
        entry_before = copy.deepcopy(
            wf.load_workflow_state(self.root)["opportunities"][self.key]
        )
        state_path = profile_paths.workflow_path(self.root)
        workflow_before = state_path.read_bytes()
        bank_path = profile_paths.answers_path(self.root)
        bank_before = bank_path.read_bytes()
        bank_entries_before = copy.deepcopy(banks.list_answers(root=self.root))

        reviewed = assert_ok(call(
            self.root, "POST", f"{self.base()}/questions/review", {
                "question": question,
            },
        ))
        self.assertTrue(reviewed["application_answer_present"])
        self.assertTrue(reviewed["existing_application_answer"])
        self.assertEqual(reviewed["proposed_answer"], "No")
        self.assertEqual(
            reviewed["source"], {"type": "user_input", "status": "legacy"}
        )
        self.assertEqual(reviewed["status"], "needs_review")
        self.assertTrue(reviewed["requires_user_confirmation"])
        self.assertFalse(reviewed["auto_reusable"])
        self.assertFalse(reviewed["confirmed_for_job"])
        self.assertEqual(reviewed["record"], entry_before["questions"][0])
        self.assertTrue(reviewed["suggestion"]["read_only"])
        self.assertTrue(reviewed["suggestion"]["requires_explicit_user_action"])
        self.assertFalse(reviewed["suggestion"]["auto_reusable"])
        self.assertEqual(reviewed["suggestion"]["answer"], "Yes")
        self.assertEqual(reviewed["answer_bank_suggestion"], reviewed["suggestion"])
        self.assertEqual(
            wf.load_workflow_state(self.root)["opportunities"][self.key],
            entry_before,
        )
        self.assertEqual(state_path.read_bytes(), workflow_before)
        self.assertEqual(bank_path.read_bytes(), bank_before)
        self.assertEqual(banks.list_answers(root=self.root), bank_entries_before)

        repeated = assert_ok(call(
            self.root, "POST", f"{self.base()}/questions/review", {
                "question": question,
            },
        ))
        self.assertEqual(repeated["proposed_answer"], "No")
        self.assertEqual(repeated["status"], "needs_review")
        self.assertFalse(repeated["auto_reusable"])
        self.assertEqual(repeated["record"], entry_before["questions"][0])
        self.assertEqual(
            wf.load_workflow_state(self.root)["opportunities"][self.key],
            entry_before,
        )
        self.assertEqual(state_path.read_bytes(), workflow_before)
        self.assertEqual(bank_path.read_bytes(), bank_before)

    def test_review_api_normalizes_whitespace_proposed_to_legacy_answer(self):
        question = "Are you willing to relocate?"
        legacy = {
            "question": question,
            "proposed_answer": "   ",
            "answer": "No",
            "source": {"type": "user_input", "status": "legacy"},
            "status": "needs_review",
            "requires_user_confirmation": True,
            "auto_reusable": False,
            "confirmed_for_job": False,
        }
        state = wf.load_workflow_state(self.root)
        state["opportunities"][self.key]["questions"] = [copy.deepcopy(legacy)]
        wf.save_workflow_state(state, self.root)
        entry_before = copy.deepcopy(
            wf.load_workflow_state(self.root)["opportunities"][self.key]
        )
        state_path = profile_paths.workflow_path(self.root)
        workflow_before = state_path.read_bytes()
        bank_path = profile_paths.answers_path(self.root)
        bank_before = bank_path.read_bytes()
        reviewed = assert_ok(call(
            self.root, "POST", f"{self.base()}/questions/review", {
                "question": question,
            },
        ))
        self.assertEqual(reviewed["proposed_answer"], "No")
        self.assertTrue(reviewed["application_answer_present"])
        self.assertEqual(reviewed["record"], legacy)
        self.assertTrue(reviewed["suggestion"]["read_only"])
        self.assertEqual(reviewed["suggestion"]["answer"], "Yes")
        self.assertEqual(
            wf.load_workflow_state(self.root)["opportunities"][self.key],
            entry_before,
        )
        self.assertEqual(state_path.read_bytes(), workflow_before)
        self.assertEqual(bank_path.read_bytes(), bank_before)

    def test_review_api_preserves_legacy_answer_bank_applied_answer(self):
        question = "Are you willing to relocate?"
        record = {
            "question": question,
            "proposed_answer": "No",
            "source": {"type": "answer_bank", "question": question,
                       "status": "approved", "score": 1.0},
            "status": "approved",
            "requires_user_confirmation": False,
            "auto_reusable": False,
            "sensitive": False,
            "confirmed_for_job": True,
            "confirmed_at": "2026-12-19T00:00:00",
            "jd_fingerprint": "stale-fingerprint",
        }
        state = wf.load_workflow_state(self.root)
        state["opportunities"][self.key]["questions"] = [copy.deepcopy(record)]
        wf.save_workflow_state(state, self.root)
        state_path = profile_paths.workflow_path(self.root)
        bank_path = profile_paths.answers_path(self.root)
        bank_before = bank_path.read_bytes()
        bank_entries_before = copy.deepcopy(banks.list_answers(root=self.root))
        first = assert_ok(call(
            self.root, "POST", f"{self.base()}/questions/review", {
                "question": question,
            },
        ))
        self.assertTrue(first["application_answer_present"])
        self.assertEqual(first["proposed_answer"], "No")
        self.assertEqual(first["status"], "needs_review")
        self.assertFalse(first["auto_reusable"])
        self.assertIs(first["record"]["applied_to_application"], True)
        self.assertTrue(first["suggestion"]["read_only"])
        self.assertEqual(first["suggestion"]["answer"], "Yes")
        workflow_after_first = state_path.read_bytes()
        entry_after_first = copy.deepcopy(
            wf.load_workflow_state(self.root)["opportunities"][self.key]
        )
        second = assert_ok(call(
            self.root, "POST", f"{self.base()}/questions/review", {
                "question": question,
            },
        ))
        self.assertTrue(second["application_answer_present"])
        self.assertEqual(second["proposed_answer"], "No")
        self.assertFalse(second["auto_reusable"])
        self.assertEqual(
            wf.load_workflow_state(self.root)["opportunities"][self.key],
            entry_after_first,
        )
        self.assertEqual(state_path.read_bytes(), workflow_after_first)
        self.assertEqual(bank_path.read_bytes(), bank_before)
        self.assertEqual(banks.list_answers(root=self.root), bank_entries_before)

    def test_restricted_questions_require_per_use_confirmation_and_never_approve(self):
        review = assert_ok(call(self.root, "POST", f"{self.base()}/questions/review", {
            "question": "Do you require visa sponsorship?",
        }))
        self.assertEqual(review["status"], "restricted")
        self.assertTrue(review["sensitive"])
        self.assertTrue(review["requires_user_confirmation"])
        self.assertFalse(review["auto_reusable"])
        saved = assert_ok(call(self.root, "POST", f"{self.base()}/questions/answer", {
            "question": "Do you require visa sponsorship?", "answer": "No",
        }))
        self.assertEqual(saved["status"], "restricted")
        self.assertTrue(saved["requires_user_confirmation"])
        self.assertFalse(saved["auto_reusable"])
        self.assertEqual(saved["scope"], "application")
        self.assertFalse(saved["stored_in_answer_bank"])
        bank_questions = {item["question"] for item in banks.list_answers(root=self.root)}
        self.assertNotIn("Do you require visa sponsorship?", bank_questions)
        approved_app = assert_ok(call(self.root, "POST", f"{self.base()}/questions/approve", {
            "question": "Do you require visa sponsorship?", "approve": True,
        }))
        self.assertEqual(approved_app["status"], "approved")
        self.assertEqual(approved_app["scope"], "application")
        self.assertFalse(approved_app["record"]["auto_reusable"])
        self.assertEqual(approved_app["record"]["sensitive"], True)
        no_confirm = call(self.root, "POST", f"{self.base()}/questions/confirm", {
            "question": "Do you require visa sponsorship?", "answer": "No", "approve": False,
        })
        self.assertEqual(no_confirm[0], 400)
        confirmed = assert_ok(call(self.root, "POST", f"{self.base()}/questions/confirm", {
            "question": "Do you require visa sponsorship?", "approve": True, "answer": "No",
        }))
        self.assertEqual(confirmed["status"], "confirmed_for_job")
        self.assertEqual(confirmed["answer_bank_status"], "restricted")
        self.assertFalse(confirmed["record"]["auto_reusable"])
        self.assertTrue(confirmed["record"]["confirmed_for_job"])
        self.assertEqual(confirmed["scope"], "application")
        bank_questions = {item["question"] for item in banks.list_answers(root=self.root)}
        self.assertNotIn("Do you require visa sponsorship?", bank_questions)

    def test_questions_reviewed_requires_resolution_and_confirmation(self):
        review = assert_ok(call(self.root, "POST", f"{self.base()}/questions/review", {
            "question": "Do you require visa sponsorship?",
        }))
        self.assertEqual(review["status"], "restricted")
        no_confirm = call(self.root, "POST", f"{self.base()}/questions/reviewed", {})
        self.assertEqual(no_confirm[0], 400)
        blocked = call(self.root, "POST", f"{self.base()}/questions/reviewed", {"confirm": True})
        self.assertEqual(blocked[0], 400)
        self.assertIn("Do you require visa sponsorship?", blocked[1]["details"]["blockers"][0])
        assert_ok(call(self.root, "POST", f"{self.base()}/questions/confirm", {
            "question": "Do you require visa sponsorship?", "approve": True, "answer": "No",
        }))
        done = assert_ok(call(self.root, "POST", f"{self.base()}/questions/reviewed", {
            "confirm": True,
        }))
        self.assertTrue(done["questions_reviewed"])
        # Answer Bank summary remains honest: workflow confirmation never adds a global
        # restricted entry and no restricted answer was approved.
        summary = banks.summary(root=self.root)
        self.assertEqual(summary["restricted_count"], 1)
        self.assertEqual(summary["approved_count"], 1)
        bank_questions = {item["question"] for item in banks.list_answers(root=self.root)}
        self.assertNotIn("Do you require visa sponsorship?", bank_questions)


class SubmissionWorkflowApiTests(unittest.TestCase):
    def test_submission_blockers_explicit_approval_recording_and_idempotent_tracker(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            key = seed_opportunity(root)
            base = f"/api/opportunities/{key}"
            review = assert_ok(call(root, "GET", f"{base}/submission"))
            self.assertFalse(review["ready_for_submission"])
            self.assertTrue(review["blockers"])
            self.assertTrue(review["requires_human_approval"])
            self.assertFalse(review["automatic_submission"])
            refused_approve = call(root, "POST", f"{base}/submission/approve",
                                   {"approve": True})
            self.assertEqual(refused_approve[0], 400)
            self.assertIn("blockers", refused_approve[1]["details"])
            no_confirm = call(root, "POST", f"{base}/submission/approve", {})
            self.assertEqual(no_confirm[0], 400)
            record_without_approval = call(root, "POST", f"{base}/submission/record",
                                           {"confirm": True})
            self.assertEqual(record_without_approval[0], 400)
            no_record_confirm = call(root, "POST", f"{base}/submission/record", {})
            self.assertEqual(no_record_confirm[0], 400)
            self.assertEqual(tracker_service.list_applications(root)["applications"], [])

            prepare_generated(root, key, approve=True)
            ready = assert_ok(call(root, "GET", f"{base}/submission"))
            self.assertTrue(ready["ready_for_submission"], ready["blockers"])
            self.assertFalse(ready["human_approved"])
            self.assertEqual(ready["workflow_state"], "Ready for submission")
            self.assertFalse(ready["submit_allowed"])
            approved = assert_ok(call(root, "POST", f"{base}/submission/approve",
                                      {"approve": True, "note": "reviewed"}))
            self.assertTrue(approved["human_approved"])
            after_approve = assert_ok(call(root, "GET", f"{base}/submission"))
            self.assertTrue(after_approve["submit_allowed"])
            # Rejecting a resume after submission approval is refused.
            reject = call(root, "POST", f"{base}/tailoring/reject", {})
            self.assertEqual(reject[0], 400)

            no_confirm_record = call(root, "POST", f"{base}/submission/record", {})
            self.assertEqual(no_confirm_record[0], 400)
            self.assertEqual(tracker_service.list_applications(root)["applications"], [])
            recorded = assert_ok(call(root, "POST", f"{base}/submission/record", {
                "confirm": True, "note": "submitted on portal",
            }))
            self.assertTrue(recorded["submitted_by_user"])
            self.assertTrue(recorded["tracker_recorded"])
            self.assertEqual(recorded["workflow_state"], "Submitted by user")
            tracker_rows = tracker_service.list_applications(root)["applications"]
            self.assertEqual(len(tracker_rows), 1)
            self.assertEqual(tracker_rows[0]["status"], "Applied")
            self.assertEqual(tracker_rows[0]["company"], "Fixture Motors")

            retried = assert_ok(call(root, "POST", f"{base}/submission/record", {
                "confirm": True,
            }))
            self.assertTrue(retried["already_recorded"])
            self.assertEqual(len(tracker_service.list_applications(root)["applications"]), 1)

            follow = assert_ok(call(root, "POST", f"{base}/follow-up", {
                "note": "Recruiter screen booked",
            }))
            self.assertEqual(follow["workflow_state"], "Follow-up / completed")

            applications = assert_ok(call(root, "GET", "/api/applications"))
            self.assertEqual(len(applications["applications"]), 1)
            record = applications["applications"][0]
            self.assertEqual(record["source"], "workflow+tracker")
            self.assertEqual(record["workflow_state"], "Follow-up / completed")
            self.assertTrue(record["submission"]["submitted"])
            self.assertEqual(record["follow_up_note"], "Recruiter screen booked")
            self.assertTrue(record["follow_up_at"])
            self.assertEqual(record["tracker"]["status"], "Applied")
            self.assertIn("Applied", applications["tracker_statuses"])
            self.assertNotIn(str(root), json.dumps(applications))

            updated = assert_ok(call(root, "POST", "/api/tracker/update", {
                "company": "Fixture Motors", "job_id": "J1", "title": "ADAS Validation Engineer",
                "status": "Interview", "note": "Phone screen scheduled",
            }))
            self.assertTrue(updated["updated"]["changed"])
            applications = assert_ok(call(root, "GET", "/api/applications"))
            self.assertEqual(applications["applications"][0]["tracker"]["status"], "Interview")
            self.assertIn("Phone screen scheduled",
                          applications["applications"][0]["tracker"]["notes"])
            self.assertEqual(applications["tracker"]["summary"]["total"], 1)
            bad_status = call(root, "POST", "/api/tracker/update", {
                "company": "Fixture Motors", "status": "Made Up Status",
            })
            self.assertEqual(bad_status[0], 400)
            nothing = call(root, "POST", "/api/tracker/update", {"company": "Fixture Motors"})
            self.assertEqual(nothing[0], 400)
            no_row = call(root, "POST", "/api/tracker/update", {
                "company": "Missing Co", "status": "Interview",
            })
            self.assertEqual(no_row[0], 404)
            dashboard = assert_ok(call(root, "GET", "/api/dashboard"))
            self.assertEqual(dashboard["opportunities"]["total"], 1)
            self.assertEqual(dashboard["opportunities"]["by_tier"]["A"], 1)
            self.assertEqual(dashboard["applications"]["workflow"].get("Follow-up / completed"), 1)
            self.assertEqual(dashboard["applications"]["tracker"]["total"], 1)
            self.assertTrue(dashboard["recent_activity"])
            self.assertNotIn(str(root), json.dumps(dashboard))

    def test_tracker_unavailable_preserves_work_and_syncs_after_init(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir, tracker=False)
            key = seed_opportunity(root)
            base = f"/api/opportunities/{key}"
            prepare_generated(root, key, approve=True)
            assert_ok(call(root, "POST", f"{base}/submission/approve", {"approve": True}))
            recorded = assert_ok(call(root, "POST", f"{base}/submission/record",
                                      {"confirm": True}))
            self.assertTrue(recorded["submitted_by_user"])
            self.assertFalse(recorded["tracker_recorded"])
            self.assertTrue(recorded["recovery"])
            detail = assert_ok(call(root, "GET", f"{base}"))
            self.assertEqual(detail["workflow_state"], "Submitted by user")
            self.assertTrue(detail["submission"]["submitted"])
            self.assertFalse(detail["submission"]["tracker_recorded"])
            self.assertNotIn(str(root), json.dumps(detail))
            applications = assert_ok(call(root, "GET", "/api/applications"))
            self.assertFalse(applications["tracker"]["exists"])
            self.assertEqual(applications["counts"]["total"], 1)
            assert_ok(call(root, "POST", "/api/tracker/init", {}))
            synced = assert_ok(call(root, "POST", f"{base}/submission/record",
                                    {"confirm": True}))
            self.assertTrue(synced["already_recorded"])
            self.assertTrue(synced["tracker_recorded"])
            rows = tracker_service.list_applications(root)["applications"]
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["status"], "Applied")


class DashboardTrackerResumeTests(unittest.TestCase):
    def test_dashboard_and_applications_empty_states_have_no_fabricated_data(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir, tracker=False)
            dashboard = assert_ok(call(root, "GET", "/api/dashboard"))
            self.assertEqual(dashboard["opportunities"]["total"], 0)
            self.assertEqual(dashboard["opportunities"]["by_tier"],
                             {"A": 0, "B": 0, "C": 0, "Incomplete": 0})
            self.assertEqual(dashboard["recent_activity"], [])
            self.assertEqual(dashboard["follow_ups"], [])
            self.assertIsNone(dashboard["applications"]["tracker"])
            self.assertEqual(dashboard["applications"]["tracker_status"], "Missing")
            self.assertEqual(dashboard["review_items"], [])
            self.assertNotIn(str(root), json.dumps(dashboard))
            applications = assert_ok(call(root, "GET", "/api/applications"))
            self.assertEqual(applications["applications"], [])
            self.assertFalse(applications["tracker"]["exists"])
            resumes = assert_ok(call(root, "GET", "/api/resumes"))
            self.assertEqual(resumes["generated"], [])
            self.assertEqual(resumes["master"]["status"], "Ready")

    def test_dashboard_counts_are_derived_from_actual_records(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            bank = banks.add_question("Willing to relocate?", "Yes", root=root)
            self.assertTrue(bank["ok"])
            source_key = seed_opportunity(root, job_id="DASH1",
                                          url="https://example.com/job/dash")
            wf.discover_jobs(root, [
                posting(title="Validation Engineer", job_id="DASH2",
                        url="https://example.com/job/dash2", jd_text=WEAK_JD),
                posting(title="ADAS Test Engineer", job_id="DASH3",
                        url="https://example.com/job/dash3", jd_text=""),
            ], today=date.today())
            tracker_service.add_application(
                "Manual Co", "Manual Role", root=root, status="Applied",
                date=(date.today() - timedelta(days=10)).isoformat(),
            )
            dashboard = assert_ok(call(root, "GET", "/api/dashboard"))
            self.assertEqual(dashboard["opportunities"]["total"], 3)
            self.assertEqual(dashboard["opportunities"]["by_tier"]["A"], 1)
            self.assertEqual(dashboard["opportunities"]["by_tier"]["Incomplete"], 1)
            self.assertEqual(dashboard["opportunities"]["by_tier"]["A"]
                             + dashboard["opportunities"]["by_tier"]["B"]
                             + dashboard["opportunities"]["by_tier"]["C"]
                             + dashboard["opportunities"]["by_tier"]["Incomplete"], 3)
            self.assertEqual(dashboard["applications"]["tracker"]["total"], 1)
            self.assertEqual(len(dashboard["follow_ups"]), 1)
            self.assertEqual(dashboard["follow_ups"][0]["company"], "Manual Co")
            self.assertTrue(dashboard["recent_activity"])
            labels = [item["label"] for item in dashboard["review_items"]]
            self.assertTrue(any("Answer Bank" in label for label in labels))
            self.assertTrue(all(isinstance(label, str) and label for label in labels))
            # Tier match analysis and seeded key are real workflow data.
            detail = assert_ok(call(root, "GET", f"/api/opportunities/{source_key}"))
            self.assertEqual(detail["match"]["tier"], "A")
            self.assertNotIn(str(root), json.dumps(dashboard))

    def test_tracker_listing_and_service_helpers(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            tracker_service.add_application(
                "Fixture Co", "Validation Engineer", root=root, job_id="T1",
                url="https://example.com/t1", location="Detroit, MI", status="Applied",
                match=88,
            )
            listed = tracker_service.list_applications(root)
            self.assertTrue(listed["ok"])
            self.assertEqual(listed["count"], 1)
            row = listed["applications"][0]
            self.assertEqual(row["company"], "Fixture Co")
            self.assertEqual(row["job_title"], "Validation Engineer")
            self.assertEqual(row["status"], "Applied")
            self.assertIn("Applied", tracker_service.valid_statuses())
            missing = tracker_service.list_applications(Path(temp_dir) / "missing")
            self.assertFalse(missing["ok"])
            self.assertEqual(missing["status"], "Missing")

    def test_applications_merges_workflow_and_tracker_records(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            key = seed_opportunity(root)
            applications = assert_ok(call(root, "GET", "/api/applications"))
            self.assertEqual(len(applications["applications"]), 1)
            self.assertEqual(applications["applications"][0]["source"], "workflow")
            self.assertIn("Ready for review", applications["workflow_stages"])
            self.assertIn("Submitted by user", applications["workflow_stages"])
            tracker_service.add_application(
                "Other Co", "Manual Role", root=root, status="Interview",
            )
            applications = assert_ok(call(root, "GET", "/api/applications"))
            sources = {item["company"]: item["source"] for item in applications["applications"]}
            self.assertEqual(sources.get("Fixture Motors"), "workflow")
            self.assertEqual(sources.get("Other Co"), "tracker")
            self.assertEqual(applications["counts"]["total"], 2)
            self.assertEqual(applications["counts"]["tracker_only"], 1)
            self.assertNotIn(str(root), json.dumps(applications))


class UiSecurityTests(unittest.TestCase):
    def test_path_and_root_injection_rejected_across_new_endpoints(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            key = seed_opportunity(root)
            attempts = [
                ("POST", "/api/discovery/run", {"root": temp_dir}),
                ("POST", "/api/companies", {"name": "X", "profile_root": temp_dir}),
                ("POST", f"/api/opportunities/{key}/jd", {"jd_text": "x", "path": "C:/x"}),
                ("POST", f"/api/opportunities/{key}/tailoring/config",
                 {"config": TAILORING_CONFIG, "profile_dir": temp_dir}),
                ("POST", f"/api/opportunities/{key}/questions/review",
                 {"question": "Q?", "filesystem_path": temp_dir}),
                ("POST", "/api/tracker/update",
                 {"company": "Fixture Motors", "status": "Applied", "path": temp_dir}),
            ]
            for method, path, payload in attempts:
                status, response = call(root, method, path, payload)
                self.assertEqual(status, 400, (path, response))
                self.assertEqual(response["code"], "paths_not_allowed")
            success, token_injected = call(root, "POST", "/api/answers", {
                "question": "New?", "answer": "Yes", "path": temp_dir,
            })
            self.assertEqual(success, 400)
            self.assertEqual(token_injected["code"], "paths_not_allowed")

    def test_generated_document_http_download_headers_and_traversal(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            key = seed_opportunity(root)
            prepare_generated(root, key, approve=True)
            server = ui_server.create_server(root=root, port=0)
            port = server.server_address[1]
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                def request(method, path):
                    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                    try:
                        connection.request(method, path)
                        response = connection.getresponse()
                        return response.status, dict(response.getheaders()), response.read()
                    finally:
                        connection.close()
                path = f"/api/opportunities/{key}/documents/Fixture_User_Resume.pdf"
                status, headers, body = request("GET", path)
                self.assertEqual(status, 200)
                self.assertEqual(headers.get("Content-Type"), "application/pdf")
                self.assertIn("inline", headers.get("Content-Disposition", ""))
                self.assertEqual(body, b"%PDF-fixture-resume")
                status, headers, body = request("GET", path + "?download=1")
                self.assertEqual(status, 200)
                self.assertIn("attachment", headers.get("Content-Disposition", ""))
                for bad in (
                    f"/api/opportunities/{key}/documents/..%2Fprofile.json",
                    f"/api/opportunities/{key}/documents/missing.pdf",
                    "/api/opportunities/..%2F..%2Fdocuments/x.pdf",
                ):
                    status, _, _ = request("GET", bad)
                    self.assertEqual(status, 404, bad)
                # Cross-origin mutation rejected on a new Phase 8 endpoint.
                connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                connection.request(
                    "POST", "/api/discovery/run", body=b"{}",
                    headers={"Content-Type": "application/json",
                             "Origin": "https://evil.example"},
                )
                response = connection.getresponse()
                response.read()
                connection.close()
                self.assertEqual(response.status, 403)
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)

    def test_secret_and_path_redaction_in_new_responses(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            profile = copy.deepcopy(STRONG_PROFILE)
            profile["work_authorization"] = {
                "status": "authorized to work in the US",
                "api_token": "FIXTURE_SECRET_VALUE_12345",
            }
            root = make_root(temp_dir, profile=profile)
            key = seed_opportunity(root)
            prepare_generated(root, key, approve=True)
            secret = "FIXTURE_SECRET_VALUE_12345"
            for method, path, payload in (
                ("GET", "/api/dashboard", None),
                ("GET", "/api/applications", None),
                ("GET", "/api/resumes", None),
                ("GET", "/api/opportunities", None),
                ("GET", f"/api/opportunities/{key}", None),
                ("GET", f"/api/opportunities/{key}/tailoring", None),
                ("GET", f"/api/opportunities/{key}/submission", None),
                ("GET", "/api/discovery", None),
            ):
                status, response = call(root, method, path, payload)
                self.assertEqual(status, 200, (path, response))
                text = json.dumps(response)
                self.assertNotIn(secret, text, path)
                self.assertNotIn(str(root), text, path)
                self.assertNotIn(str(root).replace("\\", "/"), text, path)

    def test_ui_api_honors_profile_env_when_no_root_supplied(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            key = seed_opportunity(root)
            previous = os.environ.get(profile_paths.ENV_VAR)
            os.environ[profile_paths.ENV_VAR] = str(root)
            try:
                status, detail = ui.dispatch("GET", f"/api/opportunities/{key}")
                self.assertEqual(status, 200, detail)
                self.assertEqual(detail["workflow_key"], key)
            finally:
                if previous is None:
                    os.environ.pop(profile_paths.ENV_VAR, None)
                else:
                    os.environ[profile_paths.ENV_VAR] = previous


if __name__ == "__main__":
    unittest.main()
