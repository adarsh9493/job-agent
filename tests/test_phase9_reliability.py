"""Phase 9 reliability tests: discovery, partial failures, JD attach, resume, answers, workflow, recovery.

All tests use temporary profile roots, injected fetchers/builders, and mocked network calls.
No real profile, legacy `data/`, or external network is used.
"""
from __future__ import annotations

import base64
import copy
import hashlib
import json
import sys
import tempfile
import unittest
import urllib.error
from datetime import date
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
for sub in ("scripts", "scripts/runtime", "scripts/scan", "scripts/tailoring"):
    path = str(ROOT / sub)
    if path not in sys.path:
        sys.path.insert(0, path)

import fresh_scan  # noqa: E402
import profile_paths  # noqa: E402
from services import (  # noqa: E402
    answer_bank_service as banks,
    job_normalization,
    profile_service,
    scanning_service,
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
    },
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

LUCID_JD = STRONG_JD.replace("Fixture Motors", "Lucid Motors")

COMPANIES_FIXTURE = (
    "# Target Companies\n\n"
    "| # | Company | Sector | Careers URL | ATS |\n"
    "|---|---|---|---|---|\n"
    "| 1 | Fixture Motors | Automotive | https://example.com/jobs | Workday |\n"
)

COMPANIES_LUCID = (
    "# Target Companies\n\n"
    "| # | Company | Sector | Careers URL | ATS |\n"
    "|---|---|---|---|---|\n"
    "| 1 | Lucid Motors | Automotive | https://example.com | Greenhouse |\n"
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


def make_root(temp_dir: str, *, companies: str | None = COMPANIES_FIXTURE,
              tracker: bool = True, master_bytes: bytes | None = None) -> Path:
    root = Path(temp_dir) / "profile"
    profile_service.initialize_profile(root)
    saved = profile_service.save_profile(copy.deepcopy(STRONG_PROFILE), root)
    assert saved["ok"], saved
    if companies is not None:
        (root / "career" / "preferences" / "companies.md").write_text(
            companies, encoding="utf-8"
        )
    banks.initialize(root=root)
    if tracker:
        tracker_service.initialize_tracker(root)
    (profile_paths.resume_dir(root) / "tailoring-base.json").write_text(
        json.dumps(TAILORING_BASE), encoding="utf-8"
    )
    if master_bytes is not None:
        (profile_paths.resume_dir(root) / "master_resume.docx").write_bytes(master_bytes)
    return root


def posting(title="ADAS Validation Engineer", company="Fixture Motors",
            posted=TODAY.isoformat(), url="https://example.com/job/1",
            job_id="J1", jd_text=STRONG_JD, **extra) -> dict:
    item = {
        "title": title, "company": company, "location": "Detroit, MI",
        "posted": posted, "url": url, "job_id": job_id,
        "source": "fixture-scanner", "jd_text": jd_text,
    }
    item.update(extra)
    return item


def fake_builder(folder, root, *, payload=b"%PDF-fixture-resume", fail=False):
    if fail:
        return {"ok": False, "error": "fixture renderer unavailable", "generated_files": []}
    folder = Path(folder)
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


def call(root, method: str, path: str, payload=None, **kwargs):
    return ui.dispatch(method, path, payload, root=root, **kwargs)


def assert_ok(response):
    status, payload = response
    if status != 200 or not payload.get("ok"):
        raise AssertionError(f"expected ok response, got status={status} payload={payload}")
    return payload


def write_tailoring_config(root: Path, key: str) -> Path:
    selected = wf.select_opportunity(root, key)
    assert selected["ok"], selected
    folder = Path(selected["folder"])
    (folder / "tailoring.json").write_text(json.dumps(TAILORING_CONFIG), encoding="utf-8")
    return folder


class ScenarioADiscoveryReliabilityTests(unittest.TestCase):
    def test_successful_discovery_persists_source_diagnostics_and_freshness(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir, companies=COMPANIES_LUCID)
            def fetcher(spec):
                return [{
                    "title": "ADAS Validation Engineer",
                    "company": "Lucid Motors", "location": "Detroit, MI",
                    "posted": TODAY.isoformat(), "url": "https://example.com/lucid/1",
                    "job_id": "LUCID-1", "jd_text": LUCID_JD,
                }]
            result = assert_ok(call(
                root, "POST", "/api/discovery/run",
                {"include_adjacent": False, "max_days": 7}, scan_fetcher=fetcher,
            ))
            self.assertEqual(result["status"], "success")
            self.assertEqual(result["counts"]["reviewed"], 1)
            scan = result["scan"]
            self.assertEqual(scan["outcomes"]["success"], 1)
            self.assertTrue(scan["outcome"]["success"])
            company = scan["companies"][0]
            self.assertEqual(company["company"], "Lucid Motors")
            self.assertEqual(company["status"], "scanned")
            self.assertEqual(company["scan_state"], "success")
            self.assertTrue(company["checked_at"])
            self.assertTrue(company["last_success_at"])
            self.assertTrue(company["attempts"])
            self.assertEqual(company["attempts"][0]["status"], "success")

            config = assert_ok(call(root, "GET", "/api/discovery"))
            approved = config["approved_companies"][0]
            self.assertEqual(approved["last_scan_state"], "success")
            self.assertTrue(approved["last_success_at"])
            self.assertIn("greenhouse:lucid", approved["last_sources"])
            self.assertEqual(approved["last_sources"]["greenhouse:lucid"]["last_status"],
                             "success")

            listing = assert_ok(call(root, "GET", "/api/opportunities"))
            top = listing["ranked"][0]
            self.assertEqual(top["company"], "Lucid Motors")
            self.assertEqual(top["tier"], "A")
            self.assertEqual(top["freshness"]["status"], "fresh")
            self.assertEqual(top["jd_meta"]["source"], "scanner")
            self.assertEqual(listing["last_discovery"]["scan_report"]["status"], "success")

            persisted = scanning_service.load_scan_status(root)
            lucid = persisted["companies"]["lucid"]
            self.assertEqual(lucid["last_success_state"], "success")
            self.assertTrue(lucid["sources"]["greenhouse:lucid"]["last_success_at"])

            # A valid empty board is a successful scan with zero postings, not a failure.
            empty = assert_ok(call(
                root, "POST", "/api/discovery/run", {}, scan_fetcher=lambda spec: [],
            ))
            self.assertEqual(empty["status"], "empty")
            self.assertEqual(empty["scan"]["outcomes"]["empty"], 1)
            self.assertEqual(empty["scan"]["outcomes"]["failed"], 0)
            self.assertEqual(empty["scan"]["companies"][0]["scan_state"], "empty")
            self.assertIn("successful empty scan", empty["scan"]["companies"][0]["message"])

            # Unsupported-only company list is reported separately from failure/empty success.
            unsupported = scanning_service.scan_approved_companies(
                root, companies=["Honda"], fetcher=lambda spec: []
            )
            self.assertTrue(unsupported["outcome"]["unsupported_only"])
            self.assertEqual(unsupported["outcomes"]["unsupported"], 1)
            self.assertEqual(unsupported["companies"][0]["status"], "unscanned")

    def test_http_retries_timeouts_and_malformed_responses_are_bounded_and_reported(self):
        class FakeResponse:
            def __init__(self, raw: bytes):
                self.raw = raw
            def __enter__(self):
                return self
            def __exit__(self, *exc):
                return False
            def read(self):
                return self.raw

        sleeps = []
        with mock.patch.object(fresh_scan.time, "sleep", side_effect=sleeps.append), \
                mock.patch.object(fresh_scan.urllib.request, "urlopen") as urlopen:
            urlopen.side_effect = [TimeoutError("slow"), FakeResponse(b'{"jobs": []}')]
            diag = {}
            payload = fresh_scan.http_json(
                "https://example.com/board", diagnostics=diag, timeout=2, retries=1
            )
            self.assertEqual(payload, {"jobs": []})
            self.assertEqual(diag["request_count"], 2)
            self.assertEqual(diag["retry_count"], 1)
            self.assertIsNone(diag["last_error"])
            self.assertEqual(diag["issues"], [])
            self.assertEqual(len(sleeps), 1)

        with mock.patch.object(fresh_scan.time, "sleep"), \
                mock.patch.object(fresh_scan.urllib.request, "urlopen",
                                  side_effect=TimeoutError("slow")):
            diag = {}
            self.assertIsNone(fresh_scan.http_text(
                "https://example.com/board", diagnostics=diag, timeout=2, retries=1
            ))
            self.assertEqual(diag["request_count"], 2)
            self.assertEqual(diag["retry_count"], 1)
            self.assertEqual(diag["last_error"]["error_type"], "timeout")
            self.assertEqual(diag["last_error"]["attempts"], 2)
            self.assertTrue(any(issue["error_type"] == "timeout"
                                for issue in diag["issues"]))

        with mock.patch.object(fresh_scan.time, "sleep") as sleep, \
                mock.patch.object(
                    fresh_scan.urllib.request, "urlopen",
                    side_effect=urllib.error.HTTPError(
                        "https://example.com/board", 404, "not found", {}, None
                    ),
                ):
            diag = {}
            self.assertIsNone(fresh_scan.http_json(
                "https://example.com/board", diagnostics=diag, timeout=2, retries=2
            ))
            self.assertEqual(diag["request_count"], 1)
            self.assertEqual(diag["retry_count"], 0)
            self.assertEqual(diag["last_error"]["error_type"], "http_404")
            sleep.assert_not_called()

        with mock.patch.object(fresh_scan.urllib.request, "urlopen",
                               return_value=FakeResponse(b"{not json")):
            diag = {}
            self.assertIsNone(fresh_scan.http_json(
                "https://example.com/board", diagnostics=diag, timeout=2, retries=1
            ))
            self.assertEqual(diag["request_count"], 1)
            self.assertEqual(diag["last_error"]["error_type"], "invalid_json")

        diag = {}
        with mock.patch.object(fresh_scan, "http_json", return_value={"jobs": []}):
            self.assertEqual(fresh_scan.fetch_board(
                {"type": "greenhouse", "token": "fixture"}, diagnostics=diag
            ), [])
        diag = {}
        with mock.patch.object(fresh_scan, "http_json", return_value={"unexpected": []}):
            self.assertIsNone(fresh_scan.fetch_board(
                {"type": "greenhouse", "token": "fixture"}, diagnostics=diag
            ))
            self.assertEqual(diag["last_error"]["error_type"], "invalid_response")

    def test_partial_source_failure_preserves_last_success_and_malformed_counts(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir, companies=None)
            success_jobs = [posting(company="Motional", job_id="M1", jd_text="")]

            def healthy(spec):
                if spec.get("token") == "lucid":
                    return [posting(company="Lucid Motors", url="https://example.com/l/1",
                                    job_id="L1", jd_text="")]
                if spec.get("token") == "motional":
                    return list(success_jobs)
                return None

            first = scanning_service.scan_approved_companies(
                root, companies=["Lucid Motors", "Motional"], fetcher=healthy
            )
            self.assertEqual(first["status"], "success")
            motional_first = next(item for item in first["companies"]
                                  if item["company"] == "Motional")
            self.assertTrue(motional_first["last_success_at"])
            saved_success = motional_first["last_success_at"]

            def partial_failure(spec):
                if spec.get("token") == "lucid":
                    return [posting(company="Lucid Motors", url="https://example.com/l/1",
                                    job_id="L1", jd_text="")]
                if spec.get("token") == "motional":
                    raise RuntimeError("fixture board timeout")
                return None

            second = scanning_service.scan_approved_companies(
                root, companies=["Lucid Motors", "Motional", "Honda"],
                fetcher=partial_failure,
            )
            self.assertEqual(second["status"], "partial")
            self.assertEqual(second["outcomes"]["success"], 1)
            self.assertEqual(second["outcomes"]["failed"], 1)
            self.assertEqual(second["outcomes"]["unsupported"], 1)
            motional = next(item for item in second["companies"]
                            if item["company"] == "Motional")
            self.assertEqual(motional["status"], "unreachable")
            self.assertEqual(motional["scan_state"], "failed")
            self.assertEqual(motional["last_success_at"], saved_success)
            self.assertIn("fixture board timeout", motional["last_error"])
            self.assertTrue(motional["attempts"])
            self.assertEqual(motional["attempts"][0]["status"], "failed")
            honda = next(item for item in second["companies"] if item["company"] == "Honda")
            self.assertEqual(honda["scan_state"], "unsupported")
            persisted = scanning_service.load_scan_status(root)
            self.assertEqual(persisted["companies"]["motional"]["last_success_at"],
                             saved_success)
            self.assertEqual(
                persisted["companies"]["motional"]["sources"]["greenhouse:motional"]
                ["last_status"], "failed"
            )

            info = scanning_service.company_scanner_info(
                root, companies=["Motional"]
            )[0]
            self.assertEqual(info["last_success_at"], saved_success)
            self.assertIn("fixture board timeout", info["last_error"])

            def malformed(spec):
                return [
                    {"title": "ADAS Validation Engineer", "company": "Lucid Motors",
                     "posted": "not-a-date", "url": "javascript:alert(1)", "job_id": "BAD1"},
                    {"title": "", "company": "Lucid Motors",
                     "posted": TODAY.isoformat(), "url": "https://example.com/no-title"},
                    "not-a-record",
                ]

            bad = scanning_service.scan_approved_companies(
                root, companies=["Lucid Motors"], fetcher=malformed
            )
            record = bad["companies"][0]
            self.assertEqual(record["status"], "scanned")
            self.assertEqual(record["malformed_count"], 2)
            self.assertEqual(record["incomplete_count"], 1)
            self.assertEqual(record["posting_count"], 1)
            self.assertEqual(record["record_issues"]["invalid_url"], 1)
            self.assertEqual(record["record_issues"]["not_object"], 1)
            self.assertEqual(bad["postings"][0]["url"], "")
            self.assertEqual(bad["postings"][0]["posted"], "")
            self.assertTrue(any("malformed" in warning.lower()
                                for warning in bad["warnings"]))
            self.assertTrue(any("incomplete" in warning.lower()
                                for warning in bad["warnings"]))

    def test_duplicate_normalization_helpers(self):
        self.assertEqual(
            job_normalization.canonical_url("HTTPS://www.Example.com/jobs/1/?utm_source=x"),
            job_normalization.canonical_url("https://example.com/jobs/1"),
        )
        self.assertEqual(job_normalization.canonical_url("javascript:alert(1)"), "")
        self.assertEqual(job_normalization.normalize_date("2026-12-14T10:00:00"),
                         "2026-12-14")
        self.assertEqual(job_normalization.normalize_date("not-a-date"), "")
        cleaned, problems = job_normalization.normalize_posting({
            "title": "  ADAS   Validation Engineer  ", "company": "Lucid  Motors",
            "posted": "12/14/2026", "url": "https://example.com/job/1?utm_campaign=z",
            "job_id": " L-1 ",
        })
        self.assertEqual(cleaned["title"], "ADAS Validation Engineer")
        self.assertEqual(cleaned["posted"], "2026-12-14")
        self.assertEqual(problems, [])


class ScenarioCJdAttachmentTests(unittest.TestCase):
    def test_incomplete_jd_can_be_attached_then_rescan_preserves_manual_jd(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir, companies=COMPANIES_LUCID)
            discovered = wf.discover_jobs(root, [posting(
                company="Lucid Motors", url="https://example.com/job/1",
                job_id="J1", jd_text="",
            )], today=TODAY)
            self.assertTrue(discovered["ok"])
            key = discovered["opportunities"][0]["workflow_key"]
            self.assertEqual(discovered["opportunities"][0]["analysis_completeness"],
                             "missing")
            detail = assert_ok(call(root, "GET", f"/api/opportunities/{key}"))
            self.assertFalse(detail["jd_available"])
            self.assertEqual(detail["jd_completeness"], "missing")
            self.assertEqual(detail["jd_meta"]["source"], "none")
            self.assertEqual(detail["freshness"]["status"], "fresh")
            self.assertEqual(detail["job"]["url"], "https://example.com/job/1")
            self.assertEqual(detail["job"]["source"], "fixture-scanner")

            attached = assert_ok(call(root, "POST", f"/api/opportunities/{key}/jd", {
                "filename": "role.md",
                "content": base64.b64encode(LUCID_JD.encode("utf-8")).decode("ascii"),
            }))
            self.assertEqual(attached["match"]["tier"], "A")
            self.assertTrue(attached["reanalysed"])
            self.assertEqual(attached["jd_meta"]["source"], "manual")
            self.assertEqual(attached["jd_meta"]["filename"], "role.md")
            self.assertEqual(attached["jd_meta"]["chars"], len(LUCID_JD))
            detail = assert_ok(call(root, "GET", f"/api/opportunities/{key}"))
            self.assertTrue(detail["jd_available"])
            self.assertEqual(detail["jd_completeness"], "complete")
            self.assertEqual(detail["workflow_state"], "Ready for review")
            self.assertEqual(detail["job"]["source"], "fixture-scanner")
            self.assertEqual(detail["job"]["url"], "https://example.com/job/1")

            # Re-scan with only a URL variant and no JD must update the same opportunity
            # without overwriting the manually attached JD.
            rescanned = wf.discover_jobs(root, [posting(
                company="Lucid Motors", job_id="",
                url="https://example.com/job/1/?utm_source=newsletter", jd_text="",
            )], today=TODAY)
            self.assertTrue(rescanned["ok"])
            self.assertEqual(rescanned["counts"]["reviewed"], 1)
            self.assertEqual(rescanned["counts"]["filtered"], 0)
            state = wf.load_workflow_state(root)
            self.assertEqual(len(state["order"]), 1)
            detail = assert_ok(call(root, "GET", f"/api/opportunities/{key}"))
            self.assertEqual(detail["jd_text"], LUCID_JD)
            self.assertEqual(detail["jd_completeness"], "complete")
            self.assertEqual(detail["jd_meta"]["source"], "manual")
            self.assertEqual(detail["jd_meta"]["filename"], "role.md")

            # A failed attach/evaluation must leave the existing JD and state intact.
            with mock.patch.object(wf.matching_service, "evaluate_job",
                                   side_effect=RuntimeError("fixture evaluator error")):
                failed = wf.attach_job_description(root, key, jd_text="A different JD")
            self.assertFalse(failed["ok"])
            self.assertIn("existing opportunity was not changed", failed["error"])
            unchanged = wf.inspect_opportunity(root, key)
            self.assertEqual(unchanged["jd_text"], LUCID_JD)
            self.assertEqual(unchanged["workflow_state"], "Ready for review")

    def test_jd_change_invalidates_prior_resume_and_question_approvals(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir, companies=COMPANIES_LUCID)
            discovered = wf.discover_jobs(root, [posting(
                company="Lucid Motors", jd_text=LUCID_JD,
            )], today=TODAY)
            key = discovered["opportunities"][0]["workflow_key"]
            folder = write_tailoring_config(root, key)
            # Rewrite config with the Lucid company address for the generated folder.
            config = copy.deepcopy(TAILORING_CONFIG)
            config["cover_company"] = "Lucid Motors"
            (folder / "tailoring.json").write_text(json.dumps(config), encoding="utf-8")
            prepared = wf.prepare_resume(root, key, builder=fake_builder)
            self.assertTrue(prepared["ok"], prepared)
            self.assertTrue(wf.approve_resume(root, key, approve=True)["ok"])
            self.assertTrue(wf.mark_questions_reviewed(root, key, confirm=True)["ok"])
            self.assertEqual(wf.inspect_opportunity(root, key)["workflow_state"],
                             "Application questions reviewed")

            changed_text = LUCID_JD + "\nAdditional requirement: C++ preferred.\n"
            changed = wf.attach_job_description(root, key, jd_text=changed_text)
            self.assertTrue(changed["ok"])
            self.assertTrue(changed["jd_changed"])
            self.assertTrue(changed["approvals_invalidated"])
            info = wf.inspect_opportunity(root, key)
            self.assertFalse(info["resume"]["reviewed"])
            self.assertFalse(info["resume"]["prepared"])
            self.assertTrue(info["resume"]["invalidated_reason"])
            self.assertFalse(info["questions_reviewed"])
            self.assertEqual(info["workflow_state"], "Ready for review")
            self.assertEqual(info["jd_meta"]["source"], "manual")
            self.assertEqual(info["jd_text"], changed_text)


class ScenarioDResumePreservationTests(unittest.TestCase):
    def test_generation_approval_and_regeneration_preserve_master_and_prior_version(self):
        master_bytes = b"confirmed-master-resume-bytes-v1"
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir, master_bytes=master_bytes)
            master = profile_paths.resume_dir(root) / "master_resume.docx"
            master_sha = hashlib.sha256(master.read_bytes()).hexdigest()
            discovered = wf.discover_jobs(root, [posting()], today=TODAY)
            key = discovered["opportunities"][0]["workflow_key"]
            folder = write_tailoring_config(root, key)

            first = wf.prepare_resume(
                root, key, builder=lambda f, r: fake_builder(f, r, payload=b"%PDF-v1")
            )
            self.assertTrue(first["ok"], first)
            self.assertEqual(first["workflow_state"], "Resume prepared")
            self.assertFalse(wf.approve_resume(root, key, approve=False)["ok"])
            approved = wf.approve_resume(root, key, approve=True)
            self.assertTrue(approved["ok"])
            self.assertTrue(approved["resume_reviewed"])
            self.assertEqual(hashlib.sha256(master.read_bytes()).hexdigest(), master_sha)

            second = wf.prepare_resume(
                root, key, builder=lambda f, r: fake_builder(f, r, payload=b"%PDF-v2")
            )
            self.assertTrue(second["ok"], second)
            info = wf.inspect_opportunity(root, key)
            self.assertFalse(info["resume"]["reviewed"])
            self.assertTrue(info["resume"]["prepared"])
            versions = info["resume"]["previous_versions"]
            self.assertTrue(versions)
            archived = folder / "versions" / versions[-1]["version"] / "Fixture_User_Resume.pdf"
            self.assertEqual(archived.read_bytes(), b"%PDF-v1")
            self.assertEqual((folder / "Fixture_User_Resume.pdf").read_bytes(), b"%PDF-v2")
            self.assertEqual(hashlib.sha256(master.read_bytes()).hexdigest(), master_sha)

            # Approval again, then a failed regeneration keeps approved artifacts intact.
            self.assertTrue(wf.approve_resume(root, key, approve=True)["ok"])
            failed = wf.prepare_resume(
                root, key, builder=lambda f, r: fake_builder(f, r, fail=True)
            )
            self.assertFalse(failed["ok"])
            self.assertEqual(failed["status"], "Resume generation failed")
            self.assertEqual((folder / "Fixture_User_Resume.pdf").read_bytes(), b"%PDF-v2")
            info = wf.inspect_opportunity(root, key)
            self.assertTrue(info["resume"]["reviewed"])
            self.assertEqual(hashlib.sha256(master.read_bytes()).hexdigest(), master_sha)


