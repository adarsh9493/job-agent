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
from datetime import date, timedelta
from pathlib import Path
from unittest.mock import ANY, patch

ROOT = Path(__file__).resolve().parents[1]
for sub in ("scan", "runtime", "tailoring", "maintenance", "ui"):
    sys.path.append(str(ROOT / "scripts" / sub))

import support  # noqa: E402  (isolated data dir before any scripts import)

import archive
import answers
import checkpoint
import companies
import company_policy
import dry_run
import discovery
import fetch_jd
import fresh_scan
import file_ops
import gen
import jd_gates
import mail_read
import match_score
import server as ui_server
import sweep
import tracker
import verify_pdf
import apply as apply_flow
import finalize as finalize_module
import prepare_job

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
    "MORNING_REPORT.md",
    "NEEDS_MY_INPUT.md",
    "PREREQUISITES.md",
    "README.md",
    "SETUP.md",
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
    "config",
    "data",
    "docs",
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

    def test_readme_diagram_is_github_renderable(self):
        readme = read(ROOT / "README.md")
        self.assertIn("```mermaid", readme)
        self.assertIn("flowchart TD", readme)
        self.assertFalse((ROOT / "agent-block-diagram.md").exists())
        self.assertFalse((ROOT / "web" / "block-diagram.html").exists())

    def test_readme_contains_architecture_reference_tables(self):
        readme = read(ROOT / "README.md")
        for token in (
            "### Block reference", "| Block | Role | Key rule |", "Primary Orchestrator",
            "### Status and handoff rules", "| Situation | Tracker outcome |",
            "Ready for manual submission", "Manual Application Submission Needed",
            "### MCP scope", "| Server | Scope | Note |", "`gmail`", "`playwright`",
            "there is no 24/7 unattended mode",
        ):
            self.assertIn(token, readme)

    def test_removed_diagram_files_are_not_referenced(self):
        docs = ("README.md", "SETUP.md", "PREREQUISITES.md", "CHANGELOG.md")
        for name in docs:
            source = read(ROOT / name)
            self.assertNotIn("agent-block-diagram.md", source, name)
            self.assertNotIn("block-diagram.html", source, name)
        dashboard = read(ROOT / "web" / "index.html")
        server = read(ROOT / "scripts" / "ui" / "server.py")
        self.assertNotIn("block-diagram.html", dashboard)
        self.assertNotIn("block-diagram.html", server)
        self.assertNotIn("/agent-block-diagram", server)
        self.assertNotIn("DIAGRAM =", server)

    def test_single_click_launcher_is_the_only_launcher(self):
        launcher = read(ROOT / "start-ui.cmd")
        self.assertFalse((ROOT / "start-ui.sh").exists())
        self.assertIn("Start-Process", launcher)
        self.assertIn("-WindowStyle Hidden", launcher)
        self.assertIn("127.0.0.1", launcher)
        self.assertIn("scripts/ui/server.py", launcher)

    def test_ui_has_detailed_control_sections(self):
        html = read(ROOT / "web" / "index.html")
        for section in ("Search roles", "Prepared jobs", "Applied by agent",
                        "Applied manually", "Applied jobs"):
            self.assertIn(section, html)
        for removed in ("Session status", "Counters", "Working queue",
                        "Tracker snapshot", "Safety checks", "All stages",
                        "Sort by date"):
            self.assertNotIn(removed, html)

    def test_ui_has_exactly_three_requested_tabs(self):
        html = read(ROOT / "web" / "index.html")
        nav = re.search(r'<nav aria-label="Views">.*?</nav>', html, re.DOTALL)
        self.assertIsNotNone(nav)
        self.assertEqual(
            re.findall(r'data-view="([^"]+)"', nav.group(0)),
            ["search", "jobs", "dashboard"],
        )
        self.assertIn("Search jobs", nav.group(0))
        self.assertIn('id="appliedList"', html)
        self.assertIn('data-view="dashboard"', html)
        self.assertNotIn('data-view="overview"', html)
        self.assertNotIn('data-view="checks"', html)
        self.assertNotIn('<header class="topbar">', html)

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
        self.assertEqual([p.name for p in ROOT.glob("docs/*")], ["audits"])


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
        self.assertIn("`fresh_scan.py` only", rules)
        self.assertIn("scans all approved boards (`--all`)", rules)
        self.assertIn("never broad search", rules)
        self.assertIn("no adapter = unsearched", rules)
        self.assertIn("fresh_scan.py", search_skill)

    def test_discovery_never_promises_immediate_application(self):
        filters = read(ROOT / "agent" / "skills" / "job-search" / "reference" / "filters.md")
        self.assertNotIn("apply immediately", filters)
        self.assertIn("prepare immediately, then ask me per job", filters)
        self.assertIn("first-seen snapshot", filters)
        self.assertIn("30-day baseline", filters)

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
        self.assertIn("sponsorship silence passes", rules)
        self.assertIn("agent applies", rules)
        self.assertIn("presubmit.py", application_skill)
        self.assertIn("two-pass", application_skill)

    def test_browser_workflow_requires_one_page_and_explicit_close_handling(self):
        rules = " ".join(read(ROOT / "AGENTS.md").lower().split())
        session_skill = read(ROOT / "agent" / "skills" / "session-control" / "SKILL.md").lower()
        application_skill = read(ROOT / "agent" / "skills" / "application-fill" / "SKILL.md").lower()
        self.assertIn("one visible browser page only", rules)
        self.assertIn("never parallel pages", rules)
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
        self.assertIsNone(fresh_scan.in_scope("Senior ADAS Validation Engineer", "adas"))
        self.assertEqual(fresh_scan.in_scope("ADAS Validation Manager", "adas"), "manager")

    def test_rejects_product_software_engineering(self):
        self.assertIsNotNone(fresh_scan.in_scope("Software Engineer", "integration"))
        self.assertIsNone(fresh_scan.in_scope("Software Validation Engineer", "integration"))

    def test_keeps_verification_titled_roles(self):
        self.assertIsNone(fresh_scan.in_scope(
            "Senior/Staff Systems Engineer, Autonomy Verification", "autonomy"))
        self.assertIsNone(fresh_scan.in_scope("Verification Engineer, ADAS", "adas"))

    def test_role_focus_narrows_the_in_scope_pool(self):
        self.assertEqual(fresh_scan.in_scope(
            "Infotainment Software Verification Engineer", "adas"), "focus:adas")
        self.assertIsNone(fresh_scan.in_scope("Senior HIL Core Engineer", "hil"))
        self.assertIsNone(fresh_scan.in_scope("Autonomous Vehicle Test Engineer", "autonomy"))
        self.assertEqual(
            fresh_scan.in_scope("Senior HIL Core Engineer", "adas"), "focus:adas"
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
            "fresh_scan.py", "--company", "motional", "--focus", "adas", "--json"
        ]), contextlib.redirect_stdout(output):
            self.assertEqual(fresh_scan.main(), 0)
        payload = json.loads(output.getvalue().strip().splitlines()[-1])
        entry = payload["companies"][0]
        self.assertEqual(entry["key"], "motional")
        self.assertEqual(entry["status"], "ok")
        self.assertEqual(entry["fresh_total"], 1)
        self.assertEqual(entry["candidates"][0]["url"], "https://careers.example.com/job/1")


