"""Profile-root resolver and temporary-profile isolation tests.

Every test points the resolver at a temporary directory; nothing here reads real profile files.
"""
from __future__ import annotations

import contextlib
import importlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
for sub in ("scan", "runtime", "tailoring", "maintenance"):
    sys.path.insert(0, str(ROOT / "scripts" / sub))

import profile_paths


def run_script(script: Path, *args: str, env: dict,
               input_text: str | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(script), *args],
        cwd=ROOT,
        env=env,
        input=input_text,
        capture_output=True,
        text=True,
        check=False,
    )


class ResolverTests(unittest.TestCase):
    def setUp(self):
        self.original = os.environ.get(profile_paths.ENV_VAR)
        os.environ.pop(profile_paths.ENV_VAR, None)
        importlib.reload(profile_paths)

    def tearDown(self):
        if self.original is None:
            os.environ.pop(profile_paths.ENV_VAR, None)
        else:
            os.environ[profile_paths.ENV_VAR] = self.original
        importlib.reload(profile_paths)

    def test_default_root_is_my_profile(self):
        self.assertEqual(profile_paths.profile_root(), ROOT / "my_profile")
        self.assertEqual(profile_paths.profile_json(), ROOT / "my_profile" / "profile.json")

    def test_override_uses_the_standard_profile_structure(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            os.environ[profile_paths.ENV_VAR] = temp_dir
            importlib.reload(profile_paths)
            root = Path(temp_dir)
            expected = {
                profile_paths.profile_json(): root / "profile.json",
                profile_paths.resume_dir(): root / "career" / "resume",
                profile_paths.answers_path(): root / "career" / "answers" / "answers-bank.json",
                profile_paths.preferences_dir(): root / "career" / "preferences",
                profile_paths.companies_md(): root / "career" / "preferences" / "companies.md",
                profile_paths.companies_json(): root / "career" / "preferences" / "companies.json",
                profile_paths.legal_blockers():
                    root / "career" / "preferences" / "legal-blockers.json",
                profile_paths.history_dir(): root / "applications" / "history",
                profile_paths.current_dir(): root / "applications" / "history" / "current",
                profile_paths.archive_dir(): root / "applications" / "history" / "archive",
                profile_paths.tracker_path():
                    root / "applications" / "tracker" / "applications.xlsx",
                profile_paths.generated_resumes(): root / "generated" / "resumes",
                profile_paths.generated_cover_letters():
                    root / "generated" / "cover-letters",
                profile_paths.state_path(): root / "runtime" / "state.json",
                profile_paths.hot_path(): root / "runtime" / "hot.json",
                profile_paths.queue_md(): root / "runtime" / "queue.md",
                profile_paths.events_path(): root / "runtime" / "events.jsonl",
                profile_paths.lock_path(): root / "runtime" / "run.lock",
                profile_paths.vault_path(): root / "secrets" / "credentials.txt",
            }
            for actual, wanted in expected.items():
                self.assertEqual(actual, wanted)

    def test_override_accepts_forward_slashes_on_every_platform(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            slashy = str(temp_dir).replace("\\", "/")
            os.environ[profile_paths.ENV_VAR] = slashy
            importlib.reload(profile_paths)
            self.assertEqual(profile_paths.profile_root(), Path(temp_dir))
            self.assertEqual(profile_paths.profile_json(), Path(temp_dir) / "profile.json")

    def test_resolving_and_importing_create_no_directories(self):
        with tempfile.TemporaryDirectory() as base:
            root = Path(base) / "not-created"
            os.environ[profile_paths.ENV_VAR] = str(root)
            importlib.reload(profile_paths)
            for helper in (
                profile_paths.profile_root,
                profile_paths.profile_json,
                profile_paths.resume_dir,
                profile_paths.answers_path,
                profile_paths.companies_md,
                profile_paths.legal_blockers,
                profile_paths.current_dir,
                profile_paths.archive_dir,
                profile_paths.tracker_path,
                profile_paths.generated_resumes,
                profile_paths.generated_cover_letters,
                profile_paths.state_path,
                profile_paths.events_path,
                profile_paths.lock_path,
                profile_paths.vault_path,
            ):
                helper()
            self.assertFalse(root.exists())

            env = {**os.environ, profile_paths.ENV_VAR: str(root),
                   "PYTHONDONTWRITEBYTECODE": "1"}
            code = (
                "import sys; sys.path.insert(0, 'scripts/runtime'); "
                "import _common, profile_paths; "
                "assert _common.PROFILE == profile_paths.profile_root()"
            )
            result = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env,
                                    capture_output=True, text=True, check=False)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse(root.exists())

    def test_common_paths_default_under_my_profile_without_legacy_fallback(self):
        import _common
        importlib.reload(profile_paths)
        importlib.reload(_common)
        self.assertEqual(_common.PROFILE, ROOT / "my_profile")
        self.assertEqual(_common.STATE_PATH, ROOT / "my_profile" / "runtime" / "state.json")
        self.assertEqual(_common.ANSWERS_PATH,
                         ROOT / "my_profile" / "career" / "answers" / "answers-bank.json")
        self.assertEqual(_common.TRACKER_PATH,
                         ROOT / "my_profile" / "applications" / "tracker" / "applications.xlsx")
        self.assertNotIn("data", _common.PROFILE.parts)


class TemporaryProfileIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.profile = Path(self.temp.name) / "profile"
        self.env = {
            **os.environ,
            profile_paths.ENV_VAR: str(self.profile),
            "PYTHONDONTWRITEBYTECODE": "1",
        }

    def tearDown(self):
        self.temp.cleanup()

    def test_answers_bank_uses_resolved_path_and_guides_first_setup(self):
        script = ROOT / "scripts" / "runtime" / "answers.py"
        legacy = ROOT / "data" / "profile" / "answers-bank.json"
        existed = legacy.exists()

        missing = run_script(script, "find", "Do you require sponsorship?", env=self.env)
        self.assertEqual(missing.returncode, 0, missing.stderr)
        payload = json.loads(missing.stdout)
        self.assertEqual(payload["matches"], [])
        self.assertIn("answers bank not found", payload["setup"])
        bank = self.profile / "career" / "answers" / "answers-bank.json"
        self.assertFalse(bank.exists())

        added = run_script(
            script, "add", "Do you now or will you in the future require sponsorship?", "Yes",
            env=self.env,
        )
        self.assertEqual(added.returncode, 0, added.stderr)
        self.assertTrue(bank.is_file())
        stored = json.loads(bank.read_text(encoding="utf-8"))
        self.assertEqual(stored["version"], 1)
        self.assertEqual(
            stored["answers"]["Do you now or will you in the future require sponsorship?"],
            "Yes",
        )

        found = run_script(script, "find", "Will you require visa sponsorship?", env=self.env)
        matches = json.loads(found.stdout)["matches"]
        self.assertEqual(matches[0]["answer"], "Yes")
        self.assertGreater(matches[0]["score"], 0)

        counted = run_script(script, "count", env=self.env)
        self.assertEqual(json.loads(counted.stdout), {"answers": 1})
        self.assertEqual(legacy.exists(), existed)

    def test_two_temporary_profiles_stay_isolated(self):
        script = ROOT / "scripts" / "runtime" / "answers.py"
        other_root = Path(self.temp.name) / "other-profile"
        other_env = {**self.env, profile_paths.ENV_VAR: str(other_root)}

        run_script(script, "add", "Willing to relocate?", "Yes", env=self.env)
        run_script(script, "add", "Willing to relocate?", "No", env=other_env)

        first = run_script(script, "find", "Willing to relocate?", env=self.env)
        second = run_script(script, "find", "Willing to relocate?", env=other_env)
        self.assertEqual(json.loads(first.stdout)["matches"][0]["answer"], "Yes")
        self.assertEqual(json.loads(second.stdout)["matches"][0]["answer"], "No")

    def test_tracker_uses_resolved_path(self):
        script = ROOT / "scripts" / "runtime" / "tracker.py"
        legacy = ROOT / "data" / "tracker"
        existed = legacy.exists()

        initialized = run_script(script, "init", env=self.env)
        self.assertEqual(initialized.returncode, 0, initialized.stderr)
        self.assertTrue(json.loads(initialized.stdout)["created"])
        workbook = self.profile / "applications" / "tracker" / "applications.xlsx"
        self.assertTrue(workbook.is_file())

        added = run_script(
            script, "add", "--company", "Fixture Motors", "--title", "ADAS Validation Engineer",
            "--job-id", "123", "--status", "Applied", "--match", "80", env=self.env,
        )
        self.assertEqual(added.returncode, 0, added.stderr)
        duplicate = run_script(
            script, "has-applied", "--company", "Fixture Motors", "--job-id", "123",
            env=self.env,
        )
        self.assertTrue(json.loads(duplicate.stdout)["applied"])
        summary = run_script(script, "summary", env=self.env)
        self.assertEqual(json.loads(summary.stdout)["total"], 1)
        self.assertEqual(legacy.exists(), existed)

    def test_checkpoint_runtime_uses_resolved_path(self):
        script = ROOT / "scripts" / "runtime" / "checkpoint.py"
        legacy = ROOT / "data" / "state"
        existed = legacy.exists()

        initialized = run_script(script, "init", env=self.env)
        self.assertEqual(initialized.returncode, 0, initialized.stderr)
        state_file = self.profile / "runtime" / "state.json"
        self.assertTrue(state_file.is_file())
        state = json.loads(state_file.read_text(encoding="utf-8"))
        state["search_cursor"]["company"] = "Fixture Motors"
        state["sweep"]["cursor"] = "Fixture Motors"
        state_file.write_text(json.dumps(state), encoding="utf-8")

        running = run_script(script, "set-mode", "running", env=self.env)
        self.assertEqual(running.returncode, 0, running.stdout + running.stderr)
        self.assertTrue((self.profile / "runtime" / "run.lock").is_file())

        validated = run_script(script, "validate", env=self.env)
        self.assertEqual(validated.returncode, 0, validated.stdout + validated.stderr)
        self.assertEqual(legacy.exists(), existed)

    def test_archive_uses_resolved_history_folders(self):
        script = ROOT / "scripts" / "runtime" / "archive.py"
        current = self.profile / "applications" / "history" / "current"
        applied = current / "Applied_Job"
        queued = current / "Queued_Job"
        applied.mkdir(parents=True)
        queued.mkdir()
        (applied / "confirmation_screenshot.png").touch()

        archived = run_script(script, env=self.env)
        self.assertEqual(archived.returncode, 0, archived.stderr)
        self.assertTrue(
            (self.profile / "applications" / "history" / "archive" / "Applied_Job").is_dir()
        )
        self.assertTrue(queued.is_dir())
        self.assertIn("moved: 1", archived.stdout)

    def test_creds_events_and_queue_use_resolved_profile(self):
        creds = ROOT / "scripts" / "runtime" / "creds.py"
        events = ROOT / "scripts" / "runtime" / "events.py"
        queue = ROOT / "scripts" / "runtime" / "queue.py"

        stored = run_script(
            creds, "set", "--key", "password", "--password-stdin",
            env=self.env, input_text="fixture-value\n",
        )
        self.assertEqual(stored.returncode, 0, stored.stderr)
        vault = self.profile / "secrets" / "credentials.txt"
        self.assertIn("password = fixture-value", vault.read_text(encoding="utf-8"))
        listed = run_script(creds, "list", env=self.env)
        self.assertTrue(json.loads(listed.stdout)["shared"]["has_password"])
        self.assertNotIn("fixture-value", listed.stdout)

        appended = run_script(
            events, "append", "applied", "--key", "fixture:1",
            "--data", '{"company":"Fixture Motors"}', env=self.env,
        )
        self.assertEqual(appended.returncode, 0, appended.stderr)
        self.assertTrue((self.profile / "runtime" / "events.jsonl").is_file())

        viewed = run_script(queue, "view", env=self.env)
        self.assertEqual(viewed.returncode, 0, viewed.stderr)
        self.assertTrue((self.profile / "runtime" / "queue.md").is_file())

    def test_match_score_scans_resolved_profile_and_not_legacy_data(self):
        script = ROOT / "scripts" / "tailoring" / "match_score.py"
        folder = self.profile / "applications" / "history" / "current" / "Fixture_Job"
        folder.mkdir(parents=True)
        (folder / "job-description.md").write_text("ADAS validation engineer", encoding="utf-8")
        result = run_script(script, env=self.env)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("total 0", result.stdout)

    def test_missing_profile_gives_setup_guidance_for_tailoring(self):
        code = (
            "import sys; "
            "sys.path.insert(0, 'scripts/runtime'); "
            "sys.path.insert(0, 'scripts/tailoring'); "
            "import gen; "
            "gen.profile_identity()"
        )
        result = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=self.env,
                                capture_output=True, text=True, check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Profile not found", result.stderr)
        self.assertIn("onboarding", result.stderr)
        self.assertFalse(self.profile.exists())

    def test_resume_and_tailoring_paths_use_resolved_profile(self):
        (self.profile / "career" / "resume").mkdir(parents=True)
        (self.profile / "profile.json").write_text(
            json.dumps({"identity": {"legal_name": "Fixture User"}}), encoding="utf-8",
        )
        base = self.profile / "career" / "resume" / "tailoring-base.json"
        base.write_text(
            json.dumps({"PROJECTS": {}, "EXPERIENCE": "", "EDUCATION": ""}),
            encoding="utf-8",
        )

        code = (
            "import json, sys; "
            "sys.path.insert(0, 'scripts/runtime'); "
            "sys.path.insert(0, 'scripts/tailoring'); "
            "import gen, verify_pdf; "
            "print(json.dumps({"
            "'name': verify_pdf.expected_name(), "
            "'verify_profile': str(verify_pdf.PROFILE_PATH), "
            "'gen_profile': str(gen.PROFILE_PATH), "
            "'base': str(gen.BASE_PATH), "
            "'apps': str(gen.APPS_DIR), "
            "'current': str(gen.CURRENT_APPS_DIR), "
            "'base_projects': gen.PROJECTS}))"
        )
        result = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=self.env,
                                capture_output=True, text=True, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["name"], "Fixture User")
        self.assertEqual(payload["verify_profile"], str(self.profile / "profile.json"))
        self.assertEqual(payload["gen_profile"], str(self.profile / "profile.json"))
        self.assertEqual(payload["base"], str(base))
        self.assertEqual(payload["apps"], str(self.profile / "applications"))
        self.assertEqual(payload["current"], str(
            self.profile / "applications" / "history" / "current"
        ))


if __name__ == "__main__":
    unittest.main()
