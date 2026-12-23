"""Phase 7 UI API, routing, onboarding, and local server security tests.

All tests use temporary profile roots and neutral fixtures; no real profile data is read.
"""
from __future__ import annotations

import base64
import copy
import http.client
import json
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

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
    resume_service,
    tracker_service,
    ui_api_service as ui,
)
import ui_server  # noqa: E402

PROFILE = {
    "schema_version": 1,
    "identity": {
        "legal_name": "Fixture User",
        "email": "fixture@example.com",
        "phone": "555-010-0100",
    },
    "work_authorization": {"status": "fixture-reviewed"},
    "skills": ["Python", "CANoe"],
    "experience": [{"title": "ADAS Validation Engineer", "employer": "Fixture Motors",
                    "dates": "2020 - Present", "details": ["Ran HIL tests"]}],
    "education": ["B.S. Mechanical Engineering"],
    "projects": [],
    "certifications": [],
    "preferences": {},
}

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


def docx_bytes(lines: list[str]) -> bytes:
    paragraphs = "".join(
        f"<w:p><w:r><w:t>{escape(line)}</w:t></w:r></w:p>" for line in lines
    )
    document = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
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


def pdf_bytes(lines: list[str]) -> bytes:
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
    return output.encode("latin-1")


def upload_payload(filename: str, raw: bytes) -> dict:
    return {"filename": filename, "content": base64.b64encode(raw).decode("ascii")}


def make_root(temp_dir: str, *, init: bool = True, profile: dict | None = None,
              tracker: bool = False) -> Path:
    root = Path(temp_dir) / "profile"
    if init:
        profile_service.initialize_profile(root)
        if profile is not None:
            assert profile_service.save_profile(copy.deepcopy(profile), root)["ok"]
    if tracker and root.is_dir():
        tracker_service.initialize_tracker(root)
    return root


def call(root, method: str, path: str, payload=None, **kwargs):
    return ui.dispatch(method, path, payload, root=root, **kwargs)


