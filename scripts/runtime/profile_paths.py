"""Resolve the single per-clone profile directory and its standard paths.

Default root: ``<repo>/my_profile``. Override with ``JOB_AGENT_PROFILE_DIR``.
Path resolution never creates directories; writers call ``mkdir`` only when writing.
"""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ENV_VAR = "JOB_AGENT_PROFILE_DIR"
DEFAULT_ROOT = ROOT / "my_profile"


def _normalise(value: str) -> Path:
    """Expand ~ and environment variables; Path handles both / and \\ on Windows."""
    return Path(os.path.expandvars(os.path.expanduser(value.strip())))


def profile_root() -> Path:
    override = os.environ.get(ENV_VAR, "").strip()
    return _normalise(override) if override else DEFAULT_ROOT


def profile_json() -> Path:
    return profile_root() / "profile.json"


def career_dir() -> Path:
    return profile_root() / "career"


def resume_dir() -> Path:
    return career_dir() / "resume"


def tailoring_base() -> Path:
    return resume_dir() / "tailoring-base.json"


def tailoring_content() -> Path:
    return resume_dir() / "tailoring-content.json"


def tailoring_jobs() -> Path:
    return resume_dir() / "tailoring-jobs"


def answers_dir() -> Path:
    return career_dir() / "answers"


def answers_path() -> Path:
    return answers_dir() / "answers-bank.json"


def preferences_dir() -> Path:
    return career_dir() / "preferences"


def companies_md() -> Path:
    return preferences_dir() / "companies.md"


def companies_json() -> Path:
    return preferences_dir() / "companies.json"


def legal_blockers() -> Path:
    return preferences_dir() / "legal-blockers.json"


def prior_applications() -> Path:
    return preferences_dir() / "prior-applications.md"


def applications_dir() -> Path:
    return profile_root() / "applications"


def history_dir() -> Path:
    return applications_dir() / "history"


def current_dir() -> Path:
    return history_dir() / "current"


def archive_dir() -> Path:
    return history_dir() / "archive"


def tracker_dir() -> Path:
    return applications_dir() / "tracker"


def tracker_path() -> Path:
    return tracker_dir() / "applications.xlsx"


def generated_dir() -> Path:
    return profile_root() / "generated"


def generated_resumes() -> Path:
    return generated_dir() / "resumes"


def generated_cover_letters() -> Path:
    return generated_dir() / "cover-letters"


def runtime_dir() -> Path:
    return profile_root() / "runtime"


def state_path() -> Path:
    return runtime_dir() / "state.json"


def hot_path() -> Path:
    return runtime_dir() / "hot.json"


def queue_md() -> Path:
    return runtime_dir() / "queue.md"


def events_path() -> Path:
    return runtime_dir() / "events.jsonl"


def lock_path() -> Path:
    return runtime_dir() / "run.lock"


def secrets_dir() -> Path:
    return profile_root() / "secrets"


def vault_path() -> Path:
    return secrets_dir() / "credentials.txt"
