"""Test isolation.

Import this module before any `scripts/` module. It points `JOB_AGENT_DATA_DIR` at a throwaway
directory, seeds the minimum fixtures the runtime expects, and blocks browser launches, so no
test can read or write the real `data/` folder or open the user's Chrome profile.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = Path(__file__).resolve().parent / "fixtures"

PROFILE = {
    "version": 1,
    "updated_at": "2026-01-01",
    "onboarding_complete": True,
    "application_mode": "manual",
    "identity": {
        "first_name": "Test",
        "last_name": "Candidate",
        "full_name": "Test Candidate",
        "email": "test.candidate@example.com",
        "phone": "555-0100",
        "location": "Ann Arbor, MI",
        "linkedin": "",
    },
    "logistics": {"salary_floor": 100000},
    "work_authorization": {"authorized": True, "requires_sponsorship": False},
    "eeo": {},
    "security": {},
    "exclusions": [],
    "targets": {},
    "cover_letter": {},
    "application_basics": {},
}

def _write_json(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def seed(data_dir: Path) -> None:
    """Create the smallest data tree the runtime needs; never touches the real data/."""
    if (data_dir / ".test-isolated").exists():
        return
    for name in ("state", "profile", "tracker", "vault"):
        (data_dir / name).mkdir(parents=True, exist_ok=True)
    for name in ("current", "history"):
        (data_dir / "applications" / name).mkdir(parents=True, exist_ok=True)
    (data_dir / "applications_old").mkdir(parents=True, exist_ok=True)
    (data_dir / "master").mkdir(parents=True, exist_ok=True)

    _write_json(data_dir / "profile" / "profile.json", PROFILE)
    _write_json(data_dir / "profile" / "answers-bank.json", {})
    _write_json(data_dir / "profile" / "legal-blockers.json", {})
    _write_json(data_dir / "profile" / "companies.json", {"companies": []})
    _write_json(data_dir / "profile" / "tailoring-base.json",
                {"PROJECTS": {}, "EXPERIENCE": "", "EDUCATION": ""})

    companies = FIXTURES / "companies.md"
    if companies.is_file():
        shutil.copyfile(companies, data_dir / "profile" / "companies.md")
    else:
        (data_dir / "profile" / "companies.md").write_text(
            "| Company | Status |\n|---|---|\n", encoding="utf-8")

    for sub in ("runtime", "scan", "tailoring", "ui", "maintenance"):
        helper = ROOT / "scripts" / sub
        if str(helper) not in sys.path:
            sys.path.append(str(helper))
    # Build the checkpoint with the runtime's own initializer, so the fixture keeps matching
    # the schema as the project grows.
    import checkpoint  # noqa: E402  (import after the env var is set)
    import tracker  # noqa: E402  (import after the env var is set)
    state_path = data_dir / "state" / "state.json"
    checkpoint.initialize_state(state_path)
    payload = checkpoint.read_state(state_path)
    payload.update({"apply_jobs": {}, "tailoring_jobs": {}})
    checkpoint.write_state_atomically(state_path, payload)
    tracker.initialize(data_dir / "tracker" / "applications.xlsx")

    (data_dir / ".test-isolated").write_text("temporary test data\n", encoding="utf-8")


def isolate() -> Path:
    configured = os.environ.get("JOB_AGENT_DATA_DIR")
    if configured:
        data_dir = Path(configured).resolve()
    else:
        data_dir = Path(tempfile.mkdtemp(prefix="job-agent-tests-"))
    data_dir.mkdir(parents=True, exist_ok=True)
    os.environ["JOB_AGENT_DATA_DIR"] = str(data_dir)
    os.environ.setdefault("JOB_AGENT_OTP_TIMEOUT", "1")
    seed(data_dir)
    return data_dir


DATA_DIR = isolate()


def _block_browser(*_args, **_kwargs):
    raise RuntimeError("browser launch is blocked in tests; patch the caller explicitly")


def _install_guards() -> None:
    try:
        import apply as apply_flow
    except ImportError:  # pragma: no cover - runtime path is added above
        return
    apply_flow._browser_submit = _block_browser


_install_guards()

BROWSER_TESTS = os.environ.get("JOB_AGENT_ALLOW_BROWSER_TESTS") == "1"