class ScenarioEAnswerBankTests(unittest.TestCase):
    def test_answer_bank_approval_and_restricted_behavior(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            discovered = wf.discover_jobs(root, [posting()], today=TODAY)
            key = discovered["opportunities"][0]["workflow_key"]
            banks.add_question("Willing to relocate?", "Yes", root=root)
            unapproved = wf.review_question(root, key, "Are you willing to relocate?")
            self.assertNotEqual(unapproved["status"], "approved")
            self.assertFalse(unapproved["auto_reusable"])
            self.assertTrue(unapproved["requires_user_confirmation"])
            banks.approve_answer("Willing to relocate?", root=root)
            approved = wf.review_question(root, key, "Are you willing to relocate?")
            self.assertEqual(approved["status"], "approved")
            self.assertTrue(approved["auto_reusable"])
            self.assertFalse(approved["requires_user_confirmation"])

            restricted = wf.review_question(root, key,
                                            "Do you require visa sponsorship?")
            self.assertEqual(restricted["status"], "restricted")
            self.assertTrue(restricted["requires_user_confirmation"])
            self.assertFalse(restricted["auto_reusable"])
            saved = wf.save_question_answer(
                root, key, "Do you require visa sponsorship?", "No", approve=True
            )
            self.assertEqual(saved["status"], "restricted")
            self.assertEqual(saved["answer_bank"]["status"], "restricted")
            approved_sensitive = wf.approve_question_answer(
                root, key, "Do you require visa sponsorship?"
            )
            self.assertTrue(approved_sensitive["ok"])
            self.assertEqual(approved_sensitive["status"], "approved")
            self.assertFalse(approved_sensitive["record"]["auto_reusable"])
            self.assertFalse(wf.confirm_question_for_job(
                root, key, "Do you require visa sponsorship?", approve=False
            )["ok"])
            confirmed = wf.confirm_question_for_job(
                root, key, "Do you require visa sponsorship?", approve=True
            )
            self.assertTrue(confirmed["ok"])
            self.assertEqual(confirmed["status"], "confirmed_for_job")
            self.assertEqual(confirmed["answer_bank_status"], "restricted")
            self.assertEqual(confirmed["answer"], "No")
            self.assertTrue(all(
                item["question"] != "Do you require visa sponsorship?"
                for item in banks.list_answers(root=root, status="restricted")
            ))
            review = wf.submission_review(root, key)
            self.assertFalse(review["ready_for_submission"])
            self.assertTrue(review["blockers"])


def ready_for_submission(root: Path):
    discovered = wf.discover_jobs(root, [posting()], today=TODAY)
    assert discovered["ok"], discovered
    key = discovered["opportunities"][0]["workflow_key"]
    write_tailoring_config(root, key)
    prepared = wf.prepare_resume(root, key, builder=fake_builder)
    assert prepared["ok"], prepared
    assert wf.approve_resume(root, key, approve=True)["ok"]
    assert wf.mark_questions_reviewed(root, key, confirm=True)["ok"]
    return key


class ScenarioFWorkflowApprovalTests(unittest.TestCase):
    def test_explicit_approval_idempotent_tracker_and_no_auto_submission(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            key = ready_for_submission(root)
            self.assertEqual(tracker_service.summary(root)["total"], 0)
            review_status, review = call(root, "GET",
                                         f"/api/opportunities/{key}/submission")
            self.assertEqual(review_status, 200)
            self.assertTrue(review["ready_for_submission"])
            self.assertTrue(review["requires_human_approval"])
            self.assertFalse(review["automatic_submission"])
            self.assertFalse(review["human_approved"])

            before = call(root, "POST", f"/api/opportunities/{key}/submission/record",
                          {"confirm": True})
            self.assertEqual(before[0], 400)
            self.assertEqual(tracker_service.summary(root)["total"], 0)
            refused = call(root, "POST", f"/api/opportunities/{key}/submission/approve",
                           {"approve": False})
            self.assertEqual(refused[0], 400)
            approved = assert_ok(call(
                root, "POST", f"/api/opportunities/{key}/submission/approve",
                {"approve": True, "note": "Reviewed and approved"},
            ))
            self.assertTrue(approved["human_approved"])
            self.assertFalse(approved["automatic_submission"])
            # Still no automatic submission or tracker row until explicit confirmation.
            self.assertEqual(tracker_service.summary(root)["total"], 0)
            no_confirm = call(root, "POST", f"/api/opportunities/{key}/submission/record",
                              {"confirm": False})
            self.assertEqual(no_confirm[0], 400)
            recorded = assert_ok(call(
                root, "POST", f"/api/opportunities/{key}/submission/record",
                {"confirm": True, "note": "Submitted manually in browser"},
            ))
            self.assertEqual(recorded["workflow_state"], "Submitted by user")
            self.assertTrue(recorded["tracker_recorded"])
            self.assertEqual(tracker_service.summary(root)["total"], 1)
            self.assertTrue(tracker_service.has_applied("Fixture Motors", job_id="J1",
                                                        root=root)["applied"])
            again = assert_ok(call(
                root, "POST", f"/api/opportunities/{key}/submission/record",
                {"confirm": True},
            ))
            self.assertTrue(again["already_recorded"])
            self.assertEqual(tracker_service.summary(root)["total"], 1)
            rows = tracker_service.list_applications(root)["applications"]
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]["status"], "Applied")


