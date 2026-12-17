"""Phase 9.7 comprehensive privacy remediation regression tests (synthetic data only).

No test reads the real profile, legacy data, or backup archives. Paths are assembled at runtime
from neutral parts so the repository itself never contains a literal user path.
"""
from __future__ import annotations

import contextlib
import copy
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.request
from datetime import date
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
for _sub in ("scripts", "scripts/runtime", "scripts/scan", "scripts/tailoring"):
    _path = str(ROOT / _sub)
    if _path not in sys.path:
        sys.path.insert(0, _path)

import cli_privacy  # noqa: E402
import profile_paths  # noqa: E402
import ui_server  # noqa: E402
from services import (  # noqa: E402
    privacy,
    profile_service,
    tracker_service,
    ui_api_service as ui,
    workflow_service as wf,
)

TODAY = date.today()


def _posix_user(*parts: str) -> str:
    return "/" + "Users" + "/" + "/".join(parts)


def _posix(root: str, *parts: str) -> str:
    return "/" + root + "/" + "/".join(parts)


def _win(*parts: str) -> str:
    return "C:" + chr(92) + chr(92).join(parts)


def _win_relative(*parts: str) -> str:
    return chr(92) + chr(92).join(parts)


def _unc(*parts: str) -> str:
    return (chr(92) * 2) + chr(92).join(parts)


def _forward_unc(*parts: str) -> str:
    return "//" + "/".join(parts)


def _file_url_local_posix(*parts: str) -> str:
    return "file://" + _posix_user(*parts)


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

