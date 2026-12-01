"""Workflow contract tests.

These tests guard the OpenCode-only orchestrator contract and the unchanged
operational behavior. They run on fixtures only - never on real data/.
"""
import contextlib
import io
import json
import re
import runpy
import subprocess
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
for sub in ("scan", "runtime", "tailoring", "maintenance", "ui"):
    sys.path.insert(0, str(ROOT / "scripts" / sub))

import archive
import checkpoint
import fetch_jd
import fresh_scan
import file_ops
import gen
import mail_read
import match_score
import server as ui_server
import sweep
import tracker
import verify_pdf

SKILL_NAMES = {
    "application-fill",
    "company-research",
    "interview-prep",
    "job-search",
    "onboarding",
    "portal-login",
    "session-control",
    "tailoring",
    "tracker",
}

AGENT_MODES = {
    "orchestrator": "primary",
    "job-search": "subagent",
    "tailoring": "subagent",
    "apply-decision": "subagent",
    "data": "subagent",
    "feedback": "subagent",
    "interview-prep": "subagent",
}

ALLOWED_ROOT_FILES = {
    ".gitattributes",
    ".gitignore",
    "AGENTS.md",
    "CHANGELOG.md",
    "LICENSE",
    "PREREQUISITES.md",
    "README.md",
    "SETUP.md",
    "agent-block-diagram.md",
    "opencode.jsonc",
    "requirements.txt",
    "start-ui.cmd",
}
ALLOWED_ROOT_DIRS = {
    ".git",
    ".opencode",
    ".playwright-mcp",
    ".venv",
    "agent",
    "data",
    "scripts",
    "templates",
    "tests",
    "web",
}

LEGACY_HARNESS = re.compile(
    r"claude|copilot|vs code|vscode|codex|gemini|chatgpt",
    re.IGNORECASE,
)


def canonical_files():
    yield ROOT / "AGENTS.md"
    yield from sorted((ROOT / "agent" / "skills").rglob("*.md"))
    yield from sorted((ROOT / ".opencode" / "agent").glob("*.md"))


def read(path):
    return path.read_text(encoding="utf-8")


class LayoutTests(unittest.TestCase):
    def test_root_contains_only_allowlisted_entries(self):
        found_files = set()
        found_dirs = set()
        for entry in ROOT.iterdir():
            (found_dirs if entry.is_dir() else found_files).add(entry.name)

        self.assertEqual(found_files - ALLOWED_ROOT_FILES, set(), "unexpected root file")
        self.assertEqual(found_dirs - ALLOWED_ROOT_DIRS, set(), "unexpected root folder")

    def test_gitignore_keeps_personal_files_out(self):
        rules = read(ROOT / ".gitignore")
        for rule in (
            "data/", "secrets/", ".config/", ".gmail-mcp/", ".env", "*.pdf", "*.xlsx",
            "*.docx", "*.png", "*.key", "*.pem", "gcp-oauth.keys.json", "*oauth*.json",
            "*secret*.json",
        ):
            self.assertIn(rule, rules, rule)
        lines = [line.strip() for line in rules.splitlines() if line.strip()]
        self.assertNotIn("*.txt", lines, "blanket *.txt ignores legitimate text files")

    def test_agent_diagram_is_github_renderable(self):
        diagram = read(ROOT / "agent-block-diagram.md")
        self.assertIn("```mermaid", diagram)
        self.assertIn("flowchart TD", diagram)
        self.assertFalse((ROOT / "agent-block-diagram.html").exists())

    def test_readme_embeds_the_canonical_diagram(self):
        source = read(ROOT / "README.md")
        canonical = read(ROOT / "agent-block-diagram.md")
        pattern = r"```mermaid\r?\n(.*?)\r?\n```"
        readme_match = re.search(pattern, source, re.DOTALL)
        canonical_match = re.search(pattern, canonical, re.DOTALL)
        self.assertIsNotNone(readme_match)
        self.assertIsNotNone(canonical_match)
        self.assertEqual(readme_match.group(1), canonical_match.group(1))

    def test_agent_diagram_has_a_local_readable_viewer(self):
        viewer = read(ROOT / "web" / "block-diagram.html")
        for token in (
            "Agent block diagram", "Primary Orchestrator", "job-search",
            "Data sub-agent", "gmail MCP", "playwright MCP",
        ):
            self.assertIn(token, viewer)
        self.assertNotIn("<script", viewer)
        self.assertNotIn("https://", viewer)
        dashboard = read(ROOT / "web" / "index.html")
        server = read(ROOT / "scripts" / "ui" / "server.py")
        self.assertIn('href="/block-diagram.html"', dashboard)
        self.assertIn('"/block-diagram.html"', server)

    def test_single_click_launcher_is_the_only_launcher(self):
        launcher = read(ROOT / "start-ui.cmd")
        self.assertFalse((ROOT / "start-ui.sh").exists())
        self.assertIn("Start-Process", launcher)
        self.assertIn("-WindowStyle Hidden", launcher)
        self.assertIn("127.0.0.1", launcher)
        self.assertIn("scripts/ui/server.py", launcher)

    def test_ui_has_detailed_control_sections(self):
        html = read(ROOT / "web" / "index.html")
        for section in (
            "Session status", "Session counters", "Working queue",
            "Tracker snapshot", "Prepared jobs", "Safety checks",
        ):
            self.assertIn(section, html)

    def test_ui_has_dashboard_tabs_and_kpis(self):
        html = read(ROOT / "web" / "index.html")
        for token in (
            'data-view="overview"', 'data-view="jobs"', 'data-view="checks"',
            'data-view="rules"', 'id="kpis"', 'id="readyBar"',
        ):
            self.assertIn(token, html)

    def test_canonical_skills_have_matching_names(self):
        skills = {
            path.name: path / "SKILL.md"
            for path in (ROOT / "agent" / "skills").iterdir()
            if path.is_dir()
        }
        self.assertEqual(set(skills), SKILL_NAMES)

        for folder_name, skill_file in skills.items():
            contents = read(skill_file)
            match = re.search(r"^name:\s*([a-z0-9-]+)\s*$", contents, re.MULTILINE)
            self.assertIsNotNone(match, f"{skill_file} has no valid skill name")
            self.assertEqual(match.group(1), folder_name)

    def test_one_instruction_source(self):
        """SKILL.md lives only under agent/skills; agent/ holds no Python."""
        ignored = {".venv", ".git", "data"}
        stray = [
            p for p in ROOT.rglob("SKILL.md")
            if not ignored & set(p.relative_to(ROOT).parts)
            and "agent" not in p.relative_to(ROOT).parts
        ]
        self.assertEqual(stray, [])
        self.assertEqual(list((ROOT / "agent").rglob("*.py")), [])
        self.assertEqual(list(ROOT.glob("skills")), [])
        self.assertEqual(list(ROOT.glob("docs")), [])


