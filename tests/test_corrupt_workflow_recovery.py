"""Focused corrupt-workflow recovery and locking regression tests."""
from __future__ import annotations

import copy
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
for sub in ("scripts", "scripts/runtime", "scripts/scan", "scripts/tailoring"):
    path = str(ROOT / sub)
    if path not in sys.path:
        sys.path.insert(0, path)

import profile_paths  # noqa: E402
from services import (  # noqa: E402
    answer_bank_service as banks,
    profile_service,
    tracker_service,
    workflow_service as wf,
)

TODAY = date(2026, 12, 14)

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

COMPANIES_MD = (
    "# Target Companies\n\n"
    "| # | Company | Sector | Careers URL | ATS |\n"
    "|---|---|---|---|---|\n"
    "| 1 | Fixture Motors | Automotive | https://example.com/jobs | Workday |\n"
)


def make_root(temp_dir: str, name: str = "profile") -> Path:
    root = Path(temp_dir) / name
    assert profile_service.initialize_profile(root)["ok"]
    assert profile_service.save_profile(copy.deepcopy(STRONG_PROFILE), root)["ok"]
    companies = profile_paths.companies_md(root)
    companies.parent.mkdir(parents=True, exist_ok=True)
    companies.write_text(COMPANIES_MD, encoding="utf-8")
    assert banks.initialize(root=root)["ok"]
    tracker_service.initialize_tracker(root)
    return root


def posting(job_id: str = "J1", url: str = "https://example.com/job/1") -> dict:
    return {
        "title": "ADAS Validation Engineer",
        "company": "Fixture Motors",
        "location": "Detroit, MI",
        "posted": TODAY.isoformat(),
        "url": url,
        "job_id": job_id,
        "source": "fixture-scanner",
        "jd_text": STRONG_JD,
    }


def backup_path(path: Path, raw: bytes) -> Path:
    digest = hashlib.sha1(raw).hexdigest()[:8]
    return path.with_name(f"{path.stem}.corrupt-{digest}{path.suffix}")


