"""Privacy and OpenCode-only contract tests.

Offline and fixture-only: nothing here reads a real profile, vault, or backup. The optional
personal-name scan takes the name from `JOB_AGENT_PERSONAL_NAME` so a real name is never
stored in the repository itself.
"""
from __future__ import annotations

import importlib.util
import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GITIGNORE = ROOT / ".gitignore"

REQUIRED_IGNORE_RULES = (
    "my_profile/",
    "data/",
    ".env",
    ".env.*",
    "*.pem",
    "*.key",
    "*.p12",
    "*.pfx",
    "id_rsa",
    "id_ed25519",
    ".ssh/",
)

IGNORE_SAMPLES = (
    "my_profile/profile.json",
    "my_profile/career/resume/master_resume.docx",
    "my_profile/career/resume/master-resume.docx",
    "my_profile/career/resume/tailoring-base.json",
    "my_profile/career/resume/resume-review.json",
    "my_profile/career/answers/answer_bank.json",
    "my_profile/career/answers/answers-bank.json",
    "my_profile/career/preferences/jobs.json",
    "my_profile/career/preferences/companies.md",
    "my_profile/career/preferences/legal-blockers.json",
    "my_profile/applications/history/applications.json",
    "my_profile/applications/history/current/Job/tailoring.json",
    "my_profile/applications/history/archive/Job/confirmation_screenshot.png",
    "my_profile/applications/tracker/tracker.xlsx",
    "my_profile/applications/tracker/applications.xlsx",
    "my_profile/generated/resumes/sample.pdf",
    "my_profile/generated/resumes/Job/Resume.pdf",
    "my_profile/generated/cover-letters/Job/CoverLetter.pdf",
    "my_profile/runtime/checkpoint.json",
    "my_profile/runtime/state.json",
    "my_profile/secrets/credentials.json",
    "my_profile/secrets/credentials.txt",
    "data/profile/answers-bank.json",
    "data/tracker/applications.xlsx",
    ".env",
    ".env.local",
    ".env.production",
    "deploy/server.pem",
    "deploy/server.key",
    "deploy/server.p12",
    "deploy/server.pfx",
    "credentials.json",
    ".ssh/id_rsa",
    "id_rsa",
    "id_ed25519",
)

LEGACY_HARNESS_PATHS = (
    ".claude",
    ".mcp.json",
    "CLAUDE.md",
    ".vscode/mcp.json",
    ".github/copilot-instructions.md",
    ".github/skills",
)

TEXT_SUFFIXES = {
    "", ".md", ".py", ".json", ".jsonc", ".txt", ".html",
    ".yml", ".yaml", ".toml", ".cfg", ".ini",
}

PERSONAL_EMAIL_DOMAINS = (
    "gmail.com",
    "googlemail.com",
    "yahoo.com",
    "outlook.com",
    "hotmail.com",
    "live.com",
    "icloud.com",
    "proton.me",
    "protonmail.com",
    "aol.com",
    "gmx.com",
)

EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@([A-Za-z0-9.-]+\.[A-Za-z]{2,})")
# Separators are character classes so this module never contains the literal path it hunts for.
ABSOLUTE_USER_PATH = re.compile(r"[A-Za-z]:[\\/]Users[\\/]|[\\/]Users[\\/]|[\\/]home[\\/]")

GIT_AVAILABLE = shutil.which("git") is not None and (ROOT / ".git").exists()


def tracked_files() -> list[Path]:
    completed = subprocess.run(
        ["git", "ls-files"], cwd=ROOT, capture_output=True, text=True, check=True
    )
    return [ROOT / line for line in completed.stdout.splitlines() if line]


def tracked_text_files() -> list[Path]:
    files = []
    for path in tracked_files():
        if path.suffix.lower() not in TEXT_SUFFIXES or not path.is_file():
            continue
        try:
            path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        files.append(path)
    return files