COMPANIES_FIXTURE = (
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


def make_root(temp_dir: str, *, tracker: bool = True) -> Path:
    root = Path(temp_dir) / "profile"
    profile_service.initialize_profile(root)
    saved = profile_service.save_profile(copy.deepcopy(STRONG_PROFILE), root)
    assert saved["ok"], saved
    (root / "career" / "preferences" / "companies.md").write_text(
        COMPANIES_FIXTURE, encoding="utf-8"
    )
    if tracker:
        tracker_service.initialize_tracker(root)
    (profile_paths.resume_dir(root) / "tailoring-base.json").write_text(
        json.dumps(TAILORING_BASE), encoding="utf-8"
    )
    return root


def posting(title="ADAS Validation Engineer", company="Fixture Motors",
            posted=TODAY.isoformat(), url="https://example.com/job/1",
            job_id="J1", jd_text=STRONG_JD, location="Detroit, MI", **extra) -> dict:
    item = {
        "title": title, "company": company, "location": location,
        "posted": posted, "url": url, "job_id": job_id,
        "source": "fixture-scanner", "jd_text": jd_text,
    }
    item.update(extra)
    return item


def fake_builder(folder, root):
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


def select_and_configure(root: Path, key: str) -> Path:
    selected = wf.select_opportunity(root, key)
    assert selected["ok"], selected
    folder = Path(selected["folder"])
    (folder / "tailoring.json").write_text(json.dumps(TAILORING_CONFIG), encoding="utf-8")
    return folder


def prepare_submission(root: Path, key: str) -> None:
    folder = select_and_configure(root, key)
    assert folder.is_dir()
    assert wf.prepare_resume(root, key, builder=fake_builder)["ok"]
    assert wf.approve_resume(root, key, approve=True)["ok"]
    assert wf.mark_questions_reviewed(root, key, confirm=True)["ok"]
    assert wf.approve_submission(root, key, approve=True)["ok"]


def ready_submitted(temp_dir: str, *, tracker: bool = False):
    root = make_root(temp_dir, tracker=tracker)
    discovered = wf.discover_jobs(root, [posting()], today=TODAY)
    assert discovered["ok"], discovered
    key = discovered["opportunities"][0]["workflow_key"]
    prepare_submission(root, key)
    recorded = wf.record_submission(root, key, confirm=True)
    assert recorded["ok"], recorded
    folder = Path(wf.inspect_opportunity(root, key)["folder"])
    return root, key, folder


def run_cli(script: str, *args: str, env: dict):
    return subprocess.run(
        [sys.executable, "-B", str(ROOT / "scripts" / "runtime" / script), *args],
        cwd=ROOT, env=env, capture_output=True, text=True, encoding="utf-8",
        errors="replace", check=False, timeout=120,
    )


def assert_redacted(test: unittest.TestCase, output: str, fragments) -> None:
    for fragment in fragments:
        test.assertNotIn(fragment, output, f"fragment leaked: {fragment!r} in {output!r}")
    test.assertEqual(privacy.redact_text(output), output, "redaction must be idempotent")


class F1F2PathScannerTests(unittest.TestCase):
    def test_f1_dotted_components_do_not_leak_suffixes(self):
        cases = [
            (_posix_user("alice", "Dr. Smith", "secret.pdf") + " permission denied",
             "[local path] permission denied",
             ("alice", "Dr. Smith", "secret.pdf")),
            (_posix_user("alice", "v1.2 draft", "report v1.2 final.pdf"),
             "[local path]",
             ("alice", "v1.2", "draft", "final.pdf")),
            (_posix_user("alice", "My Documents", "v1.2 draft", "secret.pdf")
             + " permission denied",
             "[local path] permission denied",
             ("alice", "My Documents", "v1.2", "draft", "secret.pdf")),
            (_posix_user("alice", "My Documents", "report v1.2 final.pdf")
             + " permission denied",
             "[local path] permission denied",
             ("alice", "v1.2", "final.pdf")),
            (_win("Users", "alice", "Dr. Smith", "secret.pdf") + " permission denied",
             "[local path] permission denied",
             ("alice", "Dr. Smith", "secret.pdf")),
            (_win("Users", "alice", "My Projects", "v1.2", "secret.pdf"),
             "[local path]",
             ("alice", "v1.2", "secret.pdf")),
            ("file://" + _posix_user("alice", "Dr. Smith", "secret.pdf")
             + " permission denied",
             "file:///[local path] permission denied",
             ("alice", "Dr. Smith", "secret.pdf")),
        ]
        for raw, expected, fragments in cases:
            with self.subTest(raw=raw):
                output = privacy.redact_text(raw)
                self.assertEqual(output, expected)
                for fragment in fragments:
                    self.assertNotIn(fragment, output)
                self.assertEqual(privacy.redact_text(output), output)

    def test_f2_special_characters_inside_paths(self):
        segment_cases = [
            ("Research & Development", "secret.pdf"),
            ("R&D", "secret.pdf"),
            ("foo=bar", "secret.pdf"),
            ("Ticket #123", "secret.pdf"),
            ("What? folder", "secret.pdf"),
        ]
        for segment, filename in segment_cases:
            variants = [
                (_posix_user("alice", segment, filename) + " permission denied",
                 "[local path] permission denied",
                 ("alice", segment, filename)),
                (_win("Users", "alice", segment, filename) + " permission denied",
                 "[local path] permission denied",
                 ("alice", segment, filename)),
                (_unc("server", "share", segment, filename) + " permission denied",
                 "[local path] permission denied",
                 ("server", "share", segment, filename)),
                ("file://" + _posix_user("alice", segment, filename)
                 + " permission denied",
                 "file:///[local path] permission denied",
                 ("alice", segment, filename)),
            ]
            for raw, expected, fragments in variants:
                with self.subTest(raw=raw):
                    output = privacy.redact_text(raw)
                    self.assertEqual(output, expected)
                    for fragment in fragments:
                        self.assertNotIn(fragment, output)
                    self.assertEqual(privacy.redact_text(output), output)

        # Existing query/fragment syntax remains redacted after valid special-character paths.
        path = _posix_user("alice", "My Documents", "board.txt")
        self.assertEqual(privacy.redact_text(f"{path}?token=abc&job=7"),
                         "[local path]?token=[REDACTED]&job=7")
        self.assertEqual(privacy.redact_text(f"{path}#section failed"),
                         "[local path]#section failed")


class F3F4F5NetworkPathsTests(unittest.TestCase):
    def test_f3_f4_f5_unc_and_remote_file_paths(self):
        cases = [
            (_unc("server", "My Share", "Users", "alice", "file.txt")
             + " permission denied",
             "[local path] permission denied",
             ("server", "My Share", "alice", "file.txt")),
            ('"' + _unc("server", "My Share", "Users", "alice", "file.txt") + '" failed',
             '"[local path]" failed',
             ("server", "My Share", "alice", "file.txt")),
            (_unc("fileserver", "HR-Share"),
             "[local path]",
             ("fileserver", "HR-Share")),
            (_unc("fileserver", "HR-Share") + " permission denied",
             "[local path]",
             ("fileserver", "HR-Share")),
            (_forward_unc("server", "share", "Users", "alice", "file.txt")
             + " permission denied",
             "[local path] permission denied",
             ("server", "share", "alice", "file.txt")),
            (_forward_unc("server", "My Share", "Users", "alice", "file.txt")
             + " permission denied",
             "[local path] permission denied",
             ("server", "My Share", "alice", "file.txt")),
            ("file://server/My%20Share/private/file.txt permission denied",
             "file://[remote]/[local path] permission denied",
             ("server", "My%20Share", "private", "file.txt")),
            ("file://fileserver",
             "file://[remote]",
             ("fileserver",)),
        ]
        for raw, expected, fragments in cases:
            with self.subTest(raw=raw):
                output = privacy.redact_text(raw)
                self.assertEqual(output, expected)
                for fragment in fragments:
                    self.assertNotIn(fragment, output)
                self.assertEqual(privacy.redact_text(output), output)


class F6F7F10F11PathFormsTests(unittest.TestCase):
    def test_f6_case_variant_and_unlisted_posix_roots(self):
        cases = [
            _posix("users", "alice", "secret.txt"),
            _posix("USERS", "alice", "secret.txt"),
            _posix("HOME", "alice", "secret.txt"),
            _posix("Home", "alice", "secret.txt"),
            _posix("app", "my_profile", "runtime", "workflow.json"),
        ]
        for path in cases:
            with self.subTest(path=path):
                output = privacy.redact_text(path + " permission denied")
                self.assertEqual(output, "[local path] permission denied")
                self.assertEqual(privacy.redact_text(output), output)

        # Root-aware redaction handles a relative/custom profile root.
        output = privacy.redact_text(
            "failed at profile/runtime/workflow.json permission denied",
            root="profile",
        )
        self.assertEqual(output, "failed at [local path] permission denied")
        # Without root, a relative non-absolute path is ordinary prose.
        self.assertEqual(
            privacy.redact_text("failed at profile/runtime/workflow.json permission denied"),
            "failed at profile/runtime/workflow.json permission denied",
        )
        custom_root = _posix("custom-root", "My Profile.v1")
        output = privacy.redact_text(
            f"failed at {custom_root}/runtime/workflow.json permission denied",
            root=custom_root,
        )
        self.assertEqual(output, "failed at [local path] permission denied")
        self.assertNotIn("My Profile", output)

    def test_f7_windows_root_relative_and_drive_paths(self):
        rel = _win_relative("Users", "alice", "Documents", "resume.pdf")
        for raw, expected in (
            (rel + " permission denied", "[local path] permission denied"),
            ('"' + rel + '" permission denied', '"[local path]" permission denied'),
            (_win("Users", "alice", "My Documents", "resume.pdf") + " permission denied",
             "[local path] permission denied"),
        ):
            with self.subTest(raw=raw):
                output = privacy.redact_text(raw)
                self.assertEqual(output, expected)
                for fragment in ("alice", "Documents", "resume.pdf", "My Documents"):
                    self.assertNotIn(fragment, output)
                self.assertEqual(privacy.redact_text(output), output)

    def test_f10_prose_and_remote_https_preserved(self):
        for prose in (
            "see /data directory for details",
            "My Documents failed and copied to My App, permission denied",
            "https://example.com/docs/readme.html?job=7",
        ):
            with self.subTest(prose=prose):
                self.assertEqual(privacy.redact_text(prose), prose)
        # Ordinary remote HTTPS paths stay intact while sensitive query values are redacted.
        remote = "https://example.com" + _posix_user("alice", "file.txt")
        output = privacy.redact_text(remote + "?token=secret&job=7")
        self.assertEqual(output, remote + "?token=[REDACTED]&job=7")
        self.assertNotIn("secret", output)

    def test_f11_extended_windows_and_file_url_variants(self):
        extended = (chr(92) * 2) + "?" + chr(92) + _win("Users", "alice", "secret.pdf")
        extended_unc = ((chr(92) * 2) + "?" + chr(92) + "UNC" + chr(92)
                        + chr(92).join(("server", "share", "Users", "alice", "file.txt")))
        win_url_path = _win("Program Files", "My App", "out.txt").replace(chr(92), "/")
        cases = [
            (extended + " permission denied", "[local path] permission denied",
             ("alice", "secret.pdf", "?", "C:")),
            (extended_unc + " permission denied", "[local path] permission denied",
             ("server", "share", "alice", "file.txt", "?")),
            ("file:///" + win_url_path + " permission denied",
             "file:///[local path] permission denied",
             ("Program Files", "My App", "out.txt", "C:")),
            ("file://localhost" + _posix_user("alice", "My Documents", "board.txt")
             + " permission denied",
             "file:///[local path] permission denied",
             ("alice", "board.txt")),
            ("file://" + _posix_user("alice", "My%20Documents", "secret.pdf")
             + " permission denied",
             "file:///[local path] permission denied",
             ("alice", "My%20Documents", "secret.pdf")),
        ]
        for raw, expected, fragments in cases:
            with self.subTest(raw=raw):
                output = privacy.redact_text(raw)
                self.assertEqual(output, expected)
                for fragment in fragments:
                    self.assertNotIn(fragment, output)
                self.assertEqual(privacy.redact_text(output), output)


class F8F9UriTests(unittest.TestCase):
    def test_f8_non_http_uri_schemes_redact_local_paths(self):
        local = _posix_user("alice", "secret.pdf")
        cases = [
            ("vscode://file" + local + " permission denied",
             "vscode://file/[local path] permission denied", "alice"),
            ("s3://my-bucket" + local + " permission denied",
             "s3://my-bucket/[local path] permission denied", "secret.pdf"),
            ("ftp://host" + local + " permission denied",
             "ftp://host/[local path] permission denied", "secret.pdf"),
        ]
        for raw, expected, fragment in cases:
            with self.subTest(raw=raw):
                output = privacy.redact_text(raw)
                self.assertEqual(output, expected)
                self.assertNotIn(fragment, output)
                self.assertEqual(privacy.redact_text(output), output)

    def test_f9_https_query_and_fragment_local_paths_redacted(self):
        local = _posix_user("alice", "My Documents", "a.pdf")
        cases = [
            (f"https://example.com/download?file={local}",
             "https://example.com/download?file=[local path]",
             ("alice", "My Documents", "a.pdf")),
            (f"https://example.com/download?file={local}&job=7",
             "https://example.com/download?file=[local path]&job=7",
             ("alice", "My Documents", "a.pdf")),
            (f"GET https://example.com/download?token=abc&next={local} failed",
             "GET https://example.com/download?token=[REDACTED]&next=[local path] failed",
             ("alice", "token=abc", "My Documents", "a.pdf")),
            (f"https://example.com/docs#file={local}",
             "https://example.com/docs#file=[local path]",
             ("alice", "My Documents", "a.pdf")),
            (f"https://example.com/dl?file={_win('Users', 'alice', 'My Documents', 'a.pdf')}",
             "https://example.com/dl?file=[local path]",
             ("alice", "My Documents", "a.pdf")),
        ]
        for raw, expected, fragments in cases:
            with self.subTest(raw=raw):
                output = privacy.redact_text(raw)
                self.assertEqual(output, expected)
                for fragment in fragments:
                    self.assertNotIn(fragment, output)
                self.assertEqual(privacy.redact_text(output), output)
        # Unrelated query parameters and delimiters are preserved.
        out = privacy.redact_text(f"https://example.com/download?file={local}&job=7&x=2")
        self.assertIn("&job=7&x=2", out)


class F13F14ServicePersistenceTests(unittest.TestCase):
    def test_f13_identifiers_safe_stable_and_collision_free(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir, tracker=False)
            # Existing legitimate records keep the same stable key.
            normal = wf.discover_jobs(root, [posting()], today=TODAY)
            self.assertTrue(normal["ok"], normal)
            normal_key = normal["opportunities"][0]["workflow_key"]
            self.assertEqual(normal_key,
                             "fixture-motors-adas-validation-engineer-e1d33773")

        path1 = _posix_user("alice", "My Documents", "secret.pdf")
        path2 = _posix_user("alice", "My Documents", "other.pdf")
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir, tracker=False)
            found = wf.discover_jobs(root, [
                posting(title="ADAS Validation Engineer " + path1,
                        url="https://example.com/job/1", job_id="J1"),
                posting(title="ADAS Validation Engineer " + path2,
                        url="https://example.com/job/2", job_id="J2"),
            ], today=TODAY)
            self.assertTrue(found["ok"], found)
            self.assertEqual(len(found["opportunities"]), 2, found)
            keys = [item["workflow_key"] for item in found["opportunities"]]
            self.assertEqual(len(set(keys)), 2)
            for key in keys:
                for fragment in ("alice", "my-docum", "secret", "other"):
                    self.assertNotIn(fragment, key)
                self.assertRegex(key, r"^[a-z0-9-]+-[0-9a-f]{8}$")
                entry = wf.load_workflow_state(root)["opportunities"][key]
                self.assertEqual(entry["key"], key)
                # Legacy key collision with a distinct sanitized title is avoided even when
                # only case differs in the hidden path.
            state_text = profile_paths.workflow_path(root).read_text(encoding="utf-8")
            self.assertNotIn("users-alice", state_text)

            folders = []
            for key in keys:
                selected = wf.select_opportunity(root, key)
                self.assertTrue(selected["ok"], selected)
                folder = Path(selected["folder"])
                folders.append(folder.name)
                for fragment in ("alice", "secret", "other", "My_Documents"):
                    self.assertNotIn(fragment, folder.name)
            self.assertEqual(len(set(folders)), 2)

        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir, tracker=False)
            # Different raw path casing normalizes to the same safe placeholder but not same key.
            found = wf.discover_jobs(root, [
                posting(title="ADAS Validation Engineer " + _posix_user(
                    "alice", "My Documents", "secret.pdf"),
                    url="https://example.com/job/1", job_id="J1"),
                posting(title="ADAS Validation Engineer " + _posix_user(
                    "ALICE", "MY DOCUMENTS", "SECRET.PDF"),
                    url="https://example.com/job/2", job_id="J2"),
            ], today=TODAY)
            self.assertTrue(found["ok"], found)
            keys = [item["workflow_key"] for item in found["opportunities"]]
            self.assertEqual(len(keys), 2)
            self.assertEqual(len(set(keys)), 2)

    def test_f13_legacy_path_derived_key_is_migrated_without_leaking(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir, tracker=False)
            path = _posix_user("alice", "My Documents", "secret.pdf")
            found = wf.discover_jobs(
                root, [posting(title="ADAS Validation Engineer " + path)], today=TODAY
            )
            key = found["opportunities"][0]["workflow_key"]
            state = wf.load_workflow_state(root)
            entry = state["opportunities"][key]
            old_key = wf._legacy_opportunity_key(entry["job"])
            self.assertIn("users-alice", old_key)
            state["opportunities"] = {old_key: entry}
            state["order"] = [old_key]
            entry["key"] = old_key
            entry["job"]["key"] = old_key
            if isinstance(entry.get("match"), dict):
                entry["match"]["workflow_key"] = old_key
            profile_paths.workflow_path(root).write_text(
                json.dumps(state), encoding="utf-8"
            )
            loaded = wf.load_workflow_state(root)
            self.assertNotIn(old_key, loaded["opportunities"])
            self.assertNotIn(old_key, loaded["order"])
            self.assertEqual(len(loaded["order"]), 1)
            new_key = loaded["order"][0]
            self.assertNotIn("users-alice", new_key)
            migrated = loaded["opportunities"][new_key]
            self.assertEqual(migrated["key"], new_key)
            self.assertEqual(migrated["job"]["key"], new_key)
            self.assertEqual(migrated["match"]["workflow_key"], new_key)

    def test_f14_legacy_tracker_errors_sanitized_on_load_save_return_and_api(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root, key, _folder = ready_submitted(temp_dir, tracker=False)
            raw_error = (
                "PermissionError: [Errno 13] Permission denied: "
                f"'{_posix_user('alice', 'My Documents', 'tracker.xlsx')}'; "
                "token=TRACKER_SECRET"
            )
            state = wf.load_workflow_state(root)
            state["opportunities"][key]["submission"]["tracker_recorded"] = True
            state["opportunities"][key]["submission"]["tracker_error"] = raw_error
            # Simulate a legacy workflow.json written by an earlier version.
            profile_paths.workflow_path(root).write_text(json.dumps(state), encoding="utf-8")

            loaded = wf.load_workflow_state(root)
            loaded_error = loaded["opportunities"][key]["submission"]["tracker_error"]
            self.assertNotIn("alice", loaded_error)
            self.assertNotIn("tracker.xlsx", loaded_error)
            self.assertNotIn("TRACKER_SECRET", loaded_error)
            self.assertIn("[local path]", loaded_error)
            self.assertIn("[REDACTED]", loaded_error)

            recorded = wf.record_submission(root, key, confirm=True)
            self.assertTrue(recorded.get("ok"), recorded)
            self.assertIsInstance(recorded.get("tracker_warning"), str)
            response_text = json.dumps(recorded, ensure_ascii=False)
            persisted = profile_paths.workflow_path(root).read_text(encoding="utf-8")
            for text in (response_text, persisted):
                for fragment in ("alice", "My Documents", "tracker.xlsx", "TRACKER_SECRET"):
                    self.assertNotIn(fragment, text)
                self.assertIn("[local path]", text)
                self.assertIn("[REDACTED]", text)
            loaded_again = wf.load_workflow_state(root)
            self.assertNotIn("alice", loaded_again["opportunities"][key]["submission"]
                             ["tracker_error"])

            # save_workflow_state also sanitizes a raw value supplied in memory.
            state = wf.load_workflow_state(root)
            state["opportunities"][key]["submission"]["tracker_error"] = raw_error
            wf.save_workflow_state(state, root)
            saved = profile_paths.workflow_path(root).read_text(encoding="utf-8")
            for fragment in ("alice", "tracker.xlsx", "TRACKER_SECRET"):
                self.assertNotIn(fragment, saved)

            status, api_response = ui.dispatch(
                "POST", f"/api/opportunities/{key}/submission/record",
                {"confirm": True}, root=root,
            )
            self.assertEqual(status, 200, api_response)
            api_text = json.dumps(api_response, ensure_ascii=False)
            for fragment in ("alice", "My Documents", "tracker.xlsx", "TRACKER_SECRET"):
                self.assertNotIn(fragment, api_text)
            self.assertEqual(
                privacy.redact_sensitive({
                    "work_authorization": {"status": "US citizen"},
                    "errors": [{"message": raw_error}],
                }, root=root)["work_authorization"],
                {"status": "US citizen"},
            )


class ApiServerCliTests(unittest.TestCase):
    def test_api_nested_responses_and_errors_are_redacted_with_root(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir, tracker=False)
            (root / "career" / "preferences" / "companies.md").write_text(
                "# Target Companies\n\n"
                "| # | Company | Sector | Careers URL | ATS |\n"
                "|---|---|---|---|---|\n"
                "| 1 | Lucid Motors | Automotive | https://example.com | Greenhouse |\n",
                encoding="utf-8",
            )
            secret = "API_SECRET_TOKEN_97"
            failing_path = _posix_user("alice", "My Documents", "board.txt")

            def failing_fetcher(spec, diagnostics=None):
                raise RuntimeError(
                    f"failed at {failing_path}?token={secret} permission denied; "
                    f"profile={root}\\runtime\\workflow.json"
                )

            status, response = ui.dispatch(
                "POST", "/api/discovery/run", {}, root=root,
                scan_fetcher=failing_fetcher,
            )
            self.assertEqual(status, 200, response)
            text = json.dumps(response, ensure_ascii=False)
            for fragment in ("alice", "My Documents", "board.txt", secret, str(root)):
                self.assertNotIn(fragment, text)
            self.assertIn("[local path]", text)

            # Sensitive title is redacted in returned job fields and never enters workflow_key.
            path = _posix_user("alice", "My Documents", "secret.pdf")
            found = wf.discover_jobs(
                root, [posting(company="Lucid Motors",
                               title="ADAS Validation Engineer " + path)], today=TODAY
            )
            key = found["opportunities"][0]["workflow_key"]
            self.assertNotIn("alice", key)
            detail_status, detail = ui.dispatch(
                "GET", f"/api/opportunities/{key}", root=root
            )
            self.assertEqual(detail_status, 200, detail)
            detail_text = json.dumps(detail, ensure_ascii=False)
            for fragment in ("alice", "My Documents", "secret.pdf"):
                self.assertNotIn(fragment, detail_text)
            self.assertIn("[local path]", detail_text)

    def test_server_http_json_redacts_legacy_tracker_error(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root, key, _folder = ready_submitted(temp_dir, tracker=False)
            raw_error = (
                f"PermissionError '{_posix_user('alice', 'My Documents', 'tracker.xlsx')}' "
                "token=SERVER_SECRET_97"
            )
            state = json.loads(profile_paths.workflow_path(root).read_text(encoding="utf-8"))
            state["opportunities"][key]["submission"]["tracker_recorded"] = True
            state["opportunities"][key]["submission"]["tracker_error"] = raw_error
            profile_paths.workflow_path(root).write_text(json.dumps(state), encoding="utf-8")
            server = ui_server.create_server(root=root, port=0)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                port = server.server_address[1]
                request = urllib.request.Request(
                    f"http://127.0.0.1:{port}/api/opportunities/{key}/submission/record",
                    data=json.dumps({"confirm": True}).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(request, timeout=10) as response:
                    body = response.read().decode("utf-8")
                    self.assertEqual(response.status, 200, body)
                for fragment in ("alice", "My Documents", "tracker.xlsx", "SERVER_SECRET_97"):
                    self.assertNotIn(fragment, body)
                self.assertIn("[local path]", body)
                self.assertIn("[REDACTED]", body)
                persisted = profile_paths.workflow_path(root).read_text(encoding="utf-8")
                for fragment in ("alice", "tracker.xlsx", "SERVER_SECRET_97"):
                    self.assertNotIn(fragment, persisted)
            finally:
                server.shutdown()
                server.server_close()
                thread.join(timeout=5)

    def test_cli_outputs_parser_errors_exceptions_and_integration(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir, tracker=True)
            marker = _posix_user("alice", "My Documents", "secret.pdf")
            postings_path = Path(temp_dir) / "postings.json"
            postings_path.write_text(json.dumps([
                posting(
                    title="ADAS Validation Engineer " + marker,
                    url="https://example.com/job/1?token=CLI_TOKEN_97&job=7",
                    jd_text=STRONG_JD + "\nContact: " + marker + " token=JD_TOKEN_97",
                )
            ]), encoding="utf-8")
            env = {
                **os.environ,
                profile_paths.ENV_VAR: str(root),
                "PYTHONDONTWRITEBYTECODE": "1",
            }
            discovered = run_cli(
                "workflow.py", "discover", "--postings", str(postings_path),
                "--today", TODAY.isoformat(), env=env,
            )
            self.assertEqual(discovered.returncode, 0, discovered.stderr)
            combined = discovered.stdout + discovered.stderr
            for fragment in ("alice", "My Documents", "secret.pdf", "CLI_TOKEN_97",
                             "JD_TOKEN_97", str(root)):
                self.assertNotIn(fragment, combined)
            payload = json.loads(discovered.stdout)
            key = payload["opportunities"][0]["workflow_key"]
            self.assertNotIn("alice", key)
            self.assertIn("ADAS Validation Engineer [local path]", discovered.stdout)

            # End-to-end select/review/inspect and text/JSON adapters stay redacted.
            selected = run_cli("workflow.py", "select", key, env=env)
            self.assertEqual(selected.returncode, 0, selected.stderr)
            selected_payload = json.loads(selected.stdout)
            self.assertEqual(selected_payload["folder"], "[local path]")
            folder = Path(
                wf.inspect_opportunity(root, key)["folder"]
            )
            for argv in (
                ("workflow.py", "review", "--text"),
                ("workflow.py", "review"),
                ("workflow.py", "inspect", key),
                ("workflow.py", "submission-review", key),
                ("match_job.py", "rank", "--job-folder", str(folder), "--text"),
                ("match_job.py", "rank", "--job-folder", str(folder)),
                ("onboarding.py", "status", "--text"),
                ("onboarding.py", "status"),
            ):
                completed = run_cli(*argv, env=env)
                self.assertEqual(completed.returncode, 0,
                                 f"{argv}: {completed.stderr}")
                text = completed.stdout + completed.stderr
                for fragment in ("alice", "My Documents", "secret.pdf",
                                 "CLI_TOKEN_97", str(root)):
                    self.assertNotIn(fragment, text, f"{argv}: {text}")

            # Missing-file errors and parser failures are redacted and preserve exit codes.
            missing_path = _posix_user("alice", "My Documents", "missing.json")
            error_cases = [
                (("workflow.py", "discover", "--postings", missing_path), 1,
                 "FileNotFoundError"),
                (("workflow.py", "attach-jd", key, "--jd", missing_path), 1,
                 "could not read JD"),
                (("match_job.py", "analyze", "--jd", missing_path), 1, "FileNotFoundError"),
                (("match_job.py", "rank", "--jobs-json", missing_path), 1,
                 "FileNotFoundError"),
                (("onboarding.py", "resume", missing_path), 1, "resume file not found"),
            ]
            for argv, expected_code, needle in error_cases:
                completed = run_cli(*argv, env=env)
                combined = completed.stdout + completed.stderr
                self.assertEqual(completed.returncode, expected_code,
                                 f"{argv}: {combined}")
                self.assertIn(needle, combined, f"{argv}: {combined}")
                for fragment in ("alice", "My Documents", "missing.json", str(ROOT)):
                    self.assertNotIn(fragment, combined, f"{argv}: {combined}")
                self.assertIn("[local path]", combined, f"{argv}: {combined}")

            parser_cases = [
                ("workflow.py", "inspect", key, "extra", "--bogus", marker),
                ("match_job.py", "rank", "--bogus", marker),
                ("onboarding.py", "status", "--bogus", marker),
            ]
            for argv in parser_cases:
                completed = run_cli(*argv, env=env)
                combined = completed.stdout + completed.stderr
                self.assertEqual(completed.returncode, 2, f"{argv}: {combined}")
                for fragment in ("alice", "My Documents", "secret.pdf", str(ROOT)):
                    self.assertNotIn(fragment, combined, f"{argv}: {combined}")
                self.assertIn("unrecognized arguments", combined)
                self.assertIn("[local path]", combined)

            # match_job rank on a missing synthetic folder fails safely as incomplete output.
            missing_folder = _posix_user("alice", "My Documents", "missing-folder")
            completed = run_cli("match_job.py", "rank", "--job-folder",
                                missing_folder, env=env)
            combined = completed.stdout + completed.stderr
            self.assertEqual(completed.returncode, 0, combined)
            for fragment in ("alice", "My Documents", "missing-folder"):
                self.assertNotIn(fragment, combined)
            self.assertIn("[local path]", completed.stdout)

    def test_cli_runner_startup_and_shutdown_errors_are_redacted(self):
        leaked = _posix_user("alice", "My Documents", "secret.pdf")

        def raising_main():
            raise RuntimeError(f"boom at {leaked} token=RUNNER_SECRET_97")

        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = cli_privacy.run_safely(raising_main)
        self.assertEqual(code, 1)
        combined = stdout.getvalue() + stderr.getvalue()
        for fragment in ("alice", "My Documents", "secret.pdf", "RUNNER_SECRET_97"):
            self.assertNotIn(fragment, combined)
        self.assertIn("Traceback", combined)
        self.assertIn("[local path]", combined)

        def interrupted_main():
            raise KeyboardInterrupt

        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = cli_privacy.run_safely(interrupted_main)
        self.assertEqual(code, 130)
        self.assertNotIn("alice", stdout.getvalue() + stderr.getvalue())

        # Simulated UI startup failure containing a sensitive path is redacted.
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir, tracker=False)
            with mock.patch.object(
                ui_server, "create_server",
                side_effect=OSError(f"could not bind at {leaked} token=STARTUP_SECRET_97"),
            ), mock.patch.dict(os.environ, {profile_paths.ENV_VAR: str(root)}), \
                    mock.patch.object(sys, "argv", ["ui_server.py"]):
                stdout, stderr = io.StringIO(), io.StringIO()
                with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
                    code = cli_privacy.run_safely(ui_server.main)
            self.assertEqual(code, 1)
            combined = stdout.getvalue() + stderr.getvalue()
            for fragment in ("alice", "My Documents", "secret.pdf", "STARTUP_SECRET_97"):
                self.assertNotIn(fragment, combined)
            self.assertIn("Could not start Job Agent UI", combined)
            self.assertIn("[local path]", combined)


if __name__ == "__main__":
    unittest.main()
