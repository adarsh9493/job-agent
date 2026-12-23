"""Phase 9.8 high-severity privacy blocker remediation tests (synthetic data only).

Covers AUD-97-01 (complete runtime CLI boundary), AUD-97-02 (literal ?/# in paths),
AUD-97-03 (remote file URLs with spaced authorities), AUD-97-04 (direct service diagnostics),
integration, and representative H1/H2/H3/M1/M4/M5 regressions.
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
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
for _sub in ("scripts", "scripts/runtime", "scripts/scan", "scripts/tailoring", "scripts/maintenance"):
    _path = str(ROOT / _sub)
    if _path not in sys.path:
        sys.path.insert(0, _path)

import cli_privacy  # noqa: E402
import profile_paths  # noqa: E402
import fresh_scan  # noqa: E402
from services import (  # noqa: E402
    job_normalization,
    matching_service,
    storage,
    privacy,
    profile_service,
    resume_service,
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


SYNTHETIC_USER_PATH = _posix_user("alice", "My Documents", "secret.pdf")
SYNTHETIC_MISSING = _posix_user("alice", "My Documents", "missing.json")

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
    "EXPERIENCE": "<p><strong>ADAS Validation Engineer</strong>, Fixture Motors</p>",
    "EDUCATION": "<p>B.S. Mechanical Engineering</p>",
}


def make_root(temp_dir: str, *, tracker: bool = False) -> Path:
    root = Path(temp_dir) / "profile"
    profile_service.initialize_profile(root)
    saved = profile_service.save_profile(copy.deepcopy(STRONG_PROFILE), root)
    assert saved["ok"], saved
    (root / "career" / "preferences").mkdir(parents=True, exist_ok=True)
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


def run_cli(script_rel: str, *args: str, env: dict, input_text: str | None = None):
    return subprocess.run(
        [sys.executable, "-B", str(ROOT / script_rel), *args],
        cwd=ROOT, env=env, capture_output=True, text=True, encoding="utf-8",
        errors="replace", check=False, timeout=120, input=input_text,
    )


class ScannerBoundaryTests(unittest.TestCase):
    def test_aud97_02_literal_query_and_hash_in_paths(self):
        cases = [
            (_posix_user("alice", "What?foo=bar", "secret.pdf") + " permission denied",
             "[local path] permission denied",
             ("alice", "What", "foo=bar", "secret.pdf")),
            (_win("Users", "alice", "What?foo=bar", "secret.pdf") + " permission denied",
             "[local path] permission denied",
             ("alice", "foo=bar", "secret.pdf")),
            (_unc("server", "share", "What?foo=bar", "secret.pdf") + " permission denied",
             "[local path] permission denied",
             ("server", "share", "foo=bar", "secret.pdf")),
            ("file://" + _posix_user("alice", "What?foo=bar", "secret.pdf")
             + " permission denied",
             "file:///[local path] permission denied",
             ("alice", "foo=bar", "secret.pdf")),
            ("https://example.com/dl?file="
             + _posix_user("alice", "What?foo=bar", "secret.pdf") + "&job=7",
             "https://example.com/dl?file=[local path]&job=7",
             ("alice", "foo=bar", "secret.pdf")),
            (_posix_user("alice", "report.pdf#v2", "secret.pdf") + " permission denied",
             "[local path] permission denied",
             ("alice", "report.pdf", "#v2", "secret.pdf")),
            (_win("Users", "alice", "report.pdf#v2", "secret.pdf") + " permission denied",
             "[local path] permission denied",
             ("alice", "report.pdf", "#v2", "secret.pdf")),
            (_unc("server", "share", "report.pdf#v2", "secret.pdf") + " permission denied",
             "[local path] permission denied",
             ("server", "share", "report.pdf", "#v2", "secret.pdf")),
            ("file://" + _posix_user("alice", "report.pdf#v2", "secret.pdf")
             + " permission denied",
             "file:///[local path] permission denied",
             ("alice", "report.pdf", "#v2", "secret.pdf")),
            ("https://example.com/dl?file="
             + _posix_user("alice", "report.pdf#v2", "secret.pdf"),
             "https://example.com/dl?file=[local path]",
             ("alice", "report.pdf", "#v2", "secret.pdf")),
            # Multiple occurrences and mixed separators.
            (_posix_user("alice", "What?foo=bar", "report.pdf#v2", "secret.pdf"),
             "[local path]",
             ("alice", "foo=bar", "report.pdf", "#v2", "secret.pdf")),
            (_win("Users", "alice", "What?foo=bar", "report.pdf#v2") + chr(92) + "secret.pdf",
             "[local path]",
             ("alice", "foo=bar", "report.pdf", "#v2", "secret.pdf")),
            (_posix_user("alice", "What?foo=bar", "secret.pdf") + " permission denied",
             "[local path] permission denied",
             ("alice", "foo=bar", "secret.pdf")),
        ]
        for raw, expected, fragments in cases:
            with self.subTest(raw=raw):
                output = privacy.redact_text(raw)
                self.assertEqual(output, expected)
                for fragment in fragments:
                    self.assertNotIn(fragment, output)
                self.assertEqual(privacy.redact_text(output), output)
        # Genuine query parameters and fragments still round-trip.
        path = _posix_user("alice", "My Documents", "board.txt")
        self.assertEqual(privacy.redact_text(f"{path}?token=abc&job=7"),
                         "[local path]?token=[REDACTED]&job=7")
        self.assertEqual(privacy.redact_text(f"file://{path}?token=secret&job=7"),
                         "file:///[local path]?token=[REDACTED]&job=7")
        self.assertEqual(privacy.redact_text(f"{path}#section failed"),
                         "[local path]#section failed")
        remote = "https://example.com" + _posix_user("alice", "file.txt")
        self.assertEqual(privacy.redact_text(remote + "?token=abc&job=7"),
                         remote + "?token=[REDACTED]&job=7")
        self.assertEqual(privacy.redact_text("see /data directory for details"),
                         "see /data directory for details")

    def test_aud97_03_file_urls_with_spaced_and_encoded_authorities(self):
        local = _posix_user("alice", "file.txt")
        nested = _posix_user("alice", "My Documents", "secret.pdf")
        cases = [
            ("file://My Server/share" + local + " permission denied",
             "file://[remote]/[local path] permission denied",
             ("My Server", "share", "alice", "file.txt")),
            ("file://My Server/My Share" + nested + " permission denied",
             "file://[remote]/[local path] permission denied",
             ("My Server", "My Share", "alice", "secret.pdf")),
            ("file://serveur été/Partage" + nested + " permission denied",
             "file://[remote]/[local path] permission denied",
             ("serveur", "été", "Partage", "alice", "secret.pdf")),
            ("file://My Server\\share\\" + _win_relative("Users", "alice", "file.txt")
             + " permission denied",
             "file://[remote]/[local path] permission denied",
             ("My Server", "share", "alice", "file.txt")),
            ("file://My%20Server/My%20Share/private/file.txt permission denied",
             "file://[remote]/[local path] permission denied",
             ("My%20Server", "My%20Share", "private", "file.txt")),
            ("file://My Server",
             "file://[remote]",
             ("My Server",)),
            ("file://my server",
             "file://[remote]",
             ("my server", "server")),
            ('"file://My Server"',
             '"file://[remote]"',
             ("My Server",)),
            ("file://My Server permission denied",
             "file://[remote]",
             ("My Server", "permission")),
            ("https://example.com" + local + "?token=abc&job=7",
             "https://example.com" + local + "?token=[REDACTED]&job=7",
             ("token=abc",)),
        ]
        for raw, expected, fragments in cases:
            with self.subTest(raw=raw):
                output = privacy.redact_text(raw)
                self.assertEqual(output, expected)
                for fragment in fragments:
                    self.assertNotIn(fragment, output)
                self.assertEqual(privacy.redact_text(output), output)


class RuntimeCliBoundaryTests(unittest.TestCase):
    RUNTIME_SCRIPTS = (
        "answers.py", "archive.py", "boot.py", "checkpoint.py", "companies.py",
        "creds.py", "events.py", "guard.py", "mail.py", "match_job.py",
        "migrate_state.py", "onboarding.py", "presubmit.py", "queue.py", "state.py",
        "sweep.py", "tracker.py", "ui_server.py", "workflow.py",
    )
    TAILORING_SCAN_MAINTENANCE = (
        "scripts/tailoring/gen.py", "scripts/tailoring/match_score.py",
        "scripts/tailoring/verify_pdf.py", "scripts/tailoring/build_all.py",
        "scripts/tailoring/render_pdf.py", "scripts/scan/fresh_scan.py",
        "scripts/maintenance/context_report.py", "scripts/maintenance/dry_run.py",
        "scripts/maintenance/split_tailoring.py", "scripts/maintenance/sync_adapters.py",
        "scripts/maintenance/validate_all.py",
    )

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = make_root(self.temp.name, tracker=False)
        self.env = {
            **os.environ,
            profile_paths.ENV_VAR: str(self.root),
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        state_path = profile_paths.runtime_dir(self.root) / "state.json"
        state_path.parent.mkdir(parents=True, exist_ok=True)
        state_path.write_text(json.dumps({
            "mode": "running",
            "current": {"company": "Fixture Motors", "title": "ADAS Validation Engineer",
                        "folder": SYNTHETIC_USER_PATH},
        }), encoding="utf-8")

    def tearDown(self):
        self.temp.cleanup()

    def _assert_clean(self, output: str, extra=()):
        for fragment in (str(self.root), "alice", "My Documents", "secret.pdf", *extra):
            self.assertNotIn(fragment, output)

    def test_all_runtime_entrypoints_help_and_parser_errors(self):
        for name in self.RUNTIME_SCRIPTS:
            script = f"scripts/runtime/{name}"
            with self.subTest(script=name, mode="help"):
                completed = run_cli(script, "--help", env=self.env)
                self.assertEqual(completed.returncode, 0,
                                 completed.stdout + completed.stderr)
                self._assert_clean(completed.stdout + completed.stderr)
            with self.subTest(script=name, mode="parser_error"):
                completed = run_cli(script, "--bogus", SYNTHETIC_USER_PATH, env=self.env)
                self.assertNotEqual(completed.returncode, 0,
                                    f"{name}: {completed.stdout}{completed.stderr}")
                combined = completed.stdout + completed.stderr
                self._assert_clean(combined)
                self.assertTrue("usage:" in combined.lower() or "error:" in combined.lower(),
                                f"{name}: {combined}")

    def test_aud97_01_reported_utility_leaks_are_fixed(self):
        # tracker.py summary missing workbook
        completed = run_cli("scripts/runtime/tracker.py", "summary", env=self.env)
        self.assertEqual(completed.returncode, 3, completed.stderr)
        combined = completed.stdout + completed.stderr
        self._assert_clean(combined)
        self.assertIn("[local path]", combined)
        self.assertIn("tracker.py init", combined)

        # tracker.py parser error with synthetic private path
        completed = run_cli("scripts/runtime/tracker.py", "summary", "--bogus",
                            SYNTHETIC_USER_PATH, env=self.env)
        self.assertEqual(completed.returncode, 2)
        self._assert_clean(completed.stdout + completed.stderr)
        self.assertIn("[local path]", completed.stdout + completed.stderr)

        # sweep.py --next tracker path
        completed = run_cli("scripts/runtime/sweep.py", "--next", "--today",
                            "2026-12-16", env=self.env)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        payload = json.loads(completed.stdout)
        self.assertIn("[local path]", payload["tracker"])
        self._assert_clean(completed.stdout + completed.stderr)

        # state.py missing path and stored folder value
        completed = run_cli("scripts/runtime/state.py", "get", SYNTHETIC_MISSING,
                            env=self.env)
        self.assertEqual(completed.returncode, 2)
        self.assertIn("[local path]", completed.stderr)
        self._assert_clean(completed.stdout + completed.stderr)
        completed = run_cli("scripts/runtime/state.py", "get", "current.folder",
                            env=self.env)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(json.loads(completed.stdout), "[local path]")
        self._assert_clean(completed.stdout + completed.stderr)

        # boot.py briefing
        completed = run_cli("scripts/runtime/boot.py", "--measure", env=self.env)
        self.assertIn(completed.returncode, (0, 1))
        self._assert_clean(completed.stdout + completed.stderr)
        json.loads(completed.stdout)

        # checkpoint.py save missing file
        completed = run_cli("scripts/runtime/checkpoint.py", "save", "--file",
                            SYNTHETIC_MISSING, env=self.env)
        self.assertEqual(completed.returncode, 1)
        self.assertIn("[local path]", completed.stdout)
        self._assert_clean(completed.stdout + completed.stderr)

        # migrate_state.py --check missing file (valid JSON, redacted)
        completed = run_cli("scripts/runtime/migrate_state.py", "--check", "--state",
                            SYNTHETIC_MISSING, env=self.env)
        self.assertEqual(completed.returncode, 1)
        payload = json.loads(completed.stdout)
        self.assertFalse(payload["ok"])
        self.assertIn("[local path]", payload["error"])
        self._assert_clean(completed.stdout + completed.stderr)

        # tracker.py init explicit file path
        target = Path(self.temp.name) / "tracker-init.xlsx"
        completed = run_cli("scripts/runtime/tracker.py", "init", "--file", str(target),
                            env=self.env)
        self.assertEqual(completed.returncode, 0, completed.stderr)
        payload = json.loads(completed.stdout)
        self.assertTrue(payload["created"])
        self.assertEqual(payload["path"], "[local path]")
        self.assertNotIn(str(target), completed.stdout + completed.stderr)
        self._assert_clean(completed.stdout + completed.stderr)
        self.assertNotIn(str(target), completed.stdout)

    def test_main_wrapper_direct_call_and_exception_boundary(self):
        missing = Path(self.temp.name) / "tracker" / "applications.xlsx"
        err = io.StringIO()
        import tracker  # noqa: E402
        with mock.patch.object(tracker, "TRACKER_PATH", missing), \
                contextlib.redirect_stderr(err):
            code = tracker.main(["summary"])
        self.assertEqual(code, 3)
        self.assertIn("[local path]", err.getvalue())
        self.assertNotIn(str(missing), err.getvalue())

        def raising_main():
            raise RuntimeError(f"boom at {SYNTHETIC_USER_PATH} token=BOOM_SECRET")

        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            code = cli_privacy.run_safely(raising_main)
        self.assertEqual(code, 1)
        combined = stdout.getvalue() + stderr.getvalue()
        for fragment in ("alice", "My Documents", "secret.pdf", "BOOM_SECRET"):
            self.assertNotIn(fragment, combined)
        self.assertIn("Traceback", combined)
        self.assertIn("[local path]", combined)

    def test_tailoring_scan_maintenance_entrypoints(self):
        # gen.py unknown target
        completed = run_cli("scripts/tailoring/gen.py", SYNTHETIC_USER_PATH, env=self.env)
        self.assertEqual(completed.returncode, 2)
        self._assert_clean(completed.stdout + completed.stderr)
        self.assertIn("[local path]", completed.stdout + completed.stderr)

        # match_score.py missing files -> redacted traceback
        completed = run_cli("scripts/tailoring/match_score.py", "--jd", SYNTHETIC_MISSING,
                            "--resume", SYNTHETIC_MISSING, env=self.env)
        self.assertEqual(completed.returncode, 1)
        self._assert_clean(completed.stdout + completed.stderr)
        self.assertIn("[local path]", completed.stdout + completed.stderr)

        # verify_pdf.py missing profile/path
        completed = run_cli("scripts/tailoring/verify_pdf.py", SYNTHETIC_USER_PATH,
                            SYNTHETIC_USER_PATH, env=self.env)
        self.assertEqual(completed.returncode, 2)
        self._assert_clean(completed.stdout + completed.stderr)
        self.assertIn("[local path]", completed.stdout + completed.stderr)

        # build_all.py no local configs
        completed = run_cli("scripts/tailoring/build_all.py", env=self.env)
        self.assertEqual(completed.returncode, 2)
        self.assertIn("No local tailoring configurations", completed.stderr)
        self._assert_clean(completed.stdout + completed.stderr)

        # render_pdf.py missing args -> redacted traceback, nonzero
        completed = run_cli("scripts/tailoring/render_pdf.py", env=self.env)
        self.assertNotEqual(completed.returncode, 0)
        self._assert_clean(completed.stdout + completed.stderr)
        self.assertIn("Traceback", completed.stderr)

        # fresh_scan.py parser error
        completed = run_cli("scripts/scan/fresh_scan.py", "--bogus", SYNTHETIC_USER_PATH,
                            env=self.env)
        self.assertEqual(completed.returncode, 2)
        self._assert_clean(completed.stdout + completed.stderr)
        self.assertIn("[local path]", completed.stdout + completed.stderr)

        # maintenance scripts --help and parser errors
        for rel in ("scripts/maintenance/context_report.py",
                    "scripts/maintenance/dry_run.py",
                    "scripts/maintenance/split_tailoring.py",
                    "scripts/maintenance/sync_adapters.py",
                    "scripts/maintenance/validate_all.py"):
            with self.subTest(script=rel, mode="help"):
                completed = run_cli(rel, "--help", env=self.env)
                self.assertEqual(completed.returncode, 0,
                                 completed.stdout + completed.stderr)
                self._assert_clean(completed.stdout + completed.stderr)
            with self.subTest(script=rel, mode="parser_error"):
                completed = run_cli(rel, "--bogus", SYNTHETIC_USER_PATH, env=self.env)
                self.assertEqual(completed.returncode, 2)
                self._assert_clean(completed.stdout + completed.stderr)
                self.assertIn("[local path]", completed.stdout + completed.stderr)

    def test_every_script_entrypoint_uses_shared_cli_boundary(self):
        scripts_root = ROOT / "scripts"
        entrypoints = []
        for path in scripts_root.rglob("*.py"):
            text = path.read_text(encoding="utf-8")
            if 'if __name__ == "__main__":' in text:
                entrypoints.append(path)
                self.assertIn("cli_privacy", text, str(path))
                self.assertIn("run_safely", text, str(path))
        self.assertTrue(entrypoints)

    def test_integration_complete_synthetic_workflow(self):
        path = SYNTHETIC_USER_PATH
        postings = Path(self.temp.name) / "postings.json"
        postings.write_text(json.dumps([
            posting(title="ADAS Validation Engineer " + path,
                    jd_text=STRONG_JD + "\nContact: " + path + " token=JD_SECRET",
                    url="https://example.com/job/1?token=URL_SECRET&job=7")
        ]), encoding="utf-8")
        env = {**self.env, "PYTHONDONTWRITEBYTECODE": "1"}
        discovered = run_cli("scripts/runtime/workflow.py", "discover", "--postings",
                             str(postings), "--today", TODAY.isoformat(), env=env)
        self.assertEqual(discovered.returncode, 0, discovered.stderr)
        combined = discovered.stdout + discovered.stderr
        for fragment in ("alice", "My Documents", "secret.pdf", "JD_SECRET", "URL_SECRET",
                         str(self.root)):
            self.assertNotIn(fragment, combined)
        payload = json.loads(discovered.stdout)
        key = payload["opportunities"][0]["workflow_key"]
        self.assertNotIn("alice", key)
        selected = run_cli("scripts/runtime/workflow.py", "select", key, env=env)
        self.assertEqual(selected.returncode, 0, selected.stderr)
        self.assertEqual(json.loads(selected.stdout)["folder"], "[local path]")
        self._assert_clean(selected.stdout + selected.stderr)
        inspected = run_cli("scripts/runtime/workflow.py", "inspect", key, env=env)
        self.assertEqual(inspected.returncode, 0, inspected.stderr)
        self._assert_clean(inspected.stdout + inspected.stderr)
        status, detail = ui.dispatch("GET", f"/api/opportunities/{key}", root=self.root)
        self.assertEqual(status, 200, detail)
        detail_text = json.dumps(detail, ensure_ascii=False)
        for fragment in ("alice", "My Documents", "secret.pdf", str(self.root)):
            self.assertNotIn(fragment, detail_text)


class ServiceBoundaryTests(unittest.TestCase):
    def test_aud97_04_direct_service_diagnostics_and_operational_paths(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir, tracker=False)
            missing = SYNTHETIC_MISSING

            extraction = resume_service.extract_resume(missing, root=root)
            self.assertFalse(extraction["ok"])
            self._assert_no_fragments(extraction["error"], ("alice", "My Documents",
                                                             "missing.json"))
            self.assertIn("[local path]", extraction["error"])

            with self.assertRaises(ValueError) as raised:
                resume_service.extract_text(missing, root=root)
            self.assertNotIn("alice", str(raised.exception))
            self.assertIn("[local path]", str(raised.exception))

            created_missing = resume_service.create_review_artifact(missing, root=root)
            self.assertFalse(created_missing["ok"])
            self.assertNotIn("alice", created_missing["error"])
            self.assertIn("[local path]", created_missing["error"])

            # Successful operational paths remain usable internally.
            source = Path(temp_dir) / "synthetic_resume.md"
            source.write_text(
                "Fixture User\nfixture@example.com\nSKILLS\nPython, CANoe\n"
                "EXPERIENCE\nADAS Validation Engineer\nFixture Motors 2020 - Present\n",
                encoding="utf-8",
            )
            extracted = resume_service.extract_resume(source)
            self.assertTrue(extracted["ok"], extracted)
            self.assertEqual(extracted["source"], str(source))
            self.assertTrue(Path(extracted["source"]).is_file())
            artifact = resume_service.create_review_artifact(source, root=root)
            self.assertTrue(artifact["ok"], artifact)
            self.assertTrue(Path(artifact["artifact"]).is_file())
            self.assertTrue(Path(artifact["master_resume"]).is_file())
            self.assertTrue(Path(artifact["master_resume"]).is_file())
            self.assertEqual(Path(artifact["master_resume"]).name, source.name)

            # Job folder operational paths remain usable; external CLI still redacts.
            folder = Path(temp_dir) / "job_folder"
            folder.mkdir()
            (folder / "job-description.md").write_text("JD text", encoding="utf-8")
            job = matching_service.load_job_folder(folder)
            self.assertEqual(job["folder"], str(folder))
            self.assertEqual(job["jd_path"], str(folder / "job-description.md"))
            self.assertEqual(job["jd_text"], "JD text")
            self.assertTrue(Path(job["folder"]).is_dir())
            self.assertTrue(Path(job["jd_path"]).is_file())

            # Tracker diagnostics are redacted; path operational fields remain usable.
            tracker_root = make_root(temp_dir + "-tracker", tracker=False)
            summary = tracker_service.summary(tracker_root)
            self.assertFalse(summary["ok"])
            for field in ("error",):
                self.assertNotIn(str(tracker_root), summary[field])
                self.assertIn("[local path]", summary[field])
            self.assertEqual(summary["path"], str(profile_paths.tracker_path(tracker_root)))
            checked = tracker_service.has_applied("Fixture Motors", root=tracker_root)
            self.assertNotIn(str(tracker_root), checked["message"])
            self.assertIn("[local path]", checked["message"])
            missing_add = tracker_service.add_application(
                "Fixture Motors", "ADAS Validation Engineer", root=tracker_root
            )
            self.assertFalse(missing_add["ok"])
            self.assertNotIn(str(tracker_root), missing_add["error"])
            self.assertIn("[local path]", missing_add["error"])
            self.assertEqual(missing_add["path"], str(profile_paths.tracker_path(tracker_root)))
            initialized = tracker_service.initialize_tracker(tracker_root)
            self.assertTrue(initialized["ok"], initialized)
            self.assertEqual(initialized["path"], str(profile_paths.tracker_path(tracker_root)))
            self.assertTrue(Path(initialized["path"]).is_file())

            # Workflow direct diagnostic error sanitized.
            job_root = make_root(temp_dir + "-workflow", tracker=False)
            discovered = wf.discover_jobs(job_root, [posting()], today=TODAY)
            key = discovered["opportunities"][0]["workflow_key"]
            attach = wf.attach_job_description(job_root, key, jd_path=missing)
            self.assertFalse(attach["ok"])
            self.assertNotIn("alice", attach["error"])
            self.assertIn("[local path]", attach["error"])
            warning_path = _posix_user("alice", "My Documents", "warning.log")
            warned = wf.discover_jobs(
                job_root, [posting()], today=TODAY,
                scan_report={"status": "partial", "warnings": [warning_path + " permission denied"]},
            )
            warning_text = json.dumps(warned, ensure_ascii=False)
            self.assertNotIn("alice", warning_text)
            self.assertNotIn("warning.log", warning_text)

    def _assert_no_fragments(self, text, fragments):
        for fragment in fragments:
            self.assertNotIn(fragment, text)


class RegressionTests(unittest.TestCase):
    def test_h1_identity_safety(self):
        base = {"company": "Fixture Motors", "title": "ADAS Validation Engineer",
                "location": "Detroit, MI", "url": "https://example.com/jobs",
                "job_id": ""}
        self.assertEqual(job_normalization.identity_match_kind(
            base, dict(base, location="Austin, TX")), "")
        id_record = dict(base, url="https://example.com/jobs", job_id="REQ-1")
        self.assertEqual(job_normalization.identity_match_kind(
            id_record, dict(id_record, job_id="")), "")
        self.assertNotEqual(job_normalization.identity_match_kind(
            dict(base, url="https://example.com/job/1"),
            dict(base, url="https://example.com/job/1")), "")

    def test_h2_submitted_locking(self):
        entry = {"state": wf.STAGE_SUBMITTED,
                 "submission": {"submitted": True, "tracker_recorded": True}}
        self.assertTrue(wf.is_submission_protected(entry))
        blocked = wf._protected_mutation_blocked(entry, "key", "select this opportunity")
        self.assertIsNotNone(blocked)
        self.assertTrue(blocked["locked"])
        self.assertEqual(blocked["code"], "submission_locked")

    def test_h3_fingerprint_and_invalidation(self):
        fingerprint = wf._jd_fingerprint("JD text")
        entry = {
            "key": "fixture-key",
            "jd_text": "JD text",
            "jd_meta": {"fingerprint": fingerprint},
            "resume": {"prepared": True, "reviewed": True},
            "questions_reviewed": True,
            "legal_confirmations": {
                "work_authorization": {"confirmed": True, "jd_fingerprint": fingerprint}
            },
            "submission": {"approved": True, "approved_at": wf._now()},
            "questions": [{
                "question": "Do you require visa sponsorship?",
                "proposed_answer": "No",
                "status": "confirmed_for_job", "confirmed_for_job": True,
                "requires_user_confirmation": False, "auto_reusable": False,
                "sensitive": True,
                "jd_fingerprint": fingerprint,
            }],
        }
        legal = entry["legal_confirmations"]["work_authorization"]
        self.assertTrue(wf._legal_confirmation_valid(entry, legal))
        stale = dict(legal, jd_fingerprint="stale")
        self.assertFalse(wf._legal_confirmation_valid(entry, stale))
        record = entry["questions"][0]
        # Legacy confirmations without content-bound approval fail closed.
        self.assertFalse(wf.question_confirmation_valid(entry, record))
        record["approval"] = wf._application_approval_record(
            entry, "fixture-key", record["question"], "No"
        )
        self.assertTrue(wf.question_confirmation_valid(entry, record))
        self.assertFalse(wf.question_confirmation_valid(
            entry, dict(record, jd_fingerprint="stale")))
        self.assertTrue(wf._invalidate_after_jd_change(entry, "JD changed"))
        self.assertFalse(entry["resume"]["prepared"])
        self.assertFalse(entry["resume"]["reviewed"])
        self.assertFalse(entry["questions_reviewed"])
        self.assertEqual(entry["legal_confirmations"], {})
        self.assertFalse(entry["submission"]["approved"])
        self.assertFalse(entry["questions"][0]["confirmed_for_job"])

    def test_m1_partial_pagination(self):
        pages = [
            {"jobs": [{"title": f"ADAS {i}", "full_location": "US",
                       "posted_date": TODAY.isoformat(), "req_id": str(i)}
                      for i in range(2)], "totalCount": 5},
            {"jobs": []},
        ]
        diag = {}
        with mock.patch.object(fresh_scan, "http_json", side_effect=pages):
            jobs = fresh_scan.fetch_board({"type": "rivian_api"}, diagnostics=diag)
        self.assertEqual(len(jobs), 2)
        self.assertTrue(diag.get("partial"))
        self.assertTrue(any("expected total" in warning for warning in diag.get("warnings", [])))

    def test_m4_file_lock_context(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            target = Path(temp_dir) / "runtime" / "scan_status.json"
            with storage.file_lock(target):
                self.assertTrue(Path(str(target) + ".lock").exists())

    def test_m5_strict_workflow_validation(self):
        state = wf._default_state()
        self.assertTrue(wf._valid_workflow_state(state))
        malformed = copy.deepcopy(state)
        malformed["opportunities"]["bad"] = {"resume": None}
        self.assertFalse(wf._valid_workflow_state(malformed))
        malformed2 = copy.deepcopy(state)
        malformed2["opportunities"]["bad"] = {"submission": {"approved": "yes"}}
        self.assertFalse(wf._valid_workflow_state(malformed2))


if __name__ == "__main__":
    unittest.main()