@unittest.skipUnless(GIT_AVAILABLE, "requires a git checkout")
class GitignoreTests(unittest.TestCase):
    def test_required_rules_are_present(self):
        rules = {
            line.strip()
            for line in GITIGNORE.read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        }
        missing = [rule for rule in REQUIRED_IGNORE_RULES if rule not in rules]
        self.assertEqual(missing, [], f"missing .gitignore rules: {missing}")

    def test_profile_root_is_protected_by_one_parent_rule(self):
        rules = [
            line.strip()
            for line in GITIGNORE.read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        ]
        self.assertEqual(rules.count("my_profile/"), 1)
        per_folder = [rule for rule in rules
                      if rule.startswith("my_profile/") and rule != "my_profile/"]
        self.assertEqual(per_folder, [], f"per-subfolder profile rules: {per_folder}")

    def test_rules_ignore_representative_personal_and_secret_paths(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            repo = Path(temp_dir)
            subprocess.run(
                ["git", "init", "-q"], cwd=repo, capture_output=True, check=True
            )
            shutil.copyfile(GITIGNORE, repo / ".gitignore")
            for rel in IGNORE_SAMPLES:
                path = repo / rel
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("fixture", encoding="utf-8")

            completed = subprocess.run(
                ["git", "check-ignore", *IGNORE_SAMPLES],
                cwd=repo,
                capture_output=True,
                text=True,
                check=False,
            )
            ignored = set(completed.stdout.splitlines())
            missed = [rel for rel in IGNORE_SAMPLES if rel not in ignored]
            self.assertEqual(missed, [], f"paths not ignored: {missed}")


@unittest.skipUnless(GIT_AVAILABLE, "requires a git checkout")
class PersonalDataTests(unittest.TestCase):
    def test_tracked_files_contain_no_personal_email_address(self):
        hits = []
        for path in tracked_text_files():
            text = path.read_text(encoding="utf-8")
            for match in EMAIL.finditer(text):
                if match.group(1).lower() in PERSONAL_EMAIL_DOMAINS:
                    hits.append(f"{path.relative_to(ROOT)}: {match.group(0)}")
        self.assertEqual(hits, [], f"personal email address in tracked files: {hits}")

    def test_no_profile_files_are_tracked(self):
        hits = [
            str(path.relative_to(ROOT)).replace("\\", "/")
            for path in tracked_files()
            if path.relative_to(ROOT).parts[:1] == ("my_profile",)
        ]
        self.assertEqual(hits, [], f"profile files are tracked: {hits}")

    def test_tracked_files_contain_no_absolute_user_paths(self):
        hits = []
        for path in tracked_text_files():
            for line_number, line in enumerate(
                path.read_text(encoding="utf-8").splitlines(), 1
            ):
                if ABSOLUTE_USER_PATH.search(line):
                    hits.append(f"{path.relative_to(ROOT)}:{line_number}")
        self.assertEqual(hits, [], f"local user path in tracked files: {hits}")

    def test_license_uses_a_project_level_copyright_holder(self):
        text = (ROOT / "LICENSE").read_text(encoding="utf-8")
        notices = [line for line in text.splitlines() if line.startswith("Copyright")]
        self.assertEqual(notices, ["Copyright (c) 2026 Job Agent contributors"])

    def test_review_checklist_uses_placeholder_filenames(self):
        text = (
            ROOT / "agent/skills/application-fill/reference/review-checklist.md"
        ).read_text(encoding="utf-8")
        names = set(re.findall(r'"([^"]+_(?:Resume|CoverLetter)\.pdf)"', text))
        self.assertEqual(
            names, {"First_Last_Resume.pdf", "First_Last_CoverLetter.pdf"}
        )

    def test_optional_scan_for_a_real_personal_name(self):
        name = os.environ.get("JOB_AGENT_PERSONAL_NAME", "").strip()
        if not name:
            self.skipTest("set JOB_AGENT_PERSONAL_NAME to scan tracked files for a real name")
        needle = name.lower()
        hits = [
            str(path.relative_to(ROOT))
            for path in tracked_text_files()
            if needle in path.read_text(encoding="utf-8").lower()
        ]
        self.assertEqual(hits, [], f"personal name in tracked files: {hits}")


@unittest.skipUnless(GIT_AVAILABLE, "requires a git checkout")
class OpenCodeOnlyTests(unittest.TestCase):
    def test_legacy_harness_paths_are_absent_from_the_worktree(self):
        present = [rel for rel in LEGACY_HARNESS_PATHS if (ROOT / rel).exists()]
        self.assertEqual(present, [], f"legacy harness paths still present: {present}")

    def test_legacy_harness_paths_are_not_tracked(self):
        tracked = [str(path.relative_to(ROOT)).replace("\\", "/") for path in tracked_files()]
        hits = [
            rel
            for rel in LEGACY_HARNESS_PATHS
            for path in tracked
            if path == rel or path.startswith(rel + "/")
        ]
        self.assertEqual(hits, [], f"legacy harness files still tracked: {hits}")

    def test_sync_script_generates_only_the_opencode_config(self):
        script = ROOT / "scripts" / "maintenance" / "sync_adapters.py"
        spec = importlib.util.spec_from_file_location("sync_adapters_under_test", script)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        generated = {path.name for path in module.render()}
        self.assertEqual(generated, {"opencode.jsonc"})

    def test_docs_describe_opencode_as_the_only_supported_environment(self):
        readme = (ROOT / "README.md").read_text(encoding="utf-8").lower()
        self.assertIn("opencode is the only supported", readme)
        for other in ("vs code", "copilot", "claude code"):
            self.assertNotIn(other, readme)


if __name__ == "__main__":
    unittest.main()