class ScenarioGRecoveryTests(unittest.TestCase):
    def test_corrupt_workflow_state_is_preserved_and_restart_recovers(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            discovered = wf.discover_jobs(root, [posting()], today=TODAY)
            self.assertTrue(discovered["ok"])
            state_path = profile_paths.workflow_path(root)
            corrupt_bytes = b"{not valid json"
            state_path.write_bytes(corrupt_bytes)

            recovered = wf.load_workflow_state(root)
            self.assertEqual(recovered["opportunities"], {})
            backups = list(state_path.parent.glob("workflow.corrupt-*.json"))
            self.assertEqual(len(backups), 1)
            self.assertEqual(backups[0].read_bytes(), corrupt_bytes)

            # A new discovery after the corrupt save works and leaves the corrupt backup intact.
            again = wf.discover_jobs(root, [posting()], today=TODAY)
            self.assertTrue(again["ok"])
            self.assertTrue(backups[0].is_file())
            self.assertEqual(backups[0].read_bytes(), corrupt_bytes)
            reloaded = wf.load_workflow_state(root)
            self.assertEqual(len(reloaded["order"]), 1)
            self.assertTrue((reloaded["opportunities"][reloaded["order"][0]]["match"]))

    def test_tracker_unavailable_recovers_after_restart_without_duplicates(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir, tracker=False)
            key = ready_for_submission(root)
            self.assertFalse(profile_paths.tracker_path(root).exists())
            self.assertTrue(wf.approve_submission(root, key, approve=True)["ok"])
            recorded = wf.record_submission(root, key, confirm=True)
            self.assertTrue(recorded["ok"])
            self.assertEqual(recorded["workflow_state"], "Submitted by user")
            self.assertFalse(recorded["tracker_recorded"])
            self.assertTrue(recorded["recovery"])

            tracker_service.initialize_tracker(root)
            synced = wf.record_submission(root, key, confirm=True)
            self.assertTrue(synced["already_recorded"])
            self.assertTrue(synced["tracker_recorded"])
            self.assertEqual(tracker_service.summary(root)["total"], 1)
            repeat = wf.record_submission(root, key, confirm=True)
            self.assertTrue(repeat["already_recorded"])
            self.assertEqual(tracker_service.summary(root)["total"], 1)


if __name__ == "__main__":
    unittest.main()