class OpenCodeTests(unittest.TestCase):
    def test_native_contract_passes(self):
        result = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "maintenance" / "check_opencode.py")],
            cwd=ROOT, capture_output=True, text=True, check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_agent_files_declare_modes_and_scope(self):
        files = sorted((ROOT / ".opencode" / "agent").glob("*.md"))
        self.assertEqual({p.stem for p in files}, set(AGENT_MODES))
        for path in files:
            text = read(path)
            self.assertIsNotNone(re.search(r"^description:\s*\S", text, re.MULTILINE), path.name)
            self.assertIn(f"mode: {AGENT_MODES[path.stem]}", text)
            if path.stem != "orchestrator":
                self.assertIn("mcp__playwright__*", text)

    def test_mcp_permissions_are_scoped(self):
        orchestrator = read(ROOT / ".opencode" / "agent" / "orchestrator.md")
        self.assertIn("single visible Playwright page", orchestrator)
        for name in ("job-search", "tailoring", "apply-decision", "data", "interview-prep"):
            self.assertIn("mcp__gmail__*", read(ROOT / ".opencode" / "agent" / f"{name}.md"), name)
        feedback = read(ROOT / ".opencode" / "agent" / "feedback.md")
        self.assertIn("never open, summarize or quote unrelated email", feedback.lower())

    def test_legacy_adapters_are_gone(self):
        for rel in ("CLAUDE.md", ".mcp.json", "agent/mcp.json", "scripts/maintenance/sync_adapters.py",
                    ".claude", ".github", ".vscode"):
            self.assertFalse((ROOT / rel).exists(), rel)

    def test_canonical_files_name_no_legacy_harness(self):
        for path in canonical_files():
            hits = LEGACY_HARNESS.findall(read(path))
            self.assertEqual(hits, [], f"{path.relative_to(ROOT)} names a legacy harness: {hits}")

    def test_targeted_jd_fetch_has_no_search_entry_point(self):
        self.assertEqual(fetch_jd.board_type("https://boards-api.greenhouse.io/x/jobs/1"), "greenhouse")
        self.assertEqual(
            fetch_jd.api_url("https://job-boards.greenhouse.io/acme/jobs/42", "greenhouse"),
            "https://boards-api.greenhouse.io/v1/boards/acme/jobs/42?content=true",
        )
        self.assertFalse(hasattr(fetch_jd, "search"))

    def test_apply_choices_are_validated(self):
        state = {
            "schema_version": checkpoint.SCHEMA_VERSION,
            "mode": "stopped",
            "queue": [], "current": {}, "apply_choices": {"job-1": "manual"},
            "search_cursor": {"company": "", "index": 0}, "sweep": {"cursor": ""},
            "applications_this_session": 0,
            "session_stats": {key: 0 for key in checkpoint.SESSION_COUNTERS},
        }
        self.assertEqual(checkpoint.validate_state(state), [])
        state["apply_choices"]["job-1"] = "unknown"
        self.assertTrue(any("apply_choices" in e for e in checkpoint.validate_state(state)))

    def test_job_md_is_canonical_for_scoring(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            (folder / "Job.md").write_text("adas validation", encoding="utf-8")
            (folder / "job-description.md").write_text("legacy", encoding="utf-8")
            self.assertEqual(match_score.find_jd(str(folder)), [str(folder / "Job.md")])

    def test_tracker_keeps_both_manual_statuses(self):
        self.assertIn("Ready for manual submission", tracker.STATUS_COLORS)
        self.assertIn("Manual Application Submission Needed", tracker.STATUS_COLORS)

    def test_ui_is_localhost_only(self):
        source = read(ROOT / "scripts" / "ui" / "server.py")
        self.assertIn('("127.0.0.1", port)', source)
        self.assertNotIn("0.0.0.0", source)


class PolicyTests(unittest.TestCase):
    def test_job_discovery_uses_scanner_and_browser_only_for_specific_application_attempts(self):
        rules = " ".join(read(ROOT / "AGENTS.md").lower().split())
        search_skill = " ".join(read(ROOT / "agent" / "skills" / "job-search" / "SKILL.md")
                                   .lower().split())
        self.assertIn("discover in the background with `fresh_scan.py` only", rules)
        self.assertIn("never browse for broad job search", rules)
        self.assertIn("no adapter means unsearched", rules)
        self.assertIn("fresh_scan.py", search_skill)

    def test_credential_reads_never_have_a_reveal_option(self):
        source = read(ROOT / "scripts" / "runtime" / "creds.py")
        portal = read(ROOT / "agent" / "skills" / "portal-login" / "SKILL.md").lower()
        self.assertNotIn('getter.add_argument("--reveal"', source)
        self.assertIn("masks the password", portal)
        self.assertIn("manually", portal)

    def test_application_submission_policy_matches_user_directives(self):
        rules = " ".join(read(ROOT / "AGENTS.md").lower().split())
        application_skill = " ".join(
            read(ROOT / "agent" / "skills" / "application-fill" / "SKILL.md").lower().split()
        )
        self.assertIn("apply when the posting is silent", rules)
        self.assertIn("agent applies", rules)
        self.assertIn("presubmit.py", application_skill)
        self.assertIn("two-pass", application_skill)

    def test_browser_workflow_requires_one_page_and_explicit_close_handling(self):
        rules = " ".join(read(ROOT / "AGENTS.md").lower().split())
        session_skill = read(ROOT / "agent" / "skills" / "session-control" / "SKILL.md").lower()
        application_skill = read(ROOT / "agent" / "skills" / "application-fill" / "SKILL.md").lower()
        self.assertIn("use one visible browser page only", rules)
        self.assertIn("never open parallel pages", rules)
        self.assertIn("never claim closure", rules)
        self.assertIn("close", session_skill)
        self.assertIn("same page", application_skill)

    def test_canonical_files_never_instruct_reading_large_data_files_whole(self):
        forbidden = (
            "read `data/state/state.json`",
            "read `data/profile/answers-bank.json`",
            "read `data/tracker/applications.xlsx`",
            "read `data/profile/companies.md`",
            "read `data/state/queue.md`",
            "load the tracker",
        )
        for path in canonical_files():
            text = " ".join(read(path).lower().split())
            for phrase in forbidden:
                self.assertNotIn(phrase, text, f"{path.relative_to(ROOT)} says to {phrase}")

    def test_session_control_documents_restart_safe_start_and_stop_checkpoints(self):
        contents = read(ROOT / "agent" / "skills" / "session-control" / "SKILL.md").lower()
        start, stop = contents.split("## stop", maxsplit=1)

        for requirement in ("migrate_state.py --apply", "tracker.py init", "validate", "state.json", "tracker", "legal blockers",
                            "sweep cursor", "reconcile"):
            self.assertIn(requirement, start)
        for requirement in ("exact company/job/form step", "remaining queue",
                            "session counters", "mode", "last_stop_at",
                            "validate --expected-mode stopped"):
            self.assertIn(requirement, stop)
        self.assertIn("checkpoint is valid and readable", start)


class CheckpointTests(unittest.TestCase):
    CHECKPOINT = {
        "schema_version": checkpoint.SCHEMA_VERSION,
        "mode": "running",
        "queue": [],
        "current": {},
        "search_cursor": {"company": "Stellantis", "index": 18},
        "sweep": {"cursor": "Stellantis"},
        "applications_this_session": 1,
        "session_stats": {"applied": 1, "failed": 0, "manual_needed": 1,
                          "queued": 0, "skipped": 31, "submitted": 1},
    }

    def test_validator_checks_cursor_and_session_counters(self):
        state = json.loads(json.dumps(self.CHECKPOINT))
        self.assertEqual(checkpoint.validate_state(state), [])
        self.assertEqual(
            checkpoint.validate_state(state, expected_mode="stopped"),
            ["mode is 'running'; expected 'stopped'"],
        )

        state["sweep"]["cursor"] = "Different Company"
        state["session_stats"]["submitted"] = -1
        errors = checkpoint.validate_state(state)
        self.assertIn("search_cursor.company and sweep.cursor must match", errors)
        self.assertIn("session_stats.submitted must be a non-negative integer", errors)

    def test_mode_transition_is_atomic_and_sets_timestamp(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "state.json"
            path.write_text(json.dumps(self.CHECKPOINT), encoding="utf-8")

            stopped = checkpoint.set_mode(path, "stopped")

            self.assertEqual(stopped["mode"], "stopped")
            self.assertTrue(stopped["last_stop_at"])
            self.assertEqual(
                checkpoint.validate_state(
                    checkpoint.read_state(path), expected_mode="stopped"
                ),
                [],
            )
            self.assertEqual(list(Path(temp_dir).glob("*.tmp")), [])

    def test_initialization_supports_first_run_without_overwrite(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "new" / "state.json"

            state = checkpoint.initialize_state(path)

            self.assertEqual(state["mode"], "stopped")
            self.assertEqual(state["schema_version"], checkpoint.SCHEMA_VERSION)
            self.assertEqual(state["queue"], [])
            self.assertEqual(state["search_cursor"]["company"], "")
            self.assertEqual(checkpoint.validate_state(state), [])
            with self.assertRaisesRegex(FileExistsError, "already exists"):
                checkpoint.initialize_state(path)

    def test_search_focus_is_validated(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            state = checkpoint.initialize_state(Path(temp_dir) / "state.json")
            state["search_focus"] = "ivi"
            self.assertEqual(checkpoint.validate_state(state), [])
            state["search_focus"] = "everything"
            self.assertIn("search_focus", " ".join(checkpoint.validate_state(state)))


class ScannerTests(unittest.TestCase):
    def test_keeps_senior_individual_contributors_and_rejects_managers(self):
        self.assertIsNone(fresh_scan.in_scope("Senior ADAS Validation Engineer"))
        self.assertEqual(fresh_scan.in_scope("ADAS Validation Manager"), "manager")

    def test_rejects_product_software_engineering(self):
        self.assertIsNotNone(fresh_scan.in_scope("Software Engineer"))
        self.assertIsNone(fresh_scan.in_scope("Software Validation Engineer"))

    def test_keeps_verification_titled_roles(self):
        self.assertIsNone(fresh_scan.in_scope("Senior/Staff Systems Engineer, Autonomy Verification"))
        self.assertIsNone(fresh_scan.in_scope("Verification Engineer, ADAS"))

    def test_role_focus_narrows_the_in_scope_pool(self):
        self.assertIsNone(fresh_scan.in_scope("Infotainment Software Verification Engineer", "ivi"))
        self.assertIsNone(fresh_scan.in_scope("Senior HIL Core Engineer", "hil"))
        self.assertIsNone(fresh_scan.in_scope("Autonomous Vehicle Test Engineer", "autonomy"))
        self.assertEqual(
            fresh_scan.in_scope("Senior HIL Core Engineer", "ivi"), "focus:ivi"
        )
        self.assertEqual(
            fresh_scan.in_scope("ADAS Validation Engineer", "autonomy"), "focus:autonomy"
        )
        self.assertEqual(fresh_scan.in_scope("ADAS Validation Engineer", "bad"), "invalid-focus")

    def test_requires_one_company_outside_probe_mode(self):
        result = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "scan" / "fresh_scan.py")],
            cwd=ROOT, capture_output=True, text=True, check=False,
        )
        self.assertEqual(result.returncode, 2)
        self.assertIn("--company is required", result.stderr)

    def test_successfactors_rss_feed_normalizes_title_location_and_date(self):
        feed = (ROOT / "tests" / "fixtures" / "successfactors_feed.xml").read_text(
            encoding="utf-8"
        )
        self.assertEqual(fresh_scan.parse_successfactors_rss(feed), [{
            "title": "ADAS Validation Engineer",
            "location": "Detroit, MI",
            "posted": "2026-10-26",
            "url": "https://jobs.example.com/role/123",
        }])

    def test_json_mode_returns_structured_candidates_for_the_ui(self):
        posted = date.today().isoformat()
        output = io.StringIO()
        with patch.object(fresh_scan, "fetch_board", return_value=[{
            "title": "ADAS Validation Engineer", "location": "Detroit, MI",
            "posted": posted, "url": "https://careers.example.com/job/1",
        }]), patch.object(sys, "argv", [
            "fresh_scan.py", "--company", "motional", "--json"
        ]), contextlib.redirect_stdout(output):
            self.assertEqual(fresh_scan.main(), 0)
        payload = json.loads(output.getvalue().strip().splitlines()[-1])
        entry = payload["companies"][0]
        self.assertEqual(entry["key"], "motional")
        self.assertEqual(entry["status"], "ok")
        self.assertEqual(entry["fresh_total"], 1)
        self.assertEqual(entry["candidates"][0]["url"], "https://careers.example.com/job/1")


class MailReadTests(unittest.TestCase):
    """The mailbox reader must stay a one-domain + date-window query (hard rule 2)."""

    def test_query_uses_gmail_server_side_search_for_one_domain(self):
        query = mail_read.build_query("AshbyHQ.com", "2026-11-09")
        self.assertEqual(query["domain"], "ashbyhq.com")
        self.assertEqual(query["raw"], "from:(@ashbyhq.com) after:2026/11/09")
        self.assertIn('FROM "@ashbyhq.com"', query["imap"])

    def test_query_rejects_wide_or_invalid_windows(self):
        with self.assertRaises(ValueError):
            mail_read.build_query("ashbyhq.com", "2026-01-01")
        with self.assertRaises(ValueError):
            mail_read.build_query("two domains.io", "2026-11-09")
        with self.assertRaises(ValueError):
            mail_read.build_query("notadomain", "2026-11-09")
        with self.assertRaises(ValueError):
            mail_read.build_query("", "2026-11-09")

    def test_search_never_enumerates_the_whole_inbox(self):
        calls = []

        class FakeIMAP:
            def login(self, user, password):
                return "OK", []

            def select(self, mailbox, readonly=False):
                self.readonly = readonly
                return "OK", []

            def uid(self, command, *args):
                calls.append((command, args))
                if command == "SEARCH":
                    return "OK", [b"11 22"]
                return "OK", [(b"meta", b"From: no-reply@ashbyhq.com\r\nSubject: Thanks\r\n"
                                         b"Date: Wed, 11 Nov 2026 17:37:31 +0000\r\n\r\n")]

            def logout(self):
                return "BYE", []

        with patch.object(mail_read, "_connect", return_value=FakeIMAP()):
            result = mail_read.search("ashbyhq.com", "2026-11-09", 5, "me@example.com", "pw")

        self.assertEqual(result["hits"], 2)
        self.assertEqual(result["messages"][0]["subject"], "Thanks")
        self.assertEqual(calls[0][0], "SEARCH")
        self.assertEqual(calls[0][1][1], "X-GM-RAW")


class SweepTests(unittest.TestCase):
    def test_recent_application_does_not_add_a_company_cooldown(self):
        with patch.object(sweep, "last_applied", return_value={"lucid": date(2026, 10, 25)}):
            with patch.object(sweep, "applied_keys", return_value={"lucid"}):
                with patch.object(sweep, "is_interview_blocked", return_value=(False, "")):
                    result = sweep.status("Lucid", today=date(2026, 10, 26))
        self.assertFalse(result["interview_blocked"])
        self.assertEqual(result["days"], 1)

    def test_contains_only_companies_from_the_approved_list(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            companies_file = Path(temp_dir) / "companies.md"
            companies_file.write_text(
                (ROOT / "tests" / "fixtures" / "companies.md").read_text(encoding="utf-8"),
                encoding="utf-8",
            )
            with patch.object(sweep, "last_applied", return_value={
                "targetautomotive": date(2026, 10, 20),
                "unlistedcompany": date(2026, 10, 25),
            }), patch.object(sweep, "applied_keys", return_value={
                "targetautomotive", "unlistedcompany",
            }), patch.object(sweep, "_state_sweep", return_value={}), patch.object(
                sweep, "is_interview_blocked", return_value=(False, "")
            ):
                entries = sweep.plan(
                    today=date(2026, 10, 26),
                    companies_file=str(companies_file),
                    cursor="Target Automotive",
                )
        self.assertEqual([entry["company"] for entry in entries], ["Target Automotive"])

    def test_keeps_ford_distinct_from_torc_and_honors_its_cursor(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            companies_file = Path(temp_dir) / "companies.md"
            companies_file.write_text(
                "| # | Company |\n|---|---|\n"
                "| 1 | Torc Robotics |\n"
                "| 2 | Ford Motor Company |\n",
                encoding="utf-8",
            )
            with patch.object(sweep, "last_applied", return_value={}), patch.object(
                sweep, "applied_keys", return_value=set()
            ), patch.object(sweep, "_state_sweep", return_value={}), patch.object(
                sweep, "is_interview_blocked", return_value=(False, "")
            ):
                entries = sweep.plan(
                    today=date(2026, 10, 27),
                    companies_file=str(companies_file),
                    cursor="Ford Motor Company",
                )
        self.assertEqual(
            [entry["company"] for entry in entries],
            ["Ford Motor Company", "Torc Robotics"],
        )


class TailoringTests(unittest.TestCase):
    def test_publish_file_handles_cross_drive_source_and_preserves_destination_on_failure(self):
        with tempfile.TemporaryDirectory() as source_dir, \
                tempfile.TemporaryDirectory(dir=ROOT) as destination_dir:
            source = Path(source_dir) / "resume.pdf"
            destination = Path(destination_dir) / "resume.pdf"
            source.write_bytes(b"verified-pdf")
            destination.write_bytes(b"old-pdf")

            file_ops.publish_file(source, destination)

            self.assertEqual(destination.read_bytes(), b"verified-pdf")
            self.assertFalse(source.exists())
            self.assertEqual(list(Path(destination_dir).glob("*.tmp")), [])

            source.write_bytes(b"replacement-pdf")
            with patch.object(file_ops.os, "replace", side_effect=OSError("publish failed")):
                with self.assertRaisesRegex(OSError, "publish failed"):
                    file_ops.publish_file(source, destination)
            self.assertEqual(destination.read_bytes(), b"verified-pdf")
            self.assertTrue(source.is_file())
            self.assertEqual(list(Path(destination_dir).glob("*.tmp")), [])

    def test_pdf_verification_enforces_length_name_and_token_checks(self):
        valid, errors = verify_pdf.verify_text("A" * 200 + " Jane Doe", "Jane Doe", 200)
        self.assertTrue(valid)
        self.assertEqual(errors, [])

        valid, errors = verify_pdf.verify_text("Jane Doe {{FULL_NAME}}", "Jane Doe", 1)
        self.assertFalse(valid)
        self.assertTrue(any("template tokens" in error for error in errors))

    def test_missing_local_tailoring_base_is_safe_for_fresh_setups(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            with patch.object(gen, "BASE_PATH", Path(temp_dir) / "missing.json"):
                self.assertEqual(
                    gen.load_tailoring_base(Path(temp_dir) / "missing.json"),
                    {"PROJECTS": {}, "EXPERIENCE": "", "EDUCATION": ""},
                )

    def test_invalid_local_tailoring_base_fails_explicitly(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            data_path = Path(temp_dir) / "tailoring-base.json"
            data_path.write_text(json.dumps({"PROJECTS": []}), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "Missing"):
                gen.load_tailoring_base(data_path)

    def test_job_config_loads_from_the_job_folder_only(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir) / "Lucid_ADAS_2026-10-31"
            folder.mkdir()
            config = {"key": "lucid_adas", "folder": folder.name, "summary": "real content"}
            (folder / "tailoring.json").write_text(json.dumps(config), encoding="utf-8")

            loaded = gen.load_job_config(folder)
            self.assertEqual(loaded["key"], "lucid_adas")
            self.assertEqual(loaded["summary"], "real content")

    def test_build_all_explains_when_no_local_configs_exist(self):
        stderr = io.StringIO()
        build_script = ROOT / "scripts" / "tailoring" / "build_all.py"
        with patch.object(gen, "job_keys", return_value=[]), \
                patch.object(sys, "argv", [str(build_script)]):
            with contextlib.redirect_stderr(stderr):
                with self.assertRaises(SystemExit) as result:
                    runpy.run_path(str(build_script), run_name="__main__")
        self.assertEqual(result.exception.code, 2)
        self.assertIn("No local tailoring configurations", stderr.getvalue())


class ArchiveTests(unittest.TestCase):
    def test_moves_only_folders_with_confirmation_evidence(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            current = Path(temp_dir) / "current"
            history = Path(temp_dir) / "history"
            applied = current / "Applied"
            queued = current / "Queued"
            applied.mkdir(parents=True)
            queued.mkdir()
            (applied / "confirmation_screenshot.png").touch()

            results = archive.archive_applied_folders(str(current), str(history))

            self.assertIn(("Applied", "moved", "confirmation_screenshot.png"), results)
            self.assertIn(("Queued", "left", ""), results)
            self.assertTrue((history / "Applied").is_dir())
            self.assertTrue(queued.is_dir())


class UiTests(unittest.TestCase):
    def test_jobs_include_cover_and_ready_state(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            folder = root / "data" / "applications" / "current" / "ACME_123"
            folder.mkdir(parents=True)
            (folder / "Job.md").write_text("role", encoding="utf-8")
            (folder / "ACME_123_Resume.pdf").write_bytes(b"%PDF")
            (folder / "ACME_123_CoverLetter.pdf").write_bytes(b"%PDF")

            with patch.object(ui_server, "ROOT", root), \
                 patch.object(ui_server, "tracker_summary", return_value={"summary": {}}):
                rows = ui_server.jobs()

            self.assertEqual(len(rows), 1)
            self.assertTrue(rows[0]["ready"])
            self.assertEqual(rows[0]["cover"], "ACME_123_CoverLetter.pdf")
            self.assertEqual(rows[0]["watch_reason"], "prepared")

    def test_jobs_hide_closed_roles_and_cap_the_list(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            current = root / "data" / "applications" / "current"
            for index in range(15):
                folder = current / f"ACME_{index}"
                folder.mkdir(parents=True)
                (folder / "Job.md").write_text("# ADAS Validation Engineer", encoding="utf-8")
            tracker = {"job_status": [
                {"company": "ACME", "job_id": "0", "status": "Rejected",
                 "reason": "closed", "title": "ADAS Validation Engineer"},
                {"company": "ACME", "job_id": "1", "status": "Interview",
                 "reason": "positive", "title": "ADAS Validation Engineer"},
            ]}
            with patch.object(ui_server, "ROOT", root), \
                 patch.object(ui_server, "tracker_summary", return_value={"summary": tracker}):
                rows = ui_server.jobs()

            self.assertEqual(len(rows), ui_server.JOB_LIMIT)
            self.assertNotIn("ACME_0", [row["key"] for row in rows])
            self.assertEqual(rows[0]["key"], "ACME_1")
            self.assertEqual(rows[0]["watch_reason"], "positive")

    def test_search_focus_is_saved_through_the_checkpoint(self):
        calls = []

        def fake_run(*args):
            calls.append(args)
            return subprocess.CompletedProcess(args, 0, "ok", "")

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            (root / "data" / "state").mkdir(parents=True)
            with patch.object(ui_server, "ROOT", root), \
                 patch.object(ui_server, "run", side_effect=fake_run):
                result = ui_server.set_focus("ivi")
                invalid = ui_server.set_focus("everything")

        self.assertTrue(result["ok"])
        self.assertEqual(result["focus"], "ivi")
        self.assertFalse(invalid["ok"])
        self.assertTrue(any(args[:3] == ("scripts/runtime/checkpoint.py", "save", "--file")
                            for args in calls))


    def test_ui_has_status_tracker_queue_and_check_endpoints(self):
        source = read(ROOT / "scripts" / "ui" / "server.py")
        for path in ("/api/state", "/api/tracker", "/api/queue", "/api/search",
                     "/api/search/start", "/api/focus", "/api/validate", "/api/dry-run"):
            self.assertIn(path, source)

    def test_search_snapshot_reads_saved_results_and_live_progress(self):
        last = {"at": "2026-11-30T12:00:00-05:00", "focus": "ivi",
                "candidate_count": 1, "unreachable": ["Tula"],
                "candidates": [{"company": "Aurora", "title": "ADAS Validation Engineer"}]}
        rows = [{"company": "Aurora", "key": "aurora", "index": 4,
                 "adapter": True, "blocked": False, "reason": ""}]
        with patch.object(ui_server, "boot", return_value={
                "brief": {"cursor": "Aurora", "next": "Aurora"}}), \
             patch.object(ui_server, "state_value", return_value=last), \
             patch.object(ui_server, "search_focus", return_value="ivi"), \
             patch.object(ui_server, "search_plan", return_value=rows), \
             patch.dict(ui_server._SEARCH_JOB, {"status": "done", "candidates": []}):
            snapshot = ui_server.search_snapshot()["search"]
        self.assertEqual(snapshot["last_run"]["focus"], "ivi")
        self.assertEqual(snapshot["candidates"][0]["company"], "Aurora")
        self.assertEqual(snapshot["batch"][0]["company"], "Aurora")
        self.assertNotIn("candidates", snapshot["last_run"])

    def test_new_search_opens_a_run_and_rejects_parallel_scans(self):
        rows = [{"company": "Aurora", "key": "aurora", "index": 4,
                 "adapter": True, "blocked": False, "reason": ""}]
        with patch.object(ui_server, "boot", return_value={"brief": {"mode": "stopped"}}), \
             patch.object(ui_server, "set_mode", return_value={"ok": True}) as opened, \
             patch.object(ui_server, "search_focus", return_value="all"), \
             patch.object(ui_server, "search_plan", return_value=rows), \
             patch.object(ui_server, "threading") as threads, \
             patch.dict(ui_server._SEARCH_JOB, {"status": "idle"}):
            result = ui_server.start_search()
        self.assertTrue(result["ok"])
        self.assertEqual(result["companies"], ["Aurora"])
        opened.assert_called_once_with("running")
        threads.Thread.assert_called_once()
        with patch.dict(ui_server._SEARCH_JOB, {"status": "running"}):
            self.assertFalse(ui_server.start_search()["ok"])

    def test_search_batch_persists_results_and_advances_the_cursor(self):
        batch = [{"company": "Aurora", "key": "aurora", "index": 4,
                  "adapter": True, "blocked": False, "reason": ""}]
        nxt = {"company": "Rivian", "key": "rivian", "index": 5,
               "adapter": True, "blocked": False, "reason": ""}
        saved = []

        def fake_run(*args):
            report = {"companies": [{"status": "ok", "candidates": [{
                "company": "aurora", "title": "ADAS Validation Engineer",
                "location": "Mountain View, CA", "posted": "2026-11-30",
                "url": "https://careers.example.com/1", "age": 0,
            }]}]}
            return subprocess.CompletedProcess(args, 0, json.dumps(report) + "\n", "")

        with patch.object(ui_server, "run", side_effect=fake_run), \
             patch.object(ui_server, "search_plan", return_value=batch + [nxt]), \
             patch.object(ui_server, "save_state",
                          side_effect=lambda payload: (saved.append(payload), {"ok": True, "output": "ok"})[1]), \
             patch.dict(ui_server._SEARCH_JOB, {"status": "running", "candidates": []}):
            ui_server._run_search_batch(batch, "all")
            job = dict(ui_server._SEARCH_JOB)

        self.assertEqual(job["status"], "done")
        self.assertEqual(saved[0]["last_search"]["candidate_count"], 1)
        self.assertEqual(saved[1]["sweep"]["cursor"], "Rivian")
        self.assertEqual(saved[1]["search_cursor"]["index"], 5)

    def test_start_initializes_checkpoint_and_cursor_before_running(self):
        calls = []

        def fake_run(*args):
            calls.append(args)
            if args[0].endswith("sweep.py"):
                return subprocess.CompletedProcess(args, 0, '{"next":"Aurora","index":4}', "")
            return subprocess.CompletedProcess(args, 0, "ok", "")

        with tempfile.TemporaryDirectory() as temp_dir:
            with patch.object(ui_server, "ROOT", Path(temp_dir)), \
                 patch.object(ui_server, "run", side_effect=fake_run), \
                 patch.object(ui_server, "boot", return_value={"brief": {}}):
                result = ui_server.set_mode("running")

        self.assertTrue(result["ok"])
        init = ("scripts/runtime/checkpoint.py", "init")
        setting = ("scripts/runtime/checkpoint.py", "set-mode", "running")
        self.assertIn(init, calls)
        self.assertIn(("scripts/runtime/state.py", "set", "search_cursor.company", "Aurora"), calls)
        self.assertIn(("scripts/runtime/state.py", "set", "search_cursor.index", "4"), calls)
        self.assertIn(("scripts/runtime/state.py", "set", "sweep.cursor", "Aurora"), calls)
        self.assertIn(setting, calls)
        self.assertLess(calls.index(init), calls.index(setting))
        self.assertLess(calls.index(("scripts/runtime/state.py", "set", "sweep.cursor", "Aurora")),
                        calls.index(setting))

    def test_mode_failure_surfaces_error_and_releases_lock(self):
        calls = []

        def fake_run(*args):
            calls.append(args)
            if args[0].endswith("sweep.py"):
                return subprocess.CompletedProcess(args, 0, '{"next":"Aurora","index":4}', "")
            if args[-1] == "running":
                return subprocess.CompletedProcess(args, 1, "", "ERROR: checkpoint invalid")
            return subprocess.CompletedProcess(args, 0, "ok", "")

        with tempfile.TemporaryDirectory() as temp_dir:
            with patch.object(ui_server, "ROOT", Path(temp_dir)), \
                 patch.object(ui_server, "run", side_effect=fake_run), \
                 patch.object(ui_server, "boot", return_value={"brief": {}}):
                result = ui_server.set_mode("running")

        self.assertFalse(result["ok"])
        self.assertIn("checkpoint invalid", result["error"])
        self.assertIn(("scripts/runtime/checkpoint.py", "release"), calls)

    def test_stop_releases_lock_even_when_already_stopped(self):
        calls = []

        def fake_run(*args):
            calls.append(args)
            return subprocess.CompletedProcess(args, 0, "Checkpoint valid", "")

        with patch.object(ui_server, "run", side_effect=fake_run), \
             patch.object(ui_server, "boot", return_value={"brief": {}}):
            result = ui_server.set_mode("stopped")

        self.assertTrue(result["ok"])
        self.assertIn(("scripts/runtime/checkpoint.py", "release"), calls)

    def test_state_payload_reports_configured_model_without_secrets(self):
        source = read(ROOT / "scripts" / "ui" / "server.py")
        self.assertIn("def configured_model", source)
        self.assertIn('"model": configured_model()', source)

        with tempfile.TemporaryDirectory() as temp_dir:
            config = Path(temp_dir) / "opencode.jsonc"
            config.write_text('{"$schema":"x","model":"opencode-go/kimi-k3"}', encoding="utf-8")
            self.assertEqual(
                ui_server._jsonc_model(config), "opencode-go/kimi-k3"
            )
            config.write_text('{\n// "model": "should-be-ignored"\n"mcp": {}\n}', encoding="utf-8")
            self.assertEqual(ui_server._jsonc_model(config), "")

    def test_ui_has_live_run_tracker_and_model_details(self):
        html = read(ROOT / "web" / "index.html")
        for token in (
            'id="runBanner"', 'elapsed.id = "runElapsed"', 'id="runMeta"',
            'id="trackerTiles"', 'id="statusBars"', 'id="statusGroups"',
            'data-view="tracker"', 'id="modelValue"', 'id="modelStatus"',
            'id="interviewCount"', 'id="interviewsOverview"', 'id="interviewsFull"',
            'id="pendingInterviewCount"', 'id="pendingInterviewsOverview"',
            'id="pendingInterviewsFull"', 'id="focusSelect"', 'id="jobsCount"',
            'data-view="search"', 'id="view-search"', 'id="newSearch"',
            'id="searchStatus"', 'id="searchCandidates"', 'id="searchFocusSelect"',
        ):
            self.assertIn(token, html)


if __name__ == "__main__":
    unittest.main()