class RoutingTests(unittest.TestCase):
    def test_first_time_routing_does_not_create_profile(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "missing-profile"
            status, payload = call(root, "GET", "/api/startup")
            self.assertEqual(status, 200)
            self.assertEqual(payload["screen"], "onboarding")
            self.assertEqual(payload["step"], "welcome")
            self.assertFalse(payload["profile_exists"])
            self.assertFalse(root.exists())

    def test_explicit_init_is_idempotent_and_routes_to_resume(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "profile"
            status, payload = call(root, "POST", "/api/onboarding/init", {})
            self.assertEqual(status, 200, payload)
            self.assertTrue(payload["ok"])
            self.assertTrue((root / "profile.json").is_file())
            self.assertTrue((root / "career" / "answers" / "answers-bank.json").is_file())
            self.assertTrue((root / "career" / "preferences" / "companies.md").is_file())
            startup = payload["startup"]
            self.assertEqual(startup["screen"], "onboarding")
            self.assertEqual(startup["step"], "resume")
            self.assertFalse(startup["profile_ready"])
            # Repeated init preserves existing files byte-for-byte.
            profile_file = root / "profile.json"
            bank_file = root / "career" / "answers" / "answers-bank.json"
            profile_file.write_text(json.dumps({"schema_version": 1, "identity": {
                "legal_name": "Existing"}}), encoding="utf-8")
            banks.add_question("Willing to relocate?", "Yes", root=root)
            before = {"profile": profile_file.read_bytes(), "bank": bank_file.read_bytes()}
            again_status, again = call(root, "POST", "/api/onboarding/init", {})
            self.assertEqual(again_status, 200)
            self.assertEqual(again["startup"]["screen"], "onboarding")
            self.assertEqual(profile_file.read_bytes(), before["profile"])
            self.assertEqual(bank_file.read_bytes(), before["bank"])

    def test_incomplete_profile_routes_to_profile_step(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir, profile={
                "schema_version": 1, "identity": {"legal_name": "Incomplete Fixture"},
                "work_authorization": {}, "skills": ["Python"],
                "education": [], "experience": [], "projects": [], "certifications": [],
            })
            (profile_paths.resume_dir(root) / "master_resume.docx").write_bytes(
                docx_bytes(RESUME_LINES)
            )
            status, payload = call(root, "GET", "/api/startup")
            self.assertEqual(status, 200)
            self.assertEqual(payload["screen"], "onboarding")
            self.assertEqual(payload["step"], "profile")
            self.assertFalse(payload["profile_ready"])

    def test_ready_profile_routes_to_main_without_blocking_on_optional_items(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir, profile=PROFILE)
            (profile_paths.resume_dir(root) / "master_resume.docx").write_bytes(
                docx_bytes(RESUME_LINES)
            )
            status, payload = call(root, "GET", "/api/startup")
            self.assertEqual(status, 200)
            self.assertEqual(payload["screen"], "main")
            self.assertEqual(payload["step"], "dashboard")
            self.assertTrue(payload["onboarding_complete"])
            ops = payload["readiness"]["operations"]
            self.assertEqual(ops["profile"]["status"], "Ready")
            self.assertEqual(ops["resume_tailoring"]["status"], "Ready")
            self.assertEqual(ops["preferences"]["status"], "Optional")
            self.assertEqual(ops["tracker"]["status"], "Missing")
            self.assertEqual(ops["answer_bank_reuse"]["status"], "Missing")

    def test_unconfirmed_review_and_invalid_profile_routing(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir, profile=PROFILE)
            upload = call(root, "POST", "/api/resume/upload",
                          upload_payload("resume.docx", docx_bytes(RESUME_LINES)))
            self.assertEqual(upload[0], 200, upload[1])
            status, payload = call(root, "GET", "/api/startup")
            self.assertEqual(payload["screen"], "onboarding")
            self.assertEqual(payload["step"], "review")

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "profile"
            (root).mkdir(parents=True)
            malformed = b"{not valid json"
            (root / "profile.json").write_bytes(malformed)
            status, payload = call(root, "GET", "/api/startup")
            self.assertEqual(status, 200)
            self.assertEqual(payload["screen"], "recovery")
            self.assertEqual(payload["profile_status"], "Invalid")
            self.assertTrue(payload["errors"])
            self.assertTrue(payload["next_steps"])
            self.assertEqual((root / "profile.json").read_bytes(), malformed)


class ResumeOnboardingTests(unittest.TestCase):
    def test_upload_validation_and_path_traversal(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir, profile=PROFILE)
            attempts = [
                ({"filename": "resume.exe", "content": base64.b64encode(b"x").decode()}, 400),
                ({"filename": "../evil.pdf", "content": base64.b64encode(b"x").decode()}, 400),
                ({"filename": "sub/dir.pdf", "content": base64.b64encode(b"x").decode()}, 400),
                ({"filename": "resume.pdf", "content": ""}, 400),
                ({"filename": "resume.pdf", "content": "not-base64!!"}, 400),
                ({"filename": "resume.pdf", "content": base64.b64encode(b"").decode()}, 400),
                ({"filename": "resume.txt", "content": base64.b64encode(b"abc").decode(),
                  "profile_root": str(Path(temp_dir) / "escape")}, 400),
            ]
            for payload, expected in attempts:
                status, response = call(root, "POST", "/api/resume/upload", payload)
                self.assertEqual(status, expected, (payload, response))
                self.assertFalse(response["ok"])
            too_big = call(root, "POST", "/api/resume/upload",
                           upload_payload("resume.txt", b"0123456789"), max_upload_bytes=5)
            self.assertEqual(too_big[0], 413)
            self.assertFalse(profile_paths.resume_dir(root).exists()
                             and any(profile_paths.resume_dir(root).iterdir()))
            self.assertFalse(Path(temp_dir, "escape").exists())

    def test_pdf_and_docx_upload_preserves_master_and_rejects_overwrite(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir, profile=PROFILE)
            raw_docx = docx_bytes(RESUME_LINES)
            status, response = call(root, "POST", "/api/resume/upload",
                                    upload_payload("resume.docx", raw_docx))
            self.assertEqual(status, 200, response)
            self.assertTrue(response["requires_review"])
            self.assertEqual(response["extracted"]["identity"]["legal_name"], "FIXTURE USER")
            master = profile_paths.resume_dir(root) / "resume.docx"
            self.assertEqual(master.read_bytes(), raw_docx)
            raw_pdf = pdf_bytes(RESUME_LINES)
            second_status, second = call(
                root, "POST", "/api/resume/upload",
                upload_payload("other.pdf", raw_pdf),
            )
            self.assertEqual(second_status, 200, second)
            self.assertTrue(second["replaced_pending"])
            self.assertFalse(master.exists())
            replaced = profile_paths.resume_dir(root) / "other.pdf"
            self.assertEqual(replaced.read_bytes(), raw_pdf)
            review_status, review = call(root, "GET", "/api/resume/review")
            self.assertEqual(review_status, 200)
            self.assertEqual(review["artifact"]["source_resume"]["filename"], "other.pdf")
            self.assertFalse(review["artifact"]["confirmed"])
            confirmed = call(root, "POST", "/api/resume/confirm", {"approve": True})
            self.assertEqual(confirmed[0], 200, confirmed)
            confirmed_bytes = replaced.read_bytes()
            third_status, third = call(
                root, "POST", "/api/resume/upload",
                upload_payload("blocked.docx", raw_docx),
            )
            self.assertEqual(third_status, 409, third)
            self.assertIn("confirmed", third["error"])
            self.assertIn("preserved", third["error"])
            self.assertEqual(replaced.read_bytes(), confirmed_bytes)
            self.assertFalse((profile_paths.resume_dir(root) / "blocked.docx").exists())

        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir, profile=PROFILE)
            raw_pdf = pdf_bytes(RESUME_LINES)
            status, response = call(root, "POST", "/api/resume/upload",
                                    upload_payload("resume.pdf", raw_pdf))
            self.assertEqual(status, 200, response)
            self.assertEqual(response["extracted"]["identity"]["legal_name"], "FIXTURE USER")
            self.assertIn("Python", response["extracted"]["skills"])
            self.assertEqual((profile_paths.resume_dir(root) / "resume.pdf").read_bytes(),
                             raw_pdf)

    def test_editable_review_and_explicit_confirmation(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            base_profile = copy.deepcopy(PROFILE)
            base_profile["work_authorization"] = {}
            root = make_root(temp_dir, profile=base_profile)
            skeleton = profile_paths.profile_json(root).read_bytes()
            raw = docx_bytes(RESUME_LINES)
            status, upload = call(root, "POST", "/api/resume/upload",
                                  upload_payload("resume.docx", raw))
            self.assertEqual(status, 200, upload)
            self.assertEqual(profile_paths.profile_json(root).read_bytes(), skeleton)

            review_status, review = call(root, "GET", "/api/resume/review")
            self.assertEqual(review_status, 200)
            self.assertTrue(review["present"])
            self.assertFalse(review["artifact"]["confirmed"])
            self.assertNotIn("master_resume", review["artifact"]["source_resume"])
            extracted = review["extracted"]
            self.assertTrue(extracted["skills"])
            edited = copy.deepcopy(extracted)
            edited["identity"]["legal_name"] = "Reviewed Fixture"
            edited["skills"] = ["Python", "CANoe"]
            edited["projects"] = []
            edited["education"] = ["B.S. Mechanical Engineering, Example University"]
            updated_status, updated = call(root, "PUT", "/api/resume/review",
                                           {"extracted": edited})
            self.assertEqual(updated_status, 200, updated)
            self.assertFalse(updated["artifact"]["confirmed"])
            self.assertEqual(updated["artifact"]["extracted"]["identity"]["legal_name"],
                             "Reviewed Fixture")
            self.assertEqual(profile_paths.profile_json(root).read_bytes(), skeleton)
            refused_status, refused = call(root, "POST", "/api/resume/confirm", {})
            self.assertEqual(refused_status, 400)
            self.assertIn("confirmation", refused["error"].lower())
            refused2 = call(root, "POST", "/api/resume/confirm", {"approve": False})
            self.assertEqual(refused2[0], 400)
            self.assertEqual(profile_paths.profile_json(root).read_bytes(), skeleton)

            confirm_status, confirmed = call(root, "POST", "/api/resume/confirm",
                                             {"approve": True})
            self.assertEqual(confirm_status, 200, confirmed)
            self.assertTrue(confirmed["confirmed"])
            stored = json.loads(profile_paths.profile_json(root).read_text(encoding="utf-8"))
            self.assertEqual(stored["identity"]["legal_name"], "Reviewed Fixture")
            self.assertEqual(stored["skills"], ["Python", "CANoe"])
            self.assertEqual(stored["projects"], [])
            self.assertEqual(stored["work_authorization"], {})
            self.assertEqual((profile_paths.resume_dir(root) / "resume.docx").read_bytes(), raw)
            # Forbidden/sensitive fields cannot be injected through the review draft.
            bad_status, bad = call(root, "PUT", "/api/resume/review",
                                   {"extracted": {"identity": {"legal_name": "X",
                                                               "ssn": "123-45-6789"}}})
            self.assertEqual(bad_status, 400)
            self.assertNotIn("123-45-6789", json.dumps(bad))


class AnswerBankUITests(unittest.TestCase):
    def test_add_edit_delete_approval_revocation_and_restricted(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir, profile=PROFILE)
            status, listing = call(root, "GET", "/api/answers")
            self.assertEqual(status, 200)
            self.assertEqual(listing["answers"], [])

            # Explicit approval state supplied by browser is ignored; new answer is needs_review.
            add_status, added = call(root, "POST", "/api/answers", {
                "question": "Willing to relocate?", "answer": "Yes",
                "approved": True, "status": "approved",
            })
            self.assertEqual(add_status, 200, added)
            entry = added["answer"]
            self.assertEqual(entry["status"], "needs_review")
            self.assertFalse(entry["approved"])
            self.assertTrue(entry["created_at"] or entry["updated_at"])
            approved = call(root, "POST", "/api/answers/approve",
                            {"question": "Willing to relocate?"})
            self.assertEqual(approved[0], 200, approved[1])
            self.assertEqual(approved[1]["answer"]["status"], "approved")
            revoked = call(root, "POST", "/api/answers/revoke",
                           {"question": "Willing to relocate?"})
            self.assertEqual(revoked[0], 200, revoked[1])
            self.assertEqual(revoked[1]["answer"]["status"], "needs_review")
            edited = call(root, "PUT", "/api/answers",
                          {"question": "Willing to relocate?", "answer": "No"})
            self.assertEqual(edited[0], 200, edited[1])
            self.assertEqual(edited[1]["answer"]["status"], "needs_review")
            self.assertEqual(edited[1]["answer"]["answer"], "No")
            call(root, "POST", "/api/answers/approve", {"question": "Willing to relocate?"})
            listed = call(root, "GET", "/api/answers")
            self.assertEqual(listed[1]["summary"]["approved_count"], 1)
            deleted = call(root, "DELETE", "/api/answers",
                           {"question": "Willing to relocate?"})
            self.assertEqual(deleted[0], 200)
            self.assertEqual(call(root, "GET", "/api/answers")[1]["answers"], [])

            restricted = call(root, "POST", "/api/answers", {
                "question": "Do you require visa sponsorship?", "answer": "No",
            })
            self.assertEqual(restricted[0], 200, restricted[1])
            self.assertEqual(restricted[1]["answer"]["status"], "restricted")
            self.assertTrue(restricted[1]["answer"]["reason"])
            approved_sensitive = call(root, "POST", "/api/answers/approve",
                                      {"question": "Do you require visa sponsorship?"})
            self.assertEqual(approved_sensitive[0], 200, approved_sensitive[1])
            self.assertEqual(approved_sensitive[1]["answer"]["status"], "approved")
            self.assertTrue(approved_sensitive[1]["answer"]["approval_fingerprint"])
            self.assertEqual(len(banks.list_answers(root=root, status="restricted")), 0)
            filtered = call(root, "GET", "/api/answers?status=approved")
            self.assertTrue(any(item["question"] == "Do you require visa sponsorship?"
                                for item in filtered[1]["answers"]))
            invalid = call(root, "POST", "/api/answers", {"question": "", "answer": "x"})
            self.assertEqual(invalid[0], 400)


class PreferencesProfileReadinessTests(unittest.TestCase):
    def test_preferences_load_save_validation_and_optional_fields(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir, profile=PROFILE)
            status, loaded = call(root, "GET", "/api/preferences")
            self.assertEqual(status, 200)
            self.assertEqual(loaded["preferences"], {})
            prefs = {
                "target_titles": ["ADAS Validation Engineer"],
                "locations": ["Detroit, MI"],
                "work_modes": ["hybrid", "remote"],
                "employment_types": ["full-time"],
                "relocation": True,
                "salary_floor": 90000,
                "exclusions": ["manager roles"],
                "notice_period": "2 weeks",
                "start_date": "2026-01-15",
                "cover_letter_tone": "direct",
            }
            saved_status, saved = call(root, "PUT", "/api/preferences", prefs)
            self.assertEqual(saved_status, 200, saved)
            self.assertEqual(saved["validation"]["status"], "Ready")
            self.assertEqual(saved["preferences"]["employment_types"], ["full-time"])
            self.assertEqual(call(root, "GET", "/api/preferences")[1]["preferences"], prefs)
            before = profile_paths.profile_json(root).read_bytes()
            invalid = call(root, "PUT", "/api/preferences",
                           {"target_titles": "not-a-list"})
            self.assertEqual(invalid[0], 400)
            self.assertTrue(invalid[1]["details"]["errors"])
            self.assertEqual(profile_paths.profile_json(root).read_bytes(), before)
            optional = call(root, "PUT", "/api/preferences", {})
            self.assertEqual(optional[0], 200)
            self.assertEqual(optional[1]["validation"]["status"], "Optional")

    def test_employment_preference_api_split_normalization_and_legacy_warning(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir, profile=PROFILE)
            payload = {
                "target_titles": ["ADAS Validation Engineer"],
                "employment_types": ["full-time", " either ", "Custom Role"],
                "employment_type_preference": "full time",
            }
            status, saved = call(root, "PUT", "/api/preferences", payload)
            self.assertEqual(status, 200, saved)
            self.assertEqual(saved["preferences"]["employment_types"],
                             ["full-time", " either ", "Custom Role"])
            self.assertEqual(saved["preferences"]["employment_type_preference"],
                             "full_time")
            self.assertTrue(any("either" in warning and "review" in warning
                                for warning in saved["validation"]["warnings"]))
            status, loaded = call(root, "GET", "/api/preferences")
            self.assertEqual(status, 200, loaded)
            self.assertEqual(loaded["preferences"]["employment_types"],
                             ["full-time", " either ", "Custom Role"])
            self.assertEqual(loaded["preferences"]["employment_type_preference"],
                             "full_time")
            self.assertTrue(any("either" in warning and "employment_types" in warning
                                for warning in loaded["validation"]["warnings"]))

            before = profile_paths.profile_json(root).read_bytes()
            status, invalid = call(root, "PUT", "/api/preferences", {
                "employment_type_preference": "bogus",
                "employment_types": ["full-time"],
            })
            self.assertEqual(status, 400)
            self.assertTrue(invalid["details"]["errors"])
            self.assertEqual(profile_paths.profile_json(root).read_bytes(), before)

            # Separate list save never changes the single-select preference and vice versa.
            prefs = copy.deepcopy(loaded["preferences"])
            prefs["employment_types"] = ["contract"]
            status, saved_list = call(root, "PUT", "/api/preferences", prefs)
            self.assertEqual(status, 200, saved_list)
            self.assertEqual(saved_list["preferences"]["employment_types"], ["contract"])
            self.assertEqual(saved_list["preferences"]["employment_type_preference"],
                             "full_time")
            prefs = copy.deepcopy(saved_list["preferences"])
            prefs["employment_type_preference"] = "either"
            status, saved_single = call(root, "PUT", "/api/preferences", prefs)
            self.assertEqual(status, 200, saved_single)
            self.assertEqual(saved_single["preferences"]["employment_type_preference"],
                             "either")
            self.assertEqual(saved_single["preferences"]["employment_types"], ["contract"])
            self.assertEqual(saved_single["validation"]["warnings"], [])

    def test_questionnaire_api_catalog_employment_type_save_clear_preserves_custom(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir, profile=PROFILE)
            seeded = preferences_service.update_preferences({
                "employment_types": ["full-time", "Custom Role", " either "],
                "employment_type_preference": "contract",
            }, root=root)
            self.assertTrue(seeded["ok"], seeded)
            status, saved = call(root, "POST", "/api/questionnaire/answers", {
                "question_id": "preferences.preferred_employment_types",
                "value": ["part_time", "contract"],
            })
            self.assertEqual(status, 200, saved)
            self.assertTrue(saved["ok"], saved)
            stored = preferences_service.load_preferences(root)
            self.assertEqual(stored["employment_types"], [
                "Custom Role", " either ", "part_time", "contract",
            ])
            self.assertEqual(stored["employment_type_preference"], "contract")

            status, cleared = call(root, "DELETE", "/api/questionnaire/answers", {
                "question_id": "preferences.preferred_employment_types",
            })
            self.assertEqual(status, 200, cleared)
            self.assertTrue(cleared["ok"], cleared)
            self.assertTrue(cleared["cleared"])
            stored = preferences_service.load_preferences(root)
            self.assertEqual(stored["employment_types"], ["Custom Role", " either "])
            self.assertEqual(stored["employment_type_preference"], "contract")
            status, loaded = call(root, "GET", "/api/preferences")
            self.assertEqual(status, 200, loaded)
            self.assertEqual(loaded["preferences"]["employment_types"],
                             ["Custom Role", " either "])
            self.assertTrue(any(
                "either" in warning.lower() and "employment_types" in warning.lower()
                for warning in loaded["validation"]["warnings"]
            ))

    def test_profile_get_save_validation_and_safe_rejection(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir, profile=PROFILE)
            status, got = call(root, "GET", "/api/profile")
            self.assertEqual(status, 200)
            self.assertTrue(got["valid"])
            updated = copy.deepcopy(PROFILE)
            updated["identity"]["legal_name"] = "Edited Fixture"
            updated["skills"] = ["Python", "CANoe", "HIL"]
            saved = call(root, "PUT", "/api/profile", updated)
            self.assertEqual(saved[0], 200, saved[1])
            self.assertEqual(saved[1]["profile"]["identity"]["legal_name"], "Edited Fixture")
            before = profile_paths.profile_json(root).read_bytes()
            forbidden = copy.deepcopy(PROFILE)
            forbidden["identity"]["ssn"] = "123-45-6789"
            bad = call(root, "PUT", "/api/profile", forbidden)
            self.assertEqual(bad[0], 400)
            self.assertNotIn("123-45-6789", json.dumps(bad))
            self.assertEqual(profile_paths.profile_json(root).read_bytes(), before)
            bad_path = call(root, "PUT", "/api/profile",
                            {"identity": {"legal_name": "X"}, "path": "C:/elsewhere"})
            self.assertEqual(bad_path[0], 400)
            self.assertEqual(bad_path[1]["code"], "paths_not_allowed")
            self.assertEqual(profile_paths.profile_json(root).read_bytes(), before)

    def test_readiness_independence_and_no_secret_or_root_leak(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir, profile=PROFILE)
            (profile_paths.resume_dir(root) / "master_resume.docx").write_bytes(
                docx_bytes(RESUME_LINES)
            )
            (root / "career" / "preferences" / "companies.md").write_text(
                "# Target Companies\n\n| # | Company |\n|---|---|\n"
                "| 1 | Fixture Motors |\n", encoding="utf-8"
            )
            secret_value = "fixture-secret-value-123"
            vault = profile_paths.vault_path(root)
            vault.parent.mkdir(parents=True, exist_ok=True)
            vault.write_text("password = " + secret_value + "\n", encoding="utf-8")

            status, readiness = call(root, "GET", "/api/readiness")
            self.assertEqual(status, 200)
            ops = readiness["readiness"]["operations"]
            self.assertEqual(ops["profile"]["status"], "Ready")
            self.assertEqual(ops["resume_tailoring"]["status"], "Ready")
            self.assertEqual(ops["job_scanning"]["status"], "Ready")
            self.assertEqual(ops["tracker"]["status"], "Missing")
            self.assertEqual(ops["preferences"]["status"], "Optional")
            self.assertEqual(ops["answer_bank_reuse"]["status"], "Missing")

            banks.add_question("Willing to relocate?", "Yes", root=root)
            ops2 = call(root, "GET", "/api/readiness")[1]["readiness"]["operations"]
            self.assertEqual(ops2["answer_bank_reuse"]["status"], "Needs review")
            banks.approve_answer("Willing to relocate?", root=root)
            ops3 = call(root, "GET", "/api/readiness")[1]["readiness"]["operations"]
            self.assertEqual(ops3["answer_bank_reuse"]["status"], "Ready")
            tracker = call(root, "POST", "/api/tracker/init", {})
            self.assertEqual(tracker[0], 200, tracker[1])
            self.assertEqual(tracker[1]["readiness"]["operations"]["tracker"]["status"], "Ready")

            for endpoint in ("/api/startup", "/api/readiness", "/api/profile",
                             "/api/resume/status", "/api/resume/review",
                             "/api/answers", "/api/preferences"):
                response = call(root, "GET", endpoint)
                text = json.dumps(response[1])
                self.assertNotIn(secret_value, text, endpoint)
                self.assertNotIn(str(root), text, endpoint)


class LocalServerSecurityTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / "profile"
        self.server = ui_server.create_server(root=self.root, port=0)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.temp.cleanup()

    def request(self, method: str, path: str, body: bytes | None = None,
                headers: dict | None = None):
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            connection.request(method, path, body=body, headers=headers or {})
            response = connection.getresponse()
            data = response.read()
            return response.status, dict(response.getheaders()), data
        finally:
            connection.close()

    def test_static_assets_headers_and_path_traversal_rejection(self):
        status, headers, body = self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn(b"Job Agent", body)
        self.assertIn("default-src 'self'", headers.get("Content-Security-Policy", ""))
        self.assertEqual(headers.get("X-Content-Type-Options"), "nosniff")
        self.assertEqual(headers.get("X-Frame-Options"), "DENY")
        self.assertNotIn("Access-Control-Allow-Origin", headers)
        js = self.request("GET", "/app.js")
        self.assertEqual(js[0], 200)
        self.assertIn(b"api/startup", js[2])
        for path in ("/../README.md", "/%2e%2e/README.md", "/../scripts/services/answers.py",
                     "/secrets/credentials.txt", "/data/backups/archive.zip", "/unknown"):
            status, _, _ = self.request("GET", path)
            self.assertEqual(status, 404, path)

    def test_cross_origin_and_body_validation(self):
        # No profile created just by hitting endpoints or rejecting cross-origin calls.
        status, headers, _ = self.request(
            "POST", "/api/onboarding/init", body=b"{}",
            headers={"Content-Type": "application/json",
                     "Origin": "https://evil.example"},
        )
        self.assertEqual(status, 403)
        self.assertFalse(self.root.exists())
        status, _, _ = self.request(
            "POST", "/api/onboarding/init", body=b"{}",
            headers={"Content-Type": "application/json", "Sec-Fetch-Site": "cross-site"},
        )
        self.assertEqual(status, 403)
        self.assertFalse(self.root.exists())
        origin = f"http://127.0.0.1:{self.port}"
        status, _, body = self.request(
            "POST", "/api/onboarding/init", body=b"{}",
            headers={"Content-Type": "application/json", "Origin": origin},
        )
        self.assertEqual(status, 200, body)
        self.assertTrue((self.root / "profile.json").is_file())
        bad_json = self.request("POST", "/api/answers", body=b"{bad",
                                headers={"Content-Type": "application/json", "Origin": origin})
        self.assertEqual(bad_json[0], 400)
        bad_type = self.request("POST", "/api/answers", body=b"{}",
                                headers={"Content-Type": "text/plain", "Origin": origin})
        self.assertEqual(bad_type[0], 415)
        options = self.request("OPTIONS", "/api/answers")
        self.assertEqual(options[0], 405)
        self.assertNotIn("Access-Control-Allow-Origin", options[1])
        # Body size limit enforced before parsing.
        self.server.max_body_bytes = 4
        too_big = self.request("POST", "/api/answers", body=b'{"a":"123456"}',
                               headers={"Content-Type": "application/json", "Origin": origin})
        self.assertEqual(too_big[0], 413)

    def test_http_api_flow_and_origin_scoping(self):
        origin = f"http://127.0.0.1:{self.port}"
        headers = {"Content-Type": "application/json", "Origin": origin}
        status, _, body = self.request("POST", "/api/onboarding/init", body=b"{}",
                                       headers=headers)
        self.assertEqual(status, 200, body)
        status, _, body = self.request(
            "POST", "/api/answers", body=json.dumps({
                "question": "Willing to relocate?", "answer": "Yes"
            }).encode("utf-8"), headers=headers,
        )
        self.assertEqual(status, 200, body)
        self.assertEqual(json.loads(body)["answer"]["status"], "needs_review")
        status, _, body = self.request("GET", "/api/answers")
        self.assertEqual(status, 200)
        self.assertEqual(len(json.loads(body)["answers"]), 1)
        self.assertNotIn("Access-Control-Allow-Origin", dict(self.request("GET", "/api/startup")[1]))


class ServerStartupIsolationTests(unittest.TestCase):
    def test_server_subprocess_uses_profile_env_and_never_initializes_on_startup(self):
        default_profile_existed = (ROOT / "my_profile").exists()
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir) / "ui-profile"
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
            env = {**os.environ, "JOB_AGENT_PROFILE_DIR": str(root),
                   "PYTHONDONTWRITEBYTECODE": "1"}
            process = subprocess.Popen(
                [sys.executable, "-B", str(ROOT / "scripts" / "runtime" / "ui_server.py"),
                 "--port", str(port), "--no-browser"],
                cwd=ROOT, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            try:
                deadline = time.time() + 10
                ready = False
                while time.time() < deadline:
                    if process.poll() is not None:
                        break
                    try:
                        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=1)
                        connection.request("GET", "/api/health")
                        response = connection.getresponse()
                        response.read()
                        connection.close()
                        if response.status == 200:
                            ready = True
                            break
                    except OSError:
                        time.sleep(0.1)
                self.assertTrue(ready, "local UI server did not start")
                self.assertFalse(root.exists())
                connection = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                connection.request("GET", "/api/startup")
                response = connection.getresponse()
                payload = json.loads(response.read())
                connection.close()
                self.assertEqual(response.status, 200)
                self.assertEqual(payload["screen"], "onboarding")
                self.assertEqual(payload["step"], "welcome")
                self.assertFalse(root.exists())
                self.assertEqual((ROOT / "my_profile").exists(), default_profile_existed)
            finally:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
                if process.stdout:
                    process.stdout.close()
                if process.stderr:
                    process.stderr.close()


if __name__ == "__main__":
    unittest.main()