class CorruptWorkflowRecoveryTests(unittest.TestCase):
    def test_corrupt_json_during_decorated_mutation_preserves_backup_without_timeout(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            path = profile_paths.workflow_path(root)
            path.parent.mkdir(parents=True, exist_ok=True)
            corrupt = b'{"schema_version":1,"opportunities":{not-valid-json'
            path.write_bytes(corrupt)
            original_lock = wf.storage.file_lock
            lock_calls = []

            def tracked_lock(target, timeout=None):
                if Path(target) == path:
                    lock_calls.append(str(target))
                    effective_timeout = 0.5 if timeout is None else min(float(timeout), 0.5)
                    return original_lock(target, timeout=effective_timeout)
                return original_lock(target, timeout=timeout)

            started = time.monotonic()
            with mock.patch.object(wf.storage, "file_lock", side_effect=tracked_lock):
                result = wf.discover_jobs(root, [posting()], today=TODAY)
            elapsed = time.monotonic() - started

            self.assertTrue(result["ok"], result)
            self.assertLess(elapsed, 5.0)
            self.assertEqual(len(lock_calls), 1)
            backup = backup_path(path, corrupt)
            self.assertTrue(backup.is_file())
            self.assertEqual(backup.read_bytes(), corrupt)
            loaded = json.loads(path.read_text(encoding="utf-8"))
            self.assertIsInstance(loaded, dict)
            self.assertEqual(len(wf.load_workflow_state(root)["opportunities"]), 1)

    def test_partially_malformed_workflow_backs_up_original_and_preserves_valid_sibling(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            discovered = wf.discover_jobs(root, [posting()], today=TODAY)
            self.assertTrue(discovered["ok"], discovered)
            valid_key = discovered["opportunities"][0]["workflow_key"]
            state = wf.load_workflow_state(root)
            malformed_key = "malformed-marker-opportunity"
            malformed = copy.deepcopy(state["opportunities"][valid_key])
            malformed["key"] = malformed_key
            malformed["job"]["key"] = malformed_key
            malformed["questions"] = [{
                "question": "Legacy malformed marker?",
                "proposed_answer": "No",
                "status": "needs_review",
                "applied_to_application": "not-a-boolean",
            }]
            state["opportunities"][malformed_key] = malformed
            state["order"].append(malformed_key)
            original = (
                json.dumps(state, ensure_ascii=False, separators=(",", ":")) + "\n"
            ).encode("utf-8")
            path = profile_paths.workflow_path(root)
            path.write_bytes(original)

            saved = wf.save_question_answer(
                root, valid_key, "Valid sibling question?", "Yes"
            )
            self.assertTrue(saved["ok"], saved)
            backup = backup_path(path, original)
            self.assertTrue(backup.is_file())
            self.assertEqual(backup.read_bytes(), original)
            loaded = wf.load_workflow_state(root)
            self.assertIn(valid_key, loaded["opportunities"])
            self.assertNotIn(malformed_key, loaded["opportunities"])
            self.assertTrue(any(
                record["question"] == "Valid sibling question?"
                and record["proposed_answer"] == "Yes"
                for record in loaded["opportunities"][valid_key]["questions"]
            ))

    def test_standalone_recovery_waits_for_process_lock_and_profiles_have_separate_ownership(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root_b = make_root(temp_dir, "profile-b")
            root_c = make_root(temp_dir, "profile-c")
            path_b = profile_paths.workflow_path(root_b)
            path_c = profile_paths.workflow_path(root_c)
            path_b.parent.mkdir(parents=True, exist_ok=True)
            path_c.parent.mkdir(parents=True, exist_ok=True)
            corrupt_b = b'{broken workflow b'
            corrupt_c = b'{broken workflow c'
            path_b.write_bytes(corrupt_b)
            path_c.write_bytes(corrupt_c)
            ready = Path(temp_dir) / "child-lock-ready"
            release = Path(temp_dir) / "child-lock-release"
            script = (
                "import sys, time\n"
                "from pathlib import Path\n"
                "path, ready, release, repo = sys.argv[1:5]\n"
                "sys.path[:0] = [str(Path(repo) / 'scripts'), "
                "str(Path(repo) / 'scripts' / 'runtime'), "
                "str(Path(repo) / 'scripts' / 'services')]\n"
                "from services import storage\n"
                "with storage.file_lock(path):\n"
                "    Path(ready).write_text('ready', encoding='utf-8')\n"
                "    while not Path(release).exists():\n"
                "        time.sleep(0.005)\n"
            )
            env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
            child = subprocess.Popen(
                [sys.executable, "-B", "-c", script, str(path_b), str(ready),
                 str(release), str(ROOT)],
                cwd=str(ROOT), env=env, stdout=subprocess.PIPE,
                stderr=subprocess.PIPE, text=True,
            )
            recovered = {}
            errors = []
            done = threading.Event()

            def recover_worker():
                try:
                    recovered["state"] = wf.load_workflow_state(root_b)
                except Exception as error:  # pragma: no cover - failure diagnostic
                    errors.append(error)
                finally:
                    done.set()

            worker = None
            try:
                deadline = time.monotonic() + 10
                while not ready.exists() and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertTrue(ready.exists())
                worker = threading.Thread(target=recover_worker)
                worker.start()
                self.assertFalse(done.wait(0.3))
                self.assertEqual(path_b.read_bytes(), corrupt_b)
                release.write_text("go", encoding="utf-8")
                worker.join(10)
                stdout, stderr = child.communicate(timeout=30)
                self.assertEqual(child.returncode, 0, (stdout, stderr))
                self.assertEqual(errors, [])
                self.assertEqual(recovered["state"]["opportunities"], {})
                backup_b = backup_path(path_b, corrupt_b)
                self.assertTrue(backup_b.is_file())
                self.assertEqual(backup_b.read_bytes(), corrupt_b)
                self.assertEqual(path_b.read_bytes(), corrupt_b)
            finally:
                if not release.exists():
                    release.write_text("go", encoding="utf-8")
                if worker is not None:
                    worker.join(10)
                if child.poll() is None:
                    child.terminate()
                    child.wait(timeout=10)

            # Holding profile A's mutation lock must not mark profile C as owned.
            root_a = make_root(temp_dir, "profile-a")
            path_a = profile_paths.workflow_path(root_a)
            original_lock = wf.storage.file_lock
            lock_calls = []

            def tracked_lock(target, timeout=None):
                lock_calls.append(Path(target))
                return original_lock(target, timeout=timeout)

            with wf._workflow_mutation_lock(root_a):
                self.assertTrue(wf._workflow_lock_owned(path_a))
                self.assertFalse(wf._workflow_lock_owned(path_c))
                with mock.patch.object(wf.storage, "file_lock", side_effect=tracked_lock):
                    backup_c = wf._preserve_corrupt_workflow(path_c)
                self.assertEqual(lock_calls, [path_c])
                self.assertEqual(Path(backup_c).read_bytes(), corrupt_c)

    def test_backup_failure_leaves_corrupt_file_untouched_and_releases_lock(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            path = profile_paths.workflow_path(root)
            path.parent.mkdir(parents=True, exist_ok=True)
            corrupt = b"{corrupt backup failure fixture"
            path.write_bytes(corrupt)
            original_replace = os.replace

            def fail_backup_replace(source, target):
                if ".corrupt-" in Path(target).name:
                    raise OSError("simulated backup replace failure")
                return original_replace(source, target)

            with mock.patch.object(wf.os, "replace", side_effect=fail_backup_replace):
                result = wf.discover_jobs(root, [posting()], today=TODAY)
            self.assertFalse(result["ok"])
            self.assertEqual(result.get("code"), "workflow_recovery_failed")
            self.assertEqual(path.read_bytes(), corrupt)
            self.assertFalse(backup_path(path, corrupt).exists())
            self.assertEqual(list(path.parent.glob("*.corrupt.tmp")), [])
            with wf._workflow_mutation_lock(root):
                pass

        with tempfile.TemporaryDirectory() as temp_dir:
            root = make_root(temp_dir)
            path = profile_paths.workflow_path(root)
            path.parent.mkdir(parents=True, exist_ok=True)
            corrupt = b"{corrupt first-failure fixture"
            path.write_bytes(corrupt)
            original_replace = os.replace
            backup_attempt = threading.Event()
            release_failure = threading.Event()
            attempts = []
            second_done = threading.Event()
            results = {}

            def first_failure_then_success(source, target):
                if ".corrupt-" in Path(target).name and not attempts:
                    attempts.append(str(target))
                    backup_attempt.set()
                    release_failure.wait(10)
                    raise OSError("simulated first backup failure")
                return original_replace(source, target)

            def discover_worker(name, signal_done=False):
                try:
                    results[name] = wf.discover_jobs(root, [posting()], today=TODAY)
                finally:
                    if signal_done:
                        second_done.set()

            with mock.patch.object(
                wf.os, "replace", side_effect=first_failure_then_success
            ):
                first = threading.Thread(target=discover_worker, args=("first",))
                first.start()
                self.assertTrue(backup_attempt.wait(10))
                second = threading.Thread(
                    target=discover_worker, args=("second", True)
                )
                second.start()
                try:
                    self.assertFalse(second_done.wait(0.3))
                    self.assertEqual(path.read_bytes(), corrupt)
                finally:
                    release_failure.set()
                first.join(10)
                second.join(10)
                self.assertFalse(first.is_alive())
                self.assertFalse(second.is_alive())

            self.assertFalse(results["first"]["ok"])
            self.assertEqual(results["first"].get("code"), "workflow_recovery_failed")
            self.assertTrue(results["second"]["ok"], results["second"])
            backup = backup_path(path, corrupt)
            self.assertTrue(backup.is_file())
            self.assertEqual(backup.read_bytes(), corrupt)
            self.assertIsInstance(
                json.loads(path.read_text(encoding="utf-8")), dict
            )


if __name__ == "__main__":
    unittest.main()