class DiscoveryTests(unittest.TestCase):
    """Part B: full scans, first-seen snapshots, staged gates, and honest coverage."""

    def test_full_scan_visits_every_approved_board_and_reports_coverage(self):
        companies = [
            {"key": "waymo", "name": "Waymo", "index": 1},
            {"key": "aurora", "name": "Aurora", "index": 2},
            {"key": "noadapter", "name": "No Adapter Co", "index": 3},
        ]
        calls = []
        completed = []

        def fake_scan(key, company, focus, max_days, baseline, blocked):
            calls.append(key)
            status = "no_adapter" if key == "noadapter" else "ok"
            return {"key": key, "company": company, "status": status,
                    "counts": {"found": 0, "title": 0, "fresh": 0}}

        with patch.object(fresh_scan, "approved_companies", return_value=companies), \
             patch.object(fresh_scan, "scan_company", side_effect=fake_scan):
            report = fresh_scan.scan_all(
                "ivi", 7, False,
                progress=lambda done, total, remaining, entry: completed.append(entry["key"]),
            )

        self.assertEqual(calls, ["waymo", "aurora", "noadapter"])
        self.assertEqual(report["mode"], "all")
        coverage = report["coverage"]
        self.assertEqual(coverage["approved"], 3)
        self.assertEqual(coverage["scanned"], 2)
        self.assertEqual(coverage["no_adapter"], 1)
        self.assertEqual(coverage["unscanned_ranked"][0]["company"], "No Adapter Co")
        self.assertEqual(set(completed), {"waymo", "aurora", "noadapter"})

    def test_baseline_is_not_complete_until_the_last_incremental_board(self):
        entry = {"key": "fixture", "company": "Fixture", "status": "no_adapter",
                 "counts": {"found": 0, "title": 0}, "candidates": [],
                 "ambiguous": [], "rejected": []}
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            with patch.object(discovery, "SNAPSHOT_PATH", root / "first-seen.json"), \
                 patch.object(discovery, "FUNNEL_PATH", root / "funnel.jsonl"), \
                 patch.object(discovery, "_save_state", return_value={"ok": True}):
                discovery.record_scan({
                    "run_id": "baseline-1", "baseline": True, "baseline_complete": False,
                    "companies": [entry],
                })
                self.assertTrue(discovery.needs_baseline())
                discovery.record_scan({
                    "run_id": "baseline-1", "baseline": True, "baseline_complete": True,
                    "companies": [{**entry, "key": "fixture-2", "company": "Fixture 2"}],
                })
                self.assertFalse(discovery.needs_baseline())

    def test_title_buckets_and_jd_required_for_ambiguous_oem_role(self):
        bucket, reason = fresh_scan.title_bucket(
            "ADAS Hardware Development and Validation Engineer", "adas")
        self.assertEqual((bucket, reason), ("ambiguous", "ambiguous-title"))

        posting = {
            "title": "ADAS Hardware Development and Validation Engineer",
            "location": "Detroit, MI", "posted": date.today().isoformat(),
            "url": "https://careers.example.com/jobs/42",
        }
        with patch.object(fresh_scan, "fetch_board", return_value=[posting]), \
             patch.object(fresh_scan.company_policy, "verdict_for",
                          return_value={"verdict": "in"}), \
             patch.object(fresh_scan.company_policy, "business_line", return_value="oem"):
            entry = fresh_scan.scan_company("generalmotors", "General Motors", "adas")

        self.assertEqual(entry["candidates"], [])
        self.assertEqual(len(entry["ambiguous"]), 1)
        self.assertTrue(entry["ambiguous"][0]["jd_required"])
        self.assertEqual(entry["ambiguous"][0]["jd_reason"], "ambiguous-title")

    def test_first_seen_unknown_date_qualifies_once_then_is_seen(self):
        posting = {
            "key": "waymo|123", "company": "Waymo", "company_key": "waymo",
            "title": "ADAS Validation Engineer", "posted": "", "age": None,
            "url": "https://careers.example.com/jobs/123", "job_id": "123",
            "freshness": "first-seen", "title_bucket": "in", "location": "Mountain View, CA",
        }
        entry = {"key": "waymo", "company": "Waymo", "status": "ok",
                 "counts": {"found": 1, "title": 1}, "candidates": [posting],
                 "ambiguous": [], "rejected": []}
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            with patch.object(discovery, "SNAPSHOT_PATH", root / "first-seen.json"), \
                 patch.object(discovery, "FUNNEL_PATH", root / "funnel.jsonl"), \
                 patch.object(discovery, "_save_state", return_value={"ok": True}), \
                 patch.object(discovery, "_duplicate", return_value=(False, False, "")), \
                 patch.object(discovery, "_company_gate", return_value=("pass", "", False)):
                first = discovery.record_scan({"run_id": "run-1", "companies": [entry]})
                second = discovery.record_scan({"run_id": "run-2", "companies": [entry]})

        self.assertEqual(len(first["candidates"]), 1)
        self.assertEqual(first["candidates"][0]["freshness"], "first-seen")
        self.assertEqual(second["candidates"], [])
        self.assertIn("seen-unknown-date", second["funnel"][0]["rejections"])

    def test_one_company_role_is_selected_and_the_rest_are_held(self):
        base = {
            "company": "Waymo", "company_key": "waymo", "posted": date.today().isoformat(),
            "freshness": "24h", "title": "ADAS Validation Engineer",
            "title_bucket": "in", "location": "Mountain View, CA",
        }
        first = {**base, "key": "waymo|1", "job_id": "1",
                 "url": "https://careers.example.com/jobs/1"}
        second = {**base, "key": "waymo|2", "job_id": "2", "title": "AV Test Engineer",
                  "url": "https://careers.example.com/jobs/2"}
        entry = {"key": "waymo", "company": "Waymo", "status": "ok",
                 "counts": {"found": 2, "title": 2}, "candidates": [first, second],
                 "ambiguous": [], "rejected": []}
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            with patch.object(discovery, "SNAPSHOT_PATH", root / "first-seen.json"), \
                 patch.object(discovery, "FUNNEL_PATH", root / "funnel.jsonl"), \
                 patch.object(discovery, "_save_state", return_value={"ok": True}) as saved, \
                 patch.object(discovery, "_duplicate", return_value=(False, False, "")), \
                 patch.object(discovery, "_company_gate", return_value=("pass", "", False)):
                result = discovery.record_scan({"run_id": "run-1", "companies": [entry]})

        self.assertEqual(len(result["candidates"]), 1)
        self.assertEqual(result["candidates"][0]["status"], "Ready to prepare")
        self.assertEqual(len(result["held"]), 1)
        self.assertEqual(result["held"][0]["status"], "Held: same company")
        self.assertEqual(saved.call_args.args[0]["held_roles"][0]["status"], "held")

    def test_duplicate_uses_job_id_and_url_but_not_title_alone(self):
        row = {"Company": "Waymo", "Job ID": "1234",
               "Job URL": "https://careers.example.com/jobs/1234?utm=1",
               "Job Title": "ADAS Validation Engineer", "Location": "Detroit, MI"}
        with patch.object(discovery, "_tracker_rows", return_value=[row]):
            self.assertEqual(discovery._duplicate(
                "Waymo", "Other title", "1234", "https://other.example/1", "CA"),
                (True, False, "duplicate-job-id"))
            self.assertEqual(discovery._duplicate(
                "Waymo", "Other title", "9999", "https://careers.example.com/jobs/1234", "CA"),
                (True, False, "duplicate-url"))
            self.assertEqual(discovery._duplicate(
                "Waymo", "ADAS Validation Engineer", "9999", "https://other.example/2",
                "Detroit, MI"), (False, True, "possible-duplicate"))

    def test_company_verdicts_are_recorded_once_and_ford_is_excluded(self):
        config = company_policy.load()
        self.assertIn("Ford Motor Company", company_policy.excluded_names(config))
        self.assertNotIn("Ford Motor Company", config["verdicts"])
        self.assertTrue(company_policy.verdict_for("Aptiv", config)["evidence"])
        self.assertTrue(company_policy.requires_role_check("Aptiv", config))
        self.assertEqual(len(company_policy.proposals(config)), 9)
        self.assertTrue(all(row["status"] == "proposal_only"
                            for row in company_policy.proposals(config)))

    def test_data_owned_remove_renumbers_the_approved_list(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            source = Path(temp_dir) / "companies.md"
            source.write_text(
                "| # | Company |\n|---|---|\n| 1 | Alpha |\n"
                "| 2 | Ford Motor Company |\n| 3 | Gamma |\n", encoding="utf-8"
            )
            with patch.object(companies, "build", return_value={"companies": []}):
                result = companies.remove("Ford Motor Company", path=source)
            rows = [line for line in source.read_text(encoding="utf-8").splitlines()
                    if re.match(r"^\| \d+ \|", line)]
        self.assertTrue(result["ok"])
        self.assertEqual(rows, ["| 1 | Alpha |", "| 2 | Gamma |"])

    def test_review_proposal_never_changes_rules(self):
        result = discovery.review_proposal({"company": "Waymo", "title": "Test Engineer",
                                            "reason": "not-ad-validation"})
        self.assertIn("No rule was changed", result["proposal"])
        self.assertEqual(result["writes"], [])

    def test_skip_is_persisted_and_survives_a_later_scan(self):
        entry = {
            "key": "waymo", "company": "Waymo", "status": "ok",
            "counts": {"found": 1, "title": 1}, "ambiguous": [], "rejected": [],
            "candidates": [{
                "key": "waymo|skip-1", "title": "ADAS Validation Engineer",
                "job_id": "skip-1", "url": "https://careers.example.com/jobs/skip-1",
                "posted": date.today().isoformat(), "age": 0, "freshness": "24h",
                "title_bucket": "in", "location": "Mountain View, CA",
            }],
        }
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            saved_state = {"skipped_candidates": []}

            def save_state(payload):
                saved_state.update(payload)
                return {"ok": True}

            with patch.object(discovery, "SNAPSHOT_PATH", root / "first-seen.json"), \
                 patch.object(discovery, "FUNNEL_PATH", root / "funnel.jsonl"), \
                 patch.object(discovery, "_save_state", side_effect=save_state), \
                 patch.object(discovery, "_state_value", return_value=[]), \
                 patch.object(discovery, "_tracker_rows", return_value=[]), \
                 patch.object(discovery.company_policy, "verdict_for",
                              return_value={"verdict": "in"}), \
                 patch.object(discovery.company_policy, "business_line", return_value="on-road-av"):
                discovery.record_scan({"run_id": "run-1", "companies": [entry]})
                skipped = discovery.record_skip({
                    "key": "waymo|skip-1", "company": "Waymo", "title": entry["candidates"][0]["title"],
                    "reason": "wrong-location",
                })

            self.assertTrue(skipped["ok"])
            self.assertEqual(saved_state["skipped_candidates"]["waymo|skip-1"]["reason"],
                             "wrong-location")
            funnel = json.loads((root / "funnel.jsonl").read_text(encoding="utf-8").splitlines()[-1])
            self.assertEqual(funnel["event"], "skip")
            self.assertEqual(funnel["key"], "waymo|skip-1")


class AnswerBankTests(unittest.TestCase):
    def test_code_lookup_uses_greenhouse_mail_alias(self):
        messages = [{"uid": "1", "from": "no-reply@us.greenhouse-mail.io",
                     "subject": "Security code for your application to Acme",
                     "date": "Wed, 02 Dec 2026 10:04:42 +0000"}]
        def search(domain, since, limit=10):
            return {"messages": messages} if domain == "greenhouse-mail.io" \
                else {"messages": []}

        with patch.object(apply_flow.mail_read, "search", side_effect=search) as lookup, \
             patch.object(apply_flow.mail_read, "read_body",
                          return_value={"body": "Your security code is 12345678."}):
            code, source = apply_flow._code_from_mail(
                {"company": "Acme", "url": "https://job-boards.greenhouse.io/acme/jobs/1"})
        self.assertTrue(code)
        self.assertEqual(len(code), 8)
        self.assertEqual(source, "greenhouse-mail.io")
        lookup.assert_any_call("greenhouse-mail.io", ANY, limit=10)

    def test_long_portal_label_matches_a_short_saved_question(self):
        long_label = ("Do you have any conflicts of interest that could affect your ability "
                      "to perform the duties of the role you are applying for at Scout Motors, "
                      "including financial interests held by you or your immediate family?")
        self.assertGreaterEqual(
            answers.score(long_label,
                          "Do you have any conflicts of interest that could affect your "
                          "ability to perform the duties of the role?"), 0.9)

    def test_bank_location_and_format_are_unchanged(self):
        path = ROOT / "data" / "profile" / "answers-bank.json"
        self.assertTrue(path.is_file())
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
        self.assertIn("version", payload)
        self.assertIsInstance(payload.get("answers"), dict)
        self.assertIn("data/", read(ROOT / ".gitignore"))


class JdGateTests(unittest.TestCase):
    """Cheap gates run first; JD-only gates make the final decision."""

    def test_sponsorship_silent_passes_and_exclusion_blocks(self):
        silence = jd_gates.evaluate("Build ADAS validation tools.", floor=120000)
        excluded = jd_gates.evaluate("No visa sponsorship available for this role.",
                                     floor=120000)
        self.assertTrue(silence["pass"])
        self.assertFalse(excluded["pass"])
        self.assertIn("sponsorship", excluded["reason"])

    def test_salary_blocks_only_when_the_stated_maximum_is_below_the_floor(self):
        low = jd_gates.evaluate("Base pay $90,000 - $110,000 per year.", floor=120000)
        silent = jd_gates.evaluate("Competitive compensation; range not listed.", floor=120000)
        self.assertFalse(low["pass"])
        self.assertIn("below floor", low["reason"])
        self.assertTrue(silent["pass"])

    def test_clearance_blocks_the_posting_as_ineligible(self):
        result = jd_gates.evaluate("Active secret clearance required.", floor=120000)
        self.assertFalse(result["pass"])
        self.assertFalse(result["legal_block"])
        self.assertIn("clearance", result["reason"])

    def test_ambiguous_title_uses_responsibility_section(self):
        development = "Responsibilities: design infotainment hardware and board schematics."
        validation = ("What you'll do: run HIL validation, test automation, and ADAS "
                      "verification on target hardware.")
        self.assertFalse(jd_gates.scope_decision("ambiguous", development)["pass"])
        self.assertTrue(jd_gates.scope_decision("ambiguous", validation)["pass"])


class UrlKeyTests(unittest.TestCase):
    """Query strings carry job ids on some boards and tracking noise on others."""

    def test_query_job_ids_stay_distinct(self):
        first = discovery._url_key("https://careers.withwaymo.com/jobs?gh_jid=8472088")
        second = discovery._url_key("https://careers.withwaymo.com/jobs?gh_jid=7964147")
        self.assertNotEqual(first, second)

    def test_tracking_parameters_do_not_split_one_job(self):
        plain = discovery._url_key("https://example.test/jobs/1")
        utm = discovery._url_key("https://example.test/jobs/1?utm_source=mail&utm_medium=email")
        gh = discovery._url_key("https://example.test/jobs/1?gh_src=abc123")
        self.assertEqual({plain, utm, gh}, {plain})

    def test_parameter_order_does_not_matter(self):
        first = discovery._url_key("https://example.test/jobs?jobId=7&site=us")
        second = discovery._url_key("https://example.test/jobs?site=us&jobId=7")
        self.assertEqual(first, second)


class DashboardMetricsTests(unittest.TestCase):
    """Dashboard counts must come from valid records, not raw workbook rows."""

    def test_canonical_metrics_exclude_mail_note_rows(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            workbook = root / "applications.xlsx"
            tracker.initialize(workbook)
            tracker.add("Example", "Applied Role", path=workbook, status="Applied")
            tracker.add("Example", "Prepared Role", path=workbook,
                        status="Ready for manual submission")
            tracker.add("No-reply", "Mail note", path=workbook,
                        status="Update on your application at Example (no-reply@example.com): "
                               "reviewed, not moving forward.")
            values = tracker.metrics(workbook, applications_dir=root / "current")

        self.assertEqual(values["raw_total"], 3)
        self.assertEqual(values["valid_records"], 2)
        self.assertEqual(values["excluded_note_rows"], 1)
        self.assertEqual(values["applied"], 1)
        self.assertEqual(values["prepared"], 1)

    def test_agent_manual_ready_and_skipped_counts_come_from_tracker_notes(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            workbook = root / "applications.xlsx"
            tracker.initialize(workbook)
            tracker.add("Example", "Agent Role", path=workbook, status="Applied",
                        notes="Applied by Agent")
            tracker.add("Example", "Manual Role", path=workbook, status="Applied",
                        notes="Applied manually")
            tracker.add("Example", "Skipped Role", path=workbook, status="Skipped")
            tracker.add("Example", "Ready Role", path=workbook,
                        status="Ready for manual submission")
            job = root / "current" / "Example_1"
            job.mkdir(parents=True)
            (job / "Job.md").write_text("role", encoding="utf-8")
            (job / "Example_1_Resume.pdf").write_bytes(b"%PDF")
            (job / "Example_1_CoverLetter.pdf").write_bytes(b"%PDF")
            values = tracker.metrics(workbook, applications_dir=root / "current")

        self.assertEqual(values["applied"], 2)
        self.assertEqual(values["agent_applied"], 1)
        self.assertEqual(values["manual_applied"], 1)
        self.assertEqual(values["skipped"], 1)
        self.assertEqual(values["ready"], 1)

    def test_legacy_applied_manual_rows_are_counted_and_totals_reconcile(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            workbook = root / "applications.xlsx"
            tracker.initialize(workbook)
            for index in range(78):
                tracker.add("Example", f"Legacy Role {index}", path=workbook,
                            status="Applied")
            for index in range(2):
                tracker.add("Example", f"Agent Role {index}", path=workbook,
                            status="Applied", notes="Applied by Agent")
            for index in range(5):
                tracker.add("Example", f"Manual Role {index}", path=workbook,
                            status="Applied - manual")
            values = tracker.metrics(workbook, applications_dir=root / "current")

        self.assertEqual(values["applied"], 85)
        self.assertEqual(values["agent_applied"], 2)
        self.assertEqual(values["manual_applied"], 5)
        self.assertEqual(values["unattributed_applied"], 78)
        self.assertEqual(values["agent_applied"] + values["manual_applied"]
                         + values["unattributed_applied"], values["applied"])

    def test_ui_metrics_endpoint_uses_the_canonical_helper(self):
        payload = {"ok": True, "prepared": 2, "applied": 40, "active": 8,
                   "interviews": 1, "offers": 0}
        result = subprocess.CompletedProcess((), 0, json.dumps(payload), "")
        with patch.object(ui_server, "run", return_value=result):
            response = ui_server.metrics_payload()
        self.assertEqual(response["metrics"], payload)

    def test_offline_discovery_fixture_matches_funnel_and_dashboard_records(self):
        result = dry_run.run_discovery_fixture()
        self.assertTrue(result["ok"])
        self.assertEqual(result["first_seen_unknown_date"], 1)
        self.assertEqual(result["ambiguous_jd_required"], 1)
        self.assertEqual(result["held_same_company"], 1)
        reasons = {row["company"]: row["rejections"] for row in result["funnel"]}
        self.assertEqual(reasons["Aptiv"]["duplicate-job-id"], 1)
        self.assertEqual(reasons["Fixture No Adapter"]["no-adapter"], 1)
        self.assertEqual(
            {key: result["dashboard_metrics"][key]
             for key in ("prepared", "applied", "active", "interviews", "offers")},
            {"prepared": 1, "applied": 1, "active": 1, "interviews": 0, "offers": 0},
        )
        self.assertEqual(result["dashboard_metrics"]["valid_records"], 2)
        self.assertEqual(result["dashboard_metrics"]["excluded_note_rows"], 1)


MAIL_SINCE = (date.today() - timedelta(days=5)).isoformat()


class JobMdTests(unittest.TestCase):
    """Part E4: Job.md carries the JD-decided fields and the posting."""

    def test_job_md_has_tier_terms_gaps_evidence_and_link(self):
        import prepare_job

        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir)
            prepare_job.write_job_md(folder, {
                "title": "ADAS Validation Engineer", "company": "Acme",
                "job_id": "1", "url": "https://x/1", "location": "Detroit, MI",
                "visa_sponsorship": "Not sure", "description": "Run HIL validation.",
                "tier": "Stretch", "matched": ["adas", "hil"],
                "gaps": ["sotif"], "evidence": ["HIL validation on ADAS ECUs."],
            }, 61)
            text = (folder / "Job.md").read_text(encoding="utf-8")

        for token in ("# ADAS Validation Engineer", "- Match Score: 61%", "- Tier: Stretch",
                      "- Matched: adas, hil", "- Gaps: sotif",
                      "- Visa Sponsorship: Not sure", "- Job Link: https://x/1",
                      "## JD evidence", "HIL validation on ADAS ECUs.",
                      "## Job Description"):
            self.assertIn(token, text)


class TailoringBatchTests(unittest.TestCase):
    """Part E3: one at a time, one failure does not stop the rest."""

    def test_batch_runs_in_order_and_records_a_failure_without_stopping(self):
        rows = [{"key": f"job-{i}", "company": f"C{i}", "title": f"T{i}",
                 "url": f"https://x/{i}"} for i in range(1, 4)]
        calls, stages = [], []

        def fake_start(row):
            calls.append(row["key"])
            if row["key"] == "job-2":
                return {"ok": False, "error": "missing master resume"}
            return {"ok": True, "key": f"folder-{row['key']}"}

        with patch.object(ui_server, "start_tailoring", side_effect=fake_start), \
             patch.object(ui_server, "_wait_tailoring", return_value="ready"), \
             patch.object(ui_server, "_set_stage",
                          side_effect=lambda **kw: stages.append(kw)):
            ui_server._TAILOR_BATCH.update({"running": True, "index": 0, "total": 3,
                                            "current": ""})
            ui_server._run_tailoring_batch(rows)

        self.assertEqual(calls, ["job-1", "job-2", "job-3"])
        self.assertEqual(len(stages), 1)
        self.assertEqual(stages[0]["candidate_key"], "job-2")
        self.assertIn("Needs attention:", stages[0]["error"])
        self.assertFalse(ui_server._TAILOR_BATCH["running"])

    def test_second_batch_is_rejected_while_running(self):
        with patch.object(ui_server, "_remaining_candidates", return_value=[{"key": "a"}]):
            ui_server._TAILOR_BATCH.update({"running": True})
            result = ui_server.start_tailoring_batch()
        ui_server._TAILOR_BATCH.update({"running": False})
        self.assertEqual(result["_status"], 409)
        self.assertEqual(result["error"], "tailoring already running")

    def test_remaining_candidates_skip_skipped_and_tailored_rows(self):
        rows = [{"key": "a"}, {"key": "b"}, {"key": "c"}]
        layout = {"a": "tailored", "b": "candidate", "c": "candidate"}
        with patch.object(ui_server, "_candidate_rows", return_value=rows), \
             patch.object(ui_server, "state_value", return_value={"c": {"skipped_at": "x"}}), \
             patch.object(ui_server, "_best_stage",
                          side_effect=lambda key, url="": {"stage": layout.get(key, "candidate")}):
            remaining = ui_server._remaining_candidates()
        self.assertEqual([row["key"] for row in remaining], ["b"])


class FailedBoardRetryTests(unittest.TestCase):
    """Part D4: POST /api/search/start with keys retries only boards that failed."""

    def _start(self, keys, health):
        with patch.object(ui_server, "search_plan",
                          return_value=[{"key": "waymo", "company": "Waymo"}]), \
             patch.object(ui_server, "state_value",
                          return_value={"board_health": health}):
            return ui_server.start_search(keys)

    def test_empty_keys_are_rejected(self):
        self.assertEqual(self._start(["", "  "], {})["error"], "empty board list")

    def test_unknown_key_is_rejected(self):
        self.assertEqual(self._start(["nope"], {"nope": "unreachable"})["error"],
                         "unknown board")

    def test_key_that_did_not_fail_is_rejected(self):
        self.assertEqual(self._start(["waymo"], {"waymo": "ok"})["error"],
                         "board is not currently failed")

    def test_failed_key_passes_validation(self):
        with patch.object(ui_server, "boot", return_value={"brief": {"mode": "stopped"}}), \
             patch.object(ui_server, "set_mode", return_value={"ok": False, "error": "stop here"}):
            result = self._start(["waymo"], {"waymo": "unreachable"})
        self.assertEqual(result["error"], "stop here")



class ScanFunnelCountTests(unittest.TestCase):
    """Part A2: rejection counts are true totals even though the sample is capped."""

    def _postings(self):
        rows = []
        for index in range(60):
            rows.append({"title": f"Accountant {index}", "location": "Austin, TX",
                         "posted": "2026-12-10", "url": f"https://fixture.test/a{index}"})
        for index in range(25):
            rows.append({"title": f"Test Engineer {index}", "location": "Berlin, Germany",
                         "posted": "2026-12-10", "url": f"https://fixture.test/b{index}"})
        for index in range(15):
            rows.append({"title": f"Validation Engineer {index}", "location": "Austin, TX",
                         "posted": "2020-01-01", "url": f"https://fixture.test/c{index}"})
        return rows

    def test_counts_are_true_totals_while_the_sample_stays_capped(self):
        with patch.object(fresh_scan, "BOARDS", {"fixture": [{"type": "fixture"}]}), \
             patch.object(fresh_scan, "BOARD_FIXES", {}), \
             patch.object(fresh_scan, "fetch_board", return_value=self._postings()):
            entry = fresh_scan.scan_company("fixture", "Fixture Co", "all", 7, False, False)

        self.assertEqual(entry["counts"]["found"], 100)
        self.assertEqual(entry["rejection_counts"],
                         {"no-tester-keyword": 60, "non-US": 25, "stale": 15})
        self.assertEqual(len(entry["rejected"]), 40)

    def test_funnel_row_carries_the_gate_counts(self):
        with patch.object(fresh_scan, "BOARDS", {"fixture": [{"type": "fixture"}]}), \
             patch.object(fresh_scan, "BOARD_FIXES", {}), \
             patch.object(fresh_scan, "fetch_board", return_value=self._postings()):
            entry = fresh_scan.scan_company("fixture", "Fixture Co", "all", 7, False, False)

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            with patch.object(discovery, "SNAPSHOT_PATH", root / "snapshot.json"), \
                 patch.object(discovery, "FUNNEL_PATH", root / "funnel.jsonl"), \
                 patch.object(discovery, "_save_state",
                              return_value={"ok": True, "output": ""}), \
                 patch.object(discovery, "_company_gate",
                              return_value=("pass", "", False)), \
                 patch.object(discovery, "_duplicate", return_value=(False, False, "")):
                result = discovery.record_scan({"run_id": "r1", "focus": "all",
                                                "baseline": True, "companies": [entry]})

        row = result["funnel"][0]
        self.assertEqual(row["rejection_counts"]["no-tester-keyword"], 60)
        self.assertEqual(row["rejection_counts"]["non-US"], 25)
        self.assertEqual(row["rejection_counts"]["stale"], 15)
        self.assertEqual(row["rejections"], row["rejection_counts"])


class StaleLockLogTests(unittest.TestCase):
    """Part A1: a check that changes nothing must not write a log line."""

    def test_ten_checks_in_a_stopped_session_write_no_log(self):
        state_path = ui_server.DATA / "state" / "state.json"
        payload = checkpoint.read_state(state_path)
        payload["mode"] = "stopped"
        checkpoint.write_state_atomically(state_path, payload)
        (ui_server.DATA / "state" / "run.lock").unlink(missing_ok=True)
        log = ui_server.DATA / "state" / "ui.log"
        before = log.read_text(encoding="utf-8") if log.exists() else ""

        results = []
        for _ in range(10):
            ui_server._REAP_AT[0] = 0.0
            results.append(ui_server._reap_stale_lock())

        after = log.read_text(encoding="utf-8") if log.exists() else ""
        self.assertTrue(all(result["reaped"] is False for result in results), results)
        self.assertEqual(after, before)


class MailReadTests(unittest.TestCase):
    """The mailbox reader must stay a one-domain + date-window query (hard rule 2)."""

    def test_query_uses_gmail_server_side_search_for_one_domain(self):
        query = mail_read.build_query("AshbyHQ.com", MAIL_SINCE)
        self.assertEqual(query["domain"], "ashbyhq.com")
        self.assertEqual(query["raw"], f"from:(@ashbyhq.com) after:{MAIL_SINCE.replace(chr(45), chr(47))}")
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
            result = mail_read.search("ashbyhq.com", MAIL_SINCE, 5, "me@example.com", "pw")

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
            (folder / "Job.md").write_text(
                "# ADAS Validation Engineer\n\n- Company: ACME\n- Job ID: 123\n"
                "- Job Link: https://careers.example.com/jobs/123\n- Match Score: 74%\n"
                "- Visa Sponsorship: Not sure\n", encoding="utf-8")
            (folder / "ACME_123_Resume.pdf").write_bytes(b"%PDF")
            (folder / "ACME_123_CoverLetter.pdf").write_bytes(b"%PDF")

            with patch.object(ui_server, "ROOT", root), \
                 patch.object(ui_server, "DATA", root / "data"), \
                 patch.object(ui_server, "tracker_summary", return_value={"summary": {}}), \
                 patch.object(ui_server, "tailoring_state", return_value={}), \
                 patch.object(ui_server, "apply_job_state", return_value={}), \
                 patch.object(ui_server, "job_stages", return_value={
                     "ACME_123": {"stage": "tailored", "folder": "ACME_123"}}):
                rows = ui_server.jobs()

            self.assertEqual(len(rows), 1)
            self.assertTrue(rows[0]["ready"])
            self.assertEqual(rows[0]["cover"], "ACME_123_CoverLetter.pdf")
            self.assertEqual(rows[0]["match"], 74)
            self.assertEqual(rows[0]["title"], "ADAS Validation Engineer")
            self.assertEqual(rows[0]["url"], "https://careers.example.com/jobs/123")

    def test_jobs_hide_closed_roles_and_keep_only_complete_folders(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            current = root / "data" / "applications" / "current"
            for index in range(15):
                folder = current / f"ACME_{index}"
                folder.mkdir(parents=True)
                (folder / "Job.md").write_text(
                    f"# ADAS Validation Engineer\n\n- Company: ACME\n- Job ID: {index}\n"
                    f"- Job Link: https://careers.example.com/jobs/{index}\n"
                    "- Match Score: 70%\n- Visa Sponsorship: Not sure\n", encoding="utf-8")
                (folder / f"ACME_{index}_Resume.pdf").write_bytes(b"%PDF")
                (folder / f"ACME_{index}_CoverLetter.pdf").write_bytes(b"%PDF")
            tracker = {"job_status": [
                {"company": "ACME", "job_id": "0", "status": "Rejected",
                 "reason": "closed", "title": "ADAS Validation Engineer"},
                {"company": "ACME", "job_id": "1", "status": "Interview",
                 "reason": "positive", "title": "ADAS Validation Engineer"},
            ]}
            stages = {f"ACME_{index}": {"stage": "tailored", "folder": f"ACME_{index}"}
                      for index in range(15)}
            with patch.object(ui_server, "ROOT", root), \
                 patch.object(ui_server, "DATA", root / "data"), \
                 patch.object(ui_server, "tracker_summary", return_value={"summary": tracker}), \
                 patch.object(ui_server, "tailoring_state", return_value={}), \
                 patch.object(ui_server, "apply_job_state", return_value={}), \
                 patch.object(ui_server, "job_stages", return_value=stages):
                rows = ui_server.jobs()

            self.assertEqual(len(rows), 14)
            self.assertNotIn("ACME_0", [row["key"] for row in rows])
            self.assertEqual(rows[0]["key"], "ACME_1")

    def test_search_config_and_apply_endpoints_are_wired(self):
        source = read(ROOT / "scripts" / "ui" / "server.py")
        for route in ("/api/search/profile", "/api/apply/start", "/api/apply/stop",
                      "/api/apply/answer", "/api/jobs/mark-manual"):
            self.assertIn(route, source)
        html = read(ROOT / "web" / "index.html")
        for token in ('id="applySelected"', 'id="manualSelected"', 'id="applyStop"',
                      "Agent apply (", "Mark applied manually (", "/api/apply/start",
                      "/api/jobs/mark-manual"):
            self.assertIn(token, html)
        config = json.loads((ROOT / "config" / "search-profile.json")
                            .read_text(encoding="utf-8"))
        keys = {row["key"] for row in config["focuses"]}
        self.assertIn("adas", keys)
        self.assertIn("automation", keys)
        self.assertIn("all", keys)

    def test_search_focus_is_saved_through_the_checkpoint(self):
        calls = []

        def fake_run(*args):
            calls.append(args)
            return subprocess.CompletedProcess(args, 0, "ok", "")

        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            (root / "data" / "state").mkdir(parents=True)
            with patch.object(ui_server, "ROOT", root), \
                 patch.object(ui_server, "DATA", root / "data"), \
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
        for path in ("/api/state", "/api/tracker", "/api/metrics", "/api/queue",
                     "/api/search", "/api/search/start", "/api/candidate/jd",
                     "/api/candidates/", "/api/candidate/review", "/api/focus",
                     "/api/validate", "/api/dry-run", "/api/health", "/api/live",
                     "/api/candidate/tailor", "/api/tailoring/start"):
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

    def test_search_snapshot_hides_candidates_skipped_in_saved_state(self):
        candidate = {"key": "waymo|skip-1", "company": "Waymo",
                     "title": "ADAS Validation Engineer"}
        last = {"at": "2026-12-01T10:00:00-05:00", "candidates": [candidate]}

        def state_value(path, default=None):
            if path == "last_search":
                return last
            if path == "skipped_candidates":
                return {"waymo|skip-1": {"reason": "wrong-location"}}
            return default

        with patch.object(ui_server, "boot", return_value={"brief": {}}), \
             patch.object(ui_server, "state_value", side_effect=state_value), \
             patch.object(ui_server, "search_focus", return_value="ivi"), \
             patch.object(ui_server, "search_plan", return_value=[]), \
             patch.object(ui_server.discovery, "funnel_summary", return_value={"events": []}), \
             patch.dict(ui_server._SEARCH_JOB, {"status": "idle", "candidates": []}):
            result = ui_server.search_snapshot()["search"]
        self.assertEqual(result["candidates"], [])

    def test_skip_success_hides_candidate_from_live_search_and_saved_snapshot(self):
        candidate = {"key": "waymo|skip-1", "company": "Waymo", "title": "Engineer"}
        saved = []

        def state_value(path, default=None):
            if path == "skipped_candidates":
                return {}
            if path == "last_search":
                return {"candidates": [candidate], "candidate_count": 1,
                        "summary": {"candidates": 1}}
            return default

        with patch.object(ui_server, "state_value", side_effect=state_value), \
             patch.object(ui_server, "save_state",
                          side_effect=lambda payload: (saved.append(payload), {"ok": True})[1]), \
             patch.dict(ui_server._SEARCH_JOB, {"candidates": [candidate]}):
            result = ui_server.skip_candidate_key("waymo|skip-1")

        self.assertTrue(result["ok"])
        self.assertEqual(ui_server._SEARCH_JOB["candidates"], [])
        skipped = saved[0]["skipped_candidates"]
        self.assertIn("waymo|skip-1", skipped)
        self.assertIn("skipped_at", skipped["waymo|skip-1"])
        self.assertEqual(saved[1]["last_search"]["candidates"], [])
        self.assertEqual(saved[1]["last_search"]["candidate_count"], 0)

    def test_skip_unknown_key_is_not_found(self):
        with patch.object(ui_server, "state_value", return_value={}):
            result = ui_server.skip_candidate_key("nope")
        self.assertEqual(result["_status"], 404)
        self.assertEqual(result["error"], "not found")

    def test_legacy_interrupted_scan_does_not_skip_boards_without_incremental_snapshots(self):
        rows = [
            {"company": "Waymo", "key": "waymo", "index": 1, "adapter": True,
             "blocked": False, "reason": ""},
            {"company": "Aurora", "key": "aurora", "index": 2, "adapter": True,
             "blocked": False, "reason": ""},
        ]
        with patch.object(ui_server, "boot", return_value={"brief": {"mode": "running"}}), \
             patch.object(ui_server, "state_value", return_value={
                 "status": "running", "resume_from": ["aurora"],
             }), \
             patch.object(ui_server, "search_focus", return_value="ivi"), \
             patch.object(ui_server, "search_plan", return_value=rows), \
             patch.object(ui_server.discovery, "needs_baseline", return_value=True), \
             patch.object(ui_server, "save_state", return_value={"ok": True}), \
             patch.object(ui_server, "threading") as threads, \
             patch.dict(ui_server._SEARCH_JOB, {"status": "idle"}):
            result = ui_server.start_search()
        self.assertEqual(result["companies"], ["Waymo", "Aurora"])
        self.assertEqual(threads.Thread.call_args.kwargs["args"][3], [])

    def test_state_value_returns_the_supplied_default_for_missing_fields(self):
        result = subprocess.CompletedProcess((), 0, "null\n", "")
        with patch.object(ui_server, "run", return_value=result):
            self.assertEqual(ui_server.state_value("held_roles", []), [])

    def test_new_search_opens_a_run_and_rejects_parallel_scans(self):
        rows = [{"company": "Aurora", "key": "aurora", "index": 4,
                 "adapter": True, "blocked": False, "reason": ""}]
        with patch.object(ui_server, "boot", return_value={"brief": {"mode": "stopped"}}), \
             patch.object(ui_server, "set_mode", return_value={"ok": True}) as opened, \
             patch.object(ui_server, "search_focus", return_value="ivi"), \
             patch.object(ui_server, "search_plan", return_value=rows), \
             patch.object(ui_server, "state_value", return_value={}), \
             patch.object(ui_server, "save_state", return_value={"ok": True, "output": "ok"}), \
             patch.object(ui_server.discovery, "needs_baseline", return_value=False), \
             patch.object(ui_server, "threading") as threads, \
             patch.dict(ui_server._SEARCH_JOB, {"status": "idle"}):
            result = ui_server.start_search()
        self.assertTrue(result["ok"])
        self.assertEqual(result["companies"], ["Aurora"])
        opened.assert_called_once_with("running")
        threads.Thread.assert_called_once()
        with patch.dict(ui_server._SEARCH_JOB, {"status": "running"}):
            self.assertFalse(ui_server.start_search()["ok"])

    def test_full_scan_persists_candidates_and_held_roles_without_cursor_batching(self):
        report = {
            "companies": [{"key": "aurora", "company": "Aurora", "status": "ok",
                           "counts": {"found": 1}}],
            "coverage": {"scanned": 1, "approved": 2},
        }
        recorded = {
            "ok": True,
            "candidates": [{"company": "Aurora", "title": "ADAS Validation Engineer"}],
            "held": [{"company": "Aurora", "title": "Held role"}],
            "funnel": [{"company": "Aurora", "found": 1}],
        }
        saved = []
        def fake_scan_all(*args, progress):
            progress(1, 1, [], report["companies"][0])
            return report

        with patch.object(ui_server.fresh_scan, "approved_companies",
                          return_value=[{"key": "aurora", "name": "Aurora"}]), \
             patch.object(ui_server.jd_scan, "scan_all",
                          side_effect=fake_scan_all) as scan_all, \
             patch.object(ui_server, "runtime_payload", return_value=recorded), \
             patch.object(ui_server, "save_state", side_effect=lambda payload: (
                 saved.append(payload), {"ok": True, "output": "ok"})[1]), \
             patch.dict(ui_server._SEARCH_JOB, {"status": "running", "candidates": []}):
            ui_server._run_full_scan("run-1", "ivi", False, [], {})
            job = dict(ui_server._SEARCH_JOB)

        scan_all.assert_called_once_with("ivi", 7, False, [], progress=ANY)
        self.assertEqual(job["status"], "done")
        self.assertEqual(job["candidates"], recorded["candidates"])
        self.assertEqual(job["held"], recorded["held"])
        self.assertEqual(job["funnel"], recorded["funnel"])
        final = saved[-1]["last_search"]
        self.assertEqual(final["candidate_count"], 1)
        self.assertEqual(final["coverage"], report["coverage"])
        self.assertEqual(final["resume_from"], [])

    def test_start_initializes_checkpoint_and_cursor_before_running(self):
        calls = []

        def fake_run(*args):
            calls.append(args)
            if args[0].endswith("sweep.py"):
                return subprocess.CompletedProcess(args, 0, '{"next":"Aurora","index":4}', "")
            return subprocess.CompletedProcess(args, 0, "ok", "")

        with tempfile.TemporaryDirectory() as temp_dir:
            with patch.object(ui_server, "ROOT", Path(temp_dir)), \
                 patch.object(ui_server, "DATA", Path(temp_dir) / "data"), \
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
                 patch.object(ui_server, "DATA", Path(temp_dir) / "data"), \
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

    def test_ui_has_live_run_and_applied_jobs_details(self):
        html = read(ROOT / "web" / "index.html")
        for token in (
            'id="modeDot"', 'id="modeText"', 'id="modeButton"',
            'id="agentCount"', 'id="manualCount"', 'id="appliedList"',
            'id="scanningFor"', 'id="scanSummary"', 'id="themeChips"',
            'id="jobsCount"', 'data-view="search"',
            'id="view-search"', 'id="scanNow"', 'id="scanStatus"',
            'id="candidates"',
        ):
            self.assertIn(token, html)
        for removed in ('id="statusBars"', 'id="modelValue"', 'id="interviewList"',
                        'id="stageFilter"', 'id="dashSearch"', 'id="dashSort"',
                        'id="scanFocus"'):
            self.assertNotIn(removed, html)

    def test_candidate_rows_have_the_requested_actions_and_explicit_skip(self):
        html = read(ROOT / "web" / "index.html")
        self.assertIn('id="tailoringStart"', html)
        self.assertIn("Proceed with tailoring", html)
        self.assertIn('button("Skip"', html)
        self.assertIn('el("a", "btn small official-link", "Official posting")', html)
        self.assertIn("await skipSearchCandidate(candidate, item);", html)
        self.assertIn("`/api/candidates/${encodeURIComponent(candidate.key)}/skip`", html)
        self.assertIn("candidate.matched.slice(0, 3)", html)
        self.assertIn("candidate.gaps.slice(0, 3)", html)
        self.assertIn("candidate.tier", html)
        self.assertNotIn("skip-reason", html)
        self.assertNotIn("startTailoring(candidate)", html)
        self.assertNotIn("Choose skip reason", html)
        self.assertNotIn('id="jdPanel"', html)

    def test_ui_uses_minimal_local_accessible_styles_and_live_metrics(self):
        html = read(ROOT / "web" / "index.html")
        for token in (
            "system-ui", ":focus-visible", "aria-live",
            "api(\"/api/metrics\")", "metricsResponse.metrics",
            'id="legalBadge"', "Proceed with tailoring", "Agent apply (",
            "Mark applied manually (", "Stop after current job", "--accent:#176b65",
            ".applied-summary", ".applied-row", "Applied by agent",
            ".badge.good", ".badge.warn",
            "brand-mark", "Private local workspace", ".page-heading",
            "Dashboard", "Proceed with tailoring", "id=\"tailoringStart\"",
            "function skipSearchCandidate(candidate, item)", "function waitForTailoring()",
            ".candidate-actions .posting-action",
            ".candidate-actions .skip-action", "function renderApplyState()",
            "function renderAnswerPanel()", "api(\"/api/live\")",
            "function jobStage(job)", "function renderAppliedJobs(rows)",
        ):
            self.assertIn(token, html)
        self.assertNotIn("cdnjs", html.lower())
        self.assertNotIn("linear-gradient", html)
        self.assertNotIn("box-shadow", html)
        self.assertNotIn("data-view=\"tracker\"", html)
        self.assertNotIn("I applied", html)
        self.assertNotIn("User apply", html)


class VisaEligibilityTests(unittest.TestCase):
    """Explicit citizenship, residency, clearance and sponsorship limits are skipped."""

    def test_restrictions_are_explicit(self):
        cases = {
            "US citizen only": "No sponsorship",
            "Must be a U.S. citizen": "No sponsorship",
            "Green card holders only": "No sponsorship",
            "Active secret clearance required": "No sponsorship",
            "This role is ITAR restricted": "No sponsorship",
            "We are unable to sponsor visas": "No sponsorship",
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                result = jd_gates.posting_screen(text)
                self.assertFalse(result["pass"])
                self.assertEqual(result["visa_sponsorship"], expected)

    def test_silence_is_kept_as_not_sure_and_explicit_offer_is_available(self):
        silent = jd_gates.evaluate("Build ADAS validation benches.", floor=120000)
        offered = jd_gates.evaluate("Visa sponsorship is available.", floor=120000)
        self.assertTrue(silent["pass"])
        self.assertEqual(silent["visa_sponsorship"], "Not sure")
        self.assertTrue(offered["pass"])
        self.assertEqual(offered["visa_sponsorship"], "Available")

    def test_scanner_drops_a_posting_that_states_a_citizenship_limit(self):
        posting = {"title": "ADAS Validation Engineer - US Citizen Only",
                   "location": "Detroit, MI", "posted": date.today().isoformat(),
                   "url": "https://careers.example.com/jobs/9"}
        with patch.object(fresh_scan, "fetch_board", return_value=[posting]):
            entry = fresh_scan.scan_company("motional", "Motional", "adas")
        self.assertEqual(entry["candidates"], [])
        self.assertIn("visa-ineligible",
                      [row["reason"] for row in entry["rejected"]])


class FocusTests(unittest.TestCase):
    def test_all_keyword_focus_is_available(self):
        self.assertIn("all", fresh_scan.ROLE_FOCI)
        self.assertIn("all", ui_server.SEARCH_FOCI)
        self.assertIn("all", checkpoint.SEARCH_FOCI)
        self.assertEqual(fresh_scan.DEFAULT_FOCUS, "adas")
        self.assertEqual(ui_server.DEFAULT_FOCUS, "adas")

    def test_legacy_ivi_focus_migrates_to_adas(self):
        migrated, changed = __import__("migrate_state").migrate_payload(
            {"schema_version": 1, "search_focus": "ivi"})
        self.assertTrue(changed)
        self.assertEqual(migrated["search_focus"], "adas")
        state = {"schema_version": 1, "search_focus": "everything"}
        state["mode"] = "stopped"
        self.assertIn("search_focus", " ".join(checkpoint.validate_state(state)))

    def test_scan_uses_only_the_selected_keyword(self):
        self.assertEqual(
            fresh_scan.in_scope("Senior HIL Core Engineer", "adas"), "focus:adas")
        self.assertIsNone(fresh_scan.in_scope("Senior HIL Core Engineer", "hil"))
        self.assertIsNone(fresh_scan.in_scope("ADAS Validation Engineer", "adas"))
        self.assertEqual(fresh_scan.in_scope("Powertrain Validation Engineer", "adas"),
                         "exclude:powertrain")
        self.assertEqual(fresh_scan.in_scope("Battery Test Engineer", "automation"),
                         "exclude:battery")


class TailoringFlowTests(unittest.TestCase):
    def test_prepare_writes_three_artifacts_only(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            current = root / "current"
            payload = {
                "company": "ACME", "title": "ADAS Validation Engineer",
                "url": "https://careers.example.com/jobs/123", "job_id": "123",
                "location": "Detroit, MI", "description": "Run HIL validation and test automation.",
                "visa_sponsorship": "Not sure",
            }
            folder = prepare_job.folder_name(payload["company"], payload["job_id"],
                                             payload["url"])

            def fake_build(*args, **kwargs):
                target = Path(args[0][-1])
                self.assertTrue((target / "tailoring.json").exists())
                (target / "Test_User_Resume.pdf").write_bytes(b"%PDF")
                (target / "Test_User_CoverLetter.pdf").write_bytes(b"%PDF")
                return subprocess.CompletedProcess(args[0], 0, "built", "")

            with patch.object(prepare_job, "CURRENT", current), \
                 patch.object(prepare_job.subprocess, "run", side_effect=fake_build), \
                 patch.object(prepare_job.match_score, "score_folder",
                              return_value=(77, [])):
                result = prepare_job.prepare(payload)

            target = current / folder
            self.assertTrue(result["ok"])
            self.assertEqual(result["score"], 77)
            self.assertEqual(sorted(path.name for path in target.iterdir()),
                             ["Job.md", "Test_User_CoverLetter.pdf", "Test_User_Resume.pdf"])
            job_text = (target / "Job.md").read_text(encoding="utf-8")
            self.assertIn("- Match Score: 77%", job_text)
            self.assertIn("- Visa Sponsorship: Not sure", job_text)
            self.assertIn(payload["url"], job_text)

    def test_double_click_is_rejected_while_tailoring(self):
        with patch.object(ui_server, "tailoring_state",
                          return_value={"ACME_1": {"status": "tailoring"}}), \
             patch.object(ui_server, "save_state") as saved, \
             patch.object(ui_server, "threading") as threads:
            result = ui_server.start_tailoring({
                "company": "ACME", "title": "ADAS Validation Engineer",
                "url": "https://careers.example.com/jobs/1", "job_id": "1"})
        self.assertTrue(result["already_running"])
        saved.assert_not_called()
        threads.Thread.assert_not_called()

    def test_already_archived_job_is_not_tailored_again(self):
        with patch.object(ui_server, "tailoring_state", return_value={}), \
             patch.object(ui_server, "_already_tailored", return_value=True), \
             patch.object(ui_server, "save_state") as saved, \
             patch.object(ui_server, "threading") as threads:
            result = ui_server.start_tailoring({
                "company": "ACME", "title": "ADAS Validation Engineer",
                "url": "https://careers.example.com/jobs/1", "job_id": "1"})
        self.assertTrue(result["already_tailored"])
        saved.assert_not_called()
        threads.Thread.assert_not_called()

    def test_retry_only_applies_to_an_error_card(self):
        with patch.object(ui_server, "tailoring_state",
                          return_value={"ACME_1": {"status": "ready"}}):
            self.assertFalse(ui_server.retry_tailoring("ACME_1")["ok"])
        with patch.object(ui_server, "tailoring_state",
                          return_value={"ACME_1": {"status": "error", "company": "ACME",
                                                  "title": "Role", "url": "https://x/1",
                                                  "job_id": "1"}}), \
             patch.object(ui_server, "start_tailoring",
                          return_value={"ok": True, "status": "queued"}) as start:
            self.assertTrue(ui_server.retry_tailoring("ACME_1")["ok"])
        start.assert_called_once()


class StageTests(unittest.TestCase):
    def _folders(self, root: Path, keys):
        current = root / "data" / "applications" / "current"
        for key in keys:
            folder = current / key
            folder.mkdir(parents=True)
            (folder / "Job.md").write_text(
                f"# Role {key}\n\n- Company: ACME\n- Job ID: {key}\n"
                f"- Job Link: https://x/{key}\n- Match Score: 70%\n", encoding="utf-8")
            (folder / f"{key}_Resume.pdf").write_bytes(b"%PDF")
            (folder / f"{key}_CoverLetter.pdf").write_bytes(b"%PDF")

    def test_two_tailored_jobs_are_on_jobs_and_not_search(self):
        candidates = [
            {"key": "acme|1", "company": "ACME", "title": "Role 1",
             "url": "https://x/ACME_1"},
            {"key": "acme|2", "company": "ACME", "title": "Role 2",
             "url": "https://x/ACME_2"},
        ]
        stages = {
            "acme|1": {"stage": "tailored", "folder": "ACME_1", "url": "https://x/ACME_1"},
            "acme|2": {"stage": "tailored", "folder": "ACME_2", "url": "https://x/ACME_2"},
            "ACME_1": {"stage": "tailored", "folder": "ACME_1", "url": "https://x/ACME_1"},
            "ACME_2": {"stage": "tailored", "folder": "ACME_2", "url": "https://x/ACME_2"},
        }
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            self._folders(root, ("ACME_1", "ACME_2"))
            with patch.object(ui_server, "ROOT", root), \
                 patch.object(ui_server, "DATA", root / "data"), \
                 patch.object(ui_server, "tracker_summary", return_value={"summary": {}}), \
                 patch.object(ui_server, "apply_job_state", return_value={}), \
                 patch.object(ui_server, "job_stages", return_value=stages):
                rows = ui_server.jobs()
            self.assertEqual({row["key"] for row in rows}, {"ACME_1", "ACME_2"})

        with patch.object(ui_server, "boot", return_value={"brief": {}}), \
             patch.object(ui_server, "job_stages", return_value=stages), \
             patch.object(ui_server, "state_value", side_effect=lambda path, default=None: (
                 {"candidates": candidates} if path == "last_search" else default)), \
             patch.object(ui_server, "search_plan", return_value=[]), \
             patch.object(ui_server.discovery, "funnel_summary", return_value={"events": []}), \
             patch.object(ui_server.discovery, "needs_baseline", return_value=False), \
             patch.dict(ui_server._SEARCH_JOB, {"status": "done", "candidates": []}):
            search = ui_server.search_snapshot()["search"]
        self.assertEqual(search["candidates"], [])

    def test_discovery_dedupes_against_current_and_old_folders(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            data = Path(temp_dir)
            folder = data / "applications" / "current" / "ACME_1"
            folder.mkdir(parents=True)
            (folder / "Job.md").write_text(
                "# Role\n\n- Company: ACME\n- Job ID: 123\n- Job Link: https://x/123\n",
                encoding="utf-8")
            with patch.object(discovery, "DATA", data):
                ids, urls = discovery._folder_jobs()
                duplicate = discovery._duplicate(
                    "ACME", "Role", "123", "https://x/123", "Detroit, MI")
            self.assertIn("123", ids)
            self.assertTrue(duplicate[0])
            self.assertEqual(duplicate[2], "duplicate-folder-job-id")

    def test_best_stage_prefers_tailored_over_a_stale_candidate_row(self):
        stages = {
            "acme|1": {"stage": "candidate", "url": "https://x/1"},
            "ACME_1": {"stage": "tailored", "folder": "ACME_1", "url": "https://x/1"},
        }
        with patch.object(ui_server, "job_stages", return_value=stages):
            best = ui_server._best_stage("acme|1", "https://x/1")
        self.assertEqual(best["stage"], "tailored")

    def test_jobs_disappear_when_the_stage_becomes_applied(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            self._folders(root, ("ACME_1",))
            stages = {"ACME_1": {"stage": "applied_agent", "folder": "ACME_1"}}
            with patch.object(ui_server, "ROOT", root), \
                 patch.object(ui_server, "DATA", root / "data"), \
                 patch.object(ui_server, "tracker_summary", return_value={"summary": {}}), \
                 patch.object(ui_server, "apply_job_state", return_value={}), \
                 patch.object(ui_server, "job_stages", return_value=stages):
                self.assertEqual(ui_server.jobs(), [])



class NearMissTests(unittest.TestCase):
    """Part 1: near misses are returned separately, sorted, and button-free."""

    def test_snapshot_sorts_candidates_and_keeps_near_misses_separate(self):
        rows = [
            {"key": "a", "company": "A", "title": "A", "tier": "Adjacent", "score": 60},
            {"key": "b", "company": "B", "title": "B", "tier": "Strong", "score": 58},
            {"key": "c", "company": "C", "title": "C", "tier": "Stretch", "score": 52},
            {"key": "d", "company": "D", "title": "D", "tier": "Adjacent", "score": 70},
        ]
        near = [{"key": "n1", "company": "N", "title": "N1", "score": 35},
                {"key": "n2", "company": "N", "title": "N2", "score": 38}]
        last = {"at": "2026-12-12T10:00:00-05:00", "status": "done", "run_id": "r",
                "candidates": rows, "candidate_count": 4, "near_misses": near}
        with patch.object(ui_server, "boot", return_value={"brief": {}}), \
             patch.object(ui_server, "state_value",
                          side_effect=lambda path, default=None: last if path == "last_search"
                          else default), \
             patch.object(ui_server, "search_plan", return_value=[]), \
             patch.object(ui_server, "job_stages", return_value={}), \
             patch.object(ui_server, "tailoring_state", return_value={}):
            snapshot = ui_server.search_snapshot()["search"]
        self.assertEqual([row["key"] for row in snapshot["candidates"]], ["b", "c", "d", "a"])
        self.assertEqual([row["key"] for row in snapshot["near_misses"]], ["n2", "n1"])

    def test_near_miss_section_is_read_only(self):
        html = read(ROOT / "web" / "index.html")
        start = html.index("function renderNearMisses")
        end = html.index("function tierClass")
        block = html[start:end]
        self.assertNotIn("button(", block)
        self.assertIn('id="nearMissSection"', html)
        self.assertIn("Just below threshold", html)
        # the tailoring count is built from candidates only
        render = html[html.index("function renderSearch"):html.index("function renderScanDetails")]
        self.assertIn("candidates.length", render)
        self.assertNotIn("near_misses.length", render)


class InteractionContractTests(unittest.TestCase):
    """Part G13 (static half): one Skip per Search row, no per-job actions on Jobs."""

    def test_search_rows_have_exactly_one_button_and_jobs_rows_none(self):
        html = read(ROOT / "web" / "index.html")
        search_block = html[html.index("function renderSearch"):html.index("function renderScanDetails")]
        self.assertEqual(search_block.count('button("'), 1)
        self.assertIn('button("Skip"', search_block)
        jobs_block = html[html.index("function renderJobs"):html.index("function renderConfirm")]
        self.assertNotIn("button(", jobs_block)
        self.assertNotIn("AGENT APPLY", html)
        self.assertNotIn("APPLIED MANUALLY", html)
        for element in ('id="applySelected"', 'id="manualSelected"'):
            self.assertIn(element, html)


class ApplyBatchTests(unittest.TestCase):
    """Part F: validation, event mapping and safe stop for the apply batch."""

    def _rows(self):
        return [{"key": "ACME_1", "company": "ACME", "title": "Role 1"},
                {"key": "ACME_2", "company": "ATLAS", "title": "Role 2"}]

    def test_start_requires_confirm_and_keys(self):
        self.assertEqual(ui_server.start_apply_batch(["ACME_1"], None)["_status"], 400)
        self.assertEqual(ui_server.start_apply_batch([], True)["_status"], 400)
        self.assertEqual(ui_server.start_apply_batch(["ACME_1"], False)["_status"], 400)

    def test_unknown_key_is_a_404(self):
        with patch.object(ui_server, "jobs", return_value=self._rows()), \
             patch.object(ui_server, "_current", return_value=Path("C:/nope")):
            self.assertEqual(ui_server.start_apply_batch(["NOPE"], True)["_status"], 404)

    def test_running_batch_returns_409(self):
        with patch.object(ui_server, "jobs", return_value=self._rows()), \
             patch.object(ui_server, "_current", return_value=Path("C:/nope")):
            ui_server._APPLY_BATCH["running"] = True
            result = ui_server.start_apply_batch(["ACME_1"], True)
        ui_server._APPLY_BATCH["running"] = False
        self.assertEqual(result["_status"], 409)
        self.assertEqual(result["error"], "apply batch already running")

    def test_events_map_to_badges_and_tracking(self):
        stages = []
        with patch.object(ui_server, "_set_apply") as set_apply, \
             patch.object(ui_server, "_set_stage",
                          side_effect=lambda **kw: stages.append(kw)):
            ui_server._apply_event("start", {"key": "ACME_1", "index": 1, "total": 2,
                                             "company": "ACME", "title": "Role 1"})
            ui_server._apply_event("captcha", {"key": "ACME_1"})
            ui_server._apply_event("needs_answer", {"key": "ACME_1", "questions": ["Sponsorship?"]})
            ui_server._apply_event("submitted", {"key": "ACME_1", "tracking_ok": True})
            ui_server._apply_event("dry_run", {"key": "ACME_1"})
            ui_server._apply_event("needs_attention", {"key": "ACME_1", "reason": "timeout"})
            ui_server._apply_event("finished", {})

        badges = [call.args[1].get("stage") for call in set_apply.call_args_list]
        self.assertEqual(badges, ["Applying", "Waiting for you (CAPTCHA)", "Needs your answer",
                                  "Submitted", "Dry run", "Needs attention"])
        self.assertEqual(stages[0]["stage"], "applied_agent")
        self.assertFalse(ui_server._APPLY_BATCH["running"])

    def test_mark_manual_uses_the_single_finalize_path(self):
        with patch.object(ui_server, "jobs", return_value=self._rows()), \
             patch.object(ui_server, "applied_manually",
                          side_effect=lambda key: {"ok": True, "status": "submitted"}) as manual:
            result = ui_server.mark_manual(["ACME_1", "ACME_2"])
        self.assertTrue(result["ok"])
        self.assertEqual([call.args[0] for call in manual.call_args_list],
                         ["ACME_1", "ACME_2"])

    def test_mark_manual_rejects_empty_and_unknown(self):
        self.assertEqual(ui_server.mark_manual([])["_status"], 400)
        with patch.object(ui_server, "jobs", return_value=self._rows()):
            self.assertEqual(ui_server.mark_manual(["NOPE"])["_status"], 404)

    def test_stop_requests_a_safe_stop_only_while_running(self):
        ui_server._APPLY_BATCH.update({"running": True, "stop_requested": False})
        result = ui_server.stop_apply_batch()
        self.assertTrue(result["stopping"])
        self.assertTrue(ui_server._APPLY_BATCH["stop_requested"])
        ui_server._APPLY_BATCH.update({"running": False, "stop_requested": False})
        self.assertFalse(ui_server.stop_apply_batch()["stopping"])


class ApplicationFlowTests(unittest.TestCase):
    def _job_folder(self, root: Path) -> Path:
        folder = root / "data" / "applications" / "current" / "ACME_1"
        folder.mkdir(parents=True)
        (folder / "Job.md").write_text(
            "# ADAS Validation Engineer\n\n- Company: ACME\n- Job ID: 1\n"
            "- Job Link: https://careers.example.com/jobs/1\n- Match Score: 74%\n"
            "- Visa Sponsorship: Not sure\n\n## Job Description\n\nRun HIL validation.\n",
            encoding="utf-8")
        (folder / "Test_User_Resume.pdf").write_bytes(b"%PDF resume")
        (folder / "Test_User_CoverLetter.pdf").write_bytes(b"%PDF cover")
        return folder

    def test_dry_run_apply_writes_review_and_never_submits(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = self._job_folder(Path(temp_dir))
            with patch.object(apply_flow.presubmit, "evaluate",
                              return_value={"ok": True, "submit": True}), \
                 patch.object(apply_flow, "_browser_submit",
                              return_value={"ok": True, "dry_run": True,
                                            "submitted": False,
                                            "reason": "stopped before Submit"}):
                result = apply_flow.run(folder, 74, dry_run=True)
            review = json.loads((folder / "review.json").read_text(encoding="utf-8"))
            self.assertTrue(result["dry_run"])
            self.assertFalse(result["submitted"])
            self.assertTrue(review["pass1"])
            self.assertTrue(review["pass2"])
            self.assertEqual(review["attachments"]["resume"], "Test_User_Resume.pdf")

    def test_presubmit_failure_needs_attention(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = self._job_folder(Path(temp_dir))
            with patch.object(apply_flow.presubmit, "evaluate",
                              return_value={"ok": False, "reason": "review missing",
                                            "check": "review"}):
                result = apply_flow.run(folder, 74, dry_run=True)
            self.assertFalse(result["ok"])
            self.assertTrue(result["needs_attention"])
            self.assertIn("review missing", result["reason"])

    def test_manual_finalize_records_tracker_state_and_archive(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            folder = self._job_folder(root)
            state_path = root / "data" / "state" / "state.json"
            checkpoint.initialize_state(state_path)
            checkpoint.save(state_path, {"job_stages": {
                "ACME_1": {"stage": "tailored", "folder": "ACME_1"}}})
            history = root / "data" / "applications" / "history"
            with patch.object(finalize_module, "STATE_PATH", state_path), \
                 patch.object(finalize_module, "HISTORY", history), \
                 patch.object(finalize_module, "CURRENT", folder.parent), \
                 patch.object(finalize_module.tracker, "update",
                              return_value={"ok": True, "row": 2}) as update, \
                 patch.object(finalize_module.tracker, "metrics", return_value={"applied": 1}):
                result = finalize_module.finalize(folder, "Manual", False)

            state = json.loads(state_path.read_text(encoding="utf-8"))
            self.assertTrue(result["ok"])
            self.assertFalse(folder.exists())
            self.assertTrue((history / "ACME_1").is_dir())
            self.assertEqual(state["application_records"]["ACME_1"]["applied_by"], "Manual")
            self.assertEqual(state["job_stages"]["ACME_1"]["stage"], "applied_manual")
            self.assertIn("Applied by Manual", update.call_args.kwargs["note"])

    def test_applied_manually_endpoint_runs_the_data_step(self):
        applied = []
        with patch.object(ui_server, "_find_job", return_value={
                "key": "ACME_1", "company": "ACME", "title": "Role",
                "url": "https://x/1", "match": 74, "ready": True}), \
             patch.object(ui_server, "_set_apply",
                          side_effect=lambda key, patch_value: applied.append(patch_value)), \
             patch.object(ui_server, "apply_job_state", return_value={}), \
             patch.object(ui_server, "_set_stage", return_value={"ok": True}), \
             patch.object(finalize_module, "finalize",
                          return_value={"ok": True}):
            result = ui_server.applied_manually("ACME_1")
        self.assertTrue(result["ok"])
        self.assertEqual(result["status"], "submitted")
        self.assertEqual(applied[0]["status"], "applying")
        self.assertEqual(applied[-1]["status"], "submitted")

    def test_agent_apply_guards_double_clicks_and_starts_a_worker(self):
        started = []
        with patch.object(ui_server, "_find_job", return_value={
                "key": "ACME_1", "company": "ACME", "title": "Role",
                "url": "https://x/1", "match": 74, "ready": True}), \
             patch.object(ui_server, "_ensure_running", return_value={"ok": True}), \
             patch.object(ui_server, "_set_apply",
                          side_effect=lambda key, patch_value: started.append(patch_value)), \
             patch.object(ui_server, "apply_job_state", return_value={}), \
             patch.object(ui_server.threading, "Thread") as thread:
            result = ui_server.start_agent_apply("ACME_1")
        self.assertTrue(result["ok"])
        self.assertEqual(result["status"], "applying")
        self.assertEqual(started[0]["status"], "applying")
        thread.assert_called_once()

        with patch.object(ui_server, "_find_job", return_value={"ready": True}), \
             patch.object(ui_server, "apply_job_state",
                          return_value={"ACME_1": {"status": "applying"}}):
            second = ui_server.start_agent_apply("ACME_1")
        self.assertTrue(second["already_running"])

    def test_scout_style_questions_are_answered_from_profile_and_bank(self):
        context = {
            "identity": {"location": "Farmington Hills, MI",
                         "linkedin": "https://linkedin.com/in/example"},
            "work": {"legally_authorized_to_work_us": True,
                     "requires_sponsorship": True, "status": "Work visa",
                     "visa_type": "H-1B"},
            "logistics": {"relocation": "Yes", "salary_floor": 120000,
                          "start_date": "2 weeks from offer"},
            "basics": {"how_did_you_hear": "Company career site"},
        }
        with patch.object(apply_flow.answers_bank, "find",
                          return_value=[{"answer": "Master's degree", "score": 1.0}]):
            self.assertEqual(apply_flow._answer_for(
                "What is the highest level of education you have completed?*",
                context, "Scout Motors"), "Master's degree")
        with patch.object(apply_flow.answers_bank, "find", return_value=[]):
            self.assertEqual(apply_flow._answer_for(
                "How many years of experience do you have in body interior testing, "
                "seating systems development, interior durability testing, or whole "
                "vehicle validation?*", context, "Scout Motors"), "7-10 years")
        self.assertEqual(apply_flow._answer_for(
            "Are you legally authorized to work in the United States?*",
            context, "Scout Motors"), "Yes")
        self.assertEqual(apply_flow._answer_for(
            "Do you currently require sponsorship for employment visa status?*",
            context, "Scout Motors"), "Yes")
        self.assertEqual(apply_flow._answer_for(
            "Which Scout Motors location are you closest to?*",
            context, "Scout Motors"), "Farmington Hills, MI")
        self.assertEqual(apply_flow._answer_for(
            "This role is based out of the Scout Motors location in Novi, Michigan. "
            "Employees must live within 60 miles. Select your situation:*",
            context, "Scout Motors"), "live within 60 miles")
        self.assertEqual(apply_flow._answer_for(
            "This role is based out of the Scout Motors location in Fremont, California. "
            "Employees must live within 60 miles. Select your situation:*",
            context, "Scout Motors"), "relocate")
        context["employers"] = ["Ford Motor Company", "Actalent", "Danlaw Inc."]
        context["current_employers"] = ["Ford Motor Company", "Actalent"]
        self.assertEqual(apply_flow._answer_for(
            "Do you currently work for Scout Motors?*", context, "Scout Motors"), "No")
        self.assertEqual(apply_flow._answer_for(
            "Are you currently employed by, or have you previously been employed by, "
            "Volkswagen Group or any of its subsidiaries?*",
            context, "Scout Motors"), "No")
        self.assertEqual(apply_flow._answer_for(
            "Do you currently work for Ford Motor Company?*",
            context, "Scout Motors"), "Yes")
        self.assertEqual(apply_flow._answer_for(
            "Are you a U.S. Citizen or Legal Permanent Resident?*",
            context, "Scout Motors"), "No")
        self.assertEqual(apply_flow._answer_for(
            "Are you a Citizen or Legal Permanent Resident of a different country?*",
            context, "Scout Motors"), "Yes")

    def test_agent_apply_retries_a_needs_attention_job(self):
        started = []
        with patch.object(ui_server, "_find_job", return_value={
                "key": "ACME_1", "company": "ACME", "title": "Role",
                "url": "https://x/1", "match": 74, "apply_status": "needs_attention"}), \
             patch.object(ui_server, "_ready_docs", return_value={"ready": True}), \
             patch.object(ui_server, "_ensure_running", return_value={"ok": True}), \
             patch.object(ui_server, "_set_apply",
                          side_effect=lambda key, patch_value: started.append(patch_value)), \
             patch.object(ui_server, "apply_job_state", return_value={
                 "ACME_1": {"status": "needs_attention"}}), \
             patch.object(ui_server.threading, "Thread") as thread:
            result = ui_server.start_agent_apply("ACME_1")
        self.assertTrue(result["ok"])
        self.assertEqual(started[0]["status"], "applying")
        thread.assert_called_once()

    def test_manual_and_agent_completion_reach_the_same_end_state(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            state_path = root / "data" / "state" / "state.json"
            checkpoint.initialize_state(state_path)
            checkpoint.save(state_path, {"job_stages": {
                "ACME_1": {"stage": "tailored", "folder": "ACME_1"},
                "ACME_2": {"stage": "tailored", "folder": "ACME_2"}}})
            history = root / "data" / "applications" / "history"
            results = {}
            for key, applied_by in (("ACME_1", "Manual"), ("ACME_2", "Agent")):
                folder = root / "data" / "applications" / "current" / key
                folder.mkdir(parents=True)
                (folder / "Job.md").write_text(
                    f"# Role {key}\n\n- Company: ACME\n- Job ID: {key}\n"
                    f"- Job Link: https://careers.example.com/jobs/{key}\n"
                    "- Match Score: 74%\n\n## Job Description\n\nText.\n",
                    encoding="utf-8")
                with patch.object(finalize_module, "STATE_PATH", state_path), \
                     patch.object(finalize_module, "HISTORY", history), \
                     patch.object(finalize_module, "CURRENT", folder.parent), \
                     patch.object(finalize_module.tracker, "update",
                                  return_value={"ok": True, "row": 2}), \
                     patch.object(finalize_module.tracker, "metrics",
                                  return_value={"applied": 1}):
                    results[key] = finalize_module.finalize(folder, applied_by, False)

            state = json.loads(state_path.read_text(encoding="utf-8"))
            manual = state["application_records"]["ACME_1"]
            agent = state["application_records"]["ACME_2"]
            self.assertTrue(results["ACME_1"]["ok"] and results["ACME_2"]["ok"])
            self.assertEqual(manual["status"], agent["status"])
            self.assertEqual(manual["company"], agent["company"])
            self.assertEqual(state["job_stages"]["ACME_1"]["stage"], "applied_manual")
            self.assertEqual(state["job_stages"]["ACME_2"]["stage"], "applied_agent")
            self.assertTrue((history / "ACME_1").is_dir())
            self.assertTrue((history / "ACME_2").is_dir())
            self.assertEqual(sorted(manual), sorted(agent))
            self.assertEqual(state.get("apply_jobs"), {})

    def test_bom_job_md_parses_in_every_reader(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            folder = Path(temp_dir) / "ACME_9"
            folder.mkdir(parents=True)
            (folder / "Job.md").write_bytes(
                "\ufeff# HIL Validation Engineer\n\n- Company: ACME\n- Job ID: 9\n"
                "- Job Link: https://careers.example.com/jobs/9\n- Match Score: 81%\n".encode())
            self.assertEqual(ui_server._job_meta(folder).get("title"), "HIL Validation Engineer")
            self.assertEqual(apply_flow.job_meta(folder).get("title"), "HIL Validation Engineer")
            self.assertEqual(finalize_module.job_meta(folder).get("title"),
                             "HIL Validation Engineer")
            self.assertEqual(ui_server._ready_docs(folder)["title"], "HIL Validation Engineer")

    def test_job_action_applied_routes_through_the_shared_finalize_path(self):
        with patch.object(ui_server, "_find_job", return_value={"key": "ACME_1"}):
            with patch.object(ui_server, "applied_manually",
                              return_value={"ok": True, "status": "submitted"}) as shared:
                result = ui_server.job_action("ACME_1", "applied")
        self.assertTrue(result["ok"])
        shared.assert_called_once_with("ACME_1")

    def test_agent_worker_finalizes_only_after_a_real_submit(self):
        statuses = []
        with patch.object(apply_flow, "run",
                          return_value={"ok": True, "submitted": True}), \
             patch.object(ui_server, "apply_job_state",
                          return_value={"ACME_1": {"match": 74}}), \
             patch.object(ui_server, "_set_apply",
                          side_effect=lambda key, patch_value: statuses.append(patch_value)), \
             patch.object(ui_server, "_set_stage", return_value={"ok": True}), \
             patch.object(finalize_module, "finalize",
                          return_value={"ok": True}) as finalizer, \
             patch.dict("os.environ", {}, clear=False):
            ui_server._run_agent_apply("ACME_1")
        finalizer.assert_called_once()
        self.assertEqual(statuses[-1]["status"], "submitted")

    def test_save_answers_persists_and_retries_apply(self):
        calls = []

        def fake_run(*args):
            calls.append(args)
            return subprocess.CompletedProcess(args, 0, "{}", "")

        with patch.object(ui_server, "_find_job", return_value={"key": "ACME_1"}), \
             patch.object(ui_server, "run", side_effect=fake_run), \
             patch.object(ui_server, "start_agent_apply",
                          return_value={"ok": True, "status": "applying"}) as started:
            result = ui_server.save_answers(
                "ACME_1", {"answers": {"Do you have relatives here?*": "No"}})
        self.assertTrue(result["ok"])
        self.assertEqual(result["saved"], 1)
        self.assertTrue(any(args[:2] == ("scripts/runtime/answers.py", "add")
                            and args[2] == "Do you have relatives here?"
                            and args[3] == "No" for args in calls))
        started.assert_called_once_with("ACME_1")

    def test_save_answers_rejects_an_empty_form(self):
        with patch.object(ui_server, "_find_job", return_value={"key": "ACME_1"}):
            result = ui_server.save_answers("ACME_1", {"answers": {"": ""}})
        self.assertFalse(result["ok"])

    def test_live_payload_keeps_cards_and_counts_fresh(self):
        with patch.object(ui_server, "jobs", return_value=[{"key": "ACME_1"}]), \
             patch.object(ui_server, "metrics_payload", return_value={"metrics": {"applied": 2}}), \
             patch.object(ui_server, "tailoring_state", return_value={}), \
             patch.object(ui_server, "apply_job_state", return_value={}):
            result = ui_server.live_payload()
        self.assertEqual(result["metrics"]["applied"], 2)
        self.assertEqual(result["jobs"], [{"key": "ACME_1"}])

    def test_new_routes_exist(self):
        source = read(ROOT / "scripts" / "ui" / "server.py")
        for route in ("/api/candidate/tailor", "/api/live", "/apply", "/manual", "/retry"):
            self.assertIn(route, source)
        html = read(ROOT / "web" / "index.html")
        self.assertIn("/api/tailoring/start", html)
        self.assertIn("/api/apply/start", html)
        self.assertIn("/api/jobs/mark-manual", html)
        self.assertIn("/api/apply/stop", html)


if __name__ == "__main__":
    unittest.main()
