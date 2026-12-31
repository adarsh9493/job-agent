"""Resolve the single per-clone profile directory and its standard paths.

Default root: ``<repo>/my_profile``. Override with ``JOB_AGENT_PROFILE_DIR``.
Every helper accepts an optional explicit ``root`` for isolated tests or a future API/UI layer.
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
    return Path(os.path.expandvars(os.path.expanduser(str(value).strip())))


def profile_root(root: str | Path | None = None) -> Path:
    if root is not None:
        return _normalise(str(root))
    override = os.environ.get(ENV_VAR, "").strip()
    return _normalise(override) if override else DEFAULT_ROOT


def profile_json(root=None) -> Path:
    return profile_root(root) / "profile.json"


def career_dir(root=None) -> Path:
    # Legacy alias: the former career/ tree is consolidated under secrets/.
    return secrets_dir(root)


def resume_dir(root=None) -> Path:
    return profile_root(root) / "resume"


def user_preferences_dir(root=None) -> Path:
    return profile_root(root) / "user_preferences"


def user_preferences_path(root=None) -> Path:
    return user_preferences_dir(root) / "user_preferences.md"


def tailoring_base(root=None) -> Path:
    return resume_dir(root) / "tailoring-base.json"


def tailoring_content(root=None) -> Path:
    return resume_dir(root) / "tailoring-content.json"


def tailoring_jobs(root=None) -> Path:
    return resume_dir(root) / "tailoring-jobs"


def resume_review_artifact(root=None) -> Path:
    return resume_dir(root) / "resume-review.json"


def answers_dir(root=None) -> Path:
    return secrets_dir(root)


def answers_path(root=None) -> Path:
    # The Answer Bank is the user-edited text file in secrets/; it is the
    # single source of truth (see answer_bank_service txt adapter).
    return answers_dir(root) / "answer_bank.txt"


def questionnaire_progress_path(root=None) -> Path:
    return answers_dir(root) / "questionnaire-progress.json"


def profile_fact_approvals_path(root=None) -> Path:
    return answers_dir(root) / "profile-fact-approvals.json"


def preferences_dir(root=None) -> Path:
    return secrets_dir(root) / "preferences"


def companies_md(root=None) -> Path:
    return preferences_dir(root) / "companies.md"


def companies_json(root=None) -> Path:
    return preferences_dir(root) / "companies.json"


def legal_blockers(root=None) -> Path:
    return preferences_dir(root) / "legal-blockers.json"


def job_boards_path(root=None) -> Path:
    return preferences_dir(root) / "job-boards.json"


def job_search_dir(root=None) -> Path:
    return profile_root(root) / "job_search"


def job_application_guide_path(root=None) -> Path:
    return job_search_dir(root) / "JOB_APPLICATION.md"


def prior_applications(root=None) -> Path:
    return preferences_dir(root) / "prior-applications.md"


def applications_dir(root=None) -> Path:
    # Legacy alias: applications/ is obsolete; job folders live in job_search/.
    return job_search_dir(root)


def history_dir(root=None) -> Path:
    return job_search_dir(root)


def current_dir(root=None) -> Path:
    return job_search_current_dir(root)


def archive_dir(root=None) -> Path:
    return job_search_archive_dir(root)


def job_search_dir(root=None) -> Path:
    return profile_root(root) / "job_search"


def job_search_current_dir(root=None) -> Path:
    return job_search_dir(root) / "current"


def job_search_rejected_dir(root=None) -> Path:
    return job_search_dir(root) / "rejected"


def job_search_archive_dir(root=None) -> Path:
    return job_search_dir(root) / "archive"


def tracker_dir(root=None) -> Path:
    return secrets_dir(root) / "tracker"


def tracker_path(root=None) -> Path:
    return tracker_dir(root) / "applications.xlsx"


def generated_dir(root=None) -> Path:
    # Legacy alias: tailored documents live only in the job folder under
    # job_search/current (named PDFs); there is no generated/ mirror.
    return job_search_current_dir(root)


def generated_resumes(root=None) -> Path:
    return job_search_current_dir(root)


def generated_cover_letters(root=None) -> Path:
    return job_search_current_dir(root)


def runtime_dir(root=None) -> Path:
    return secrets_dir(root) / "runtime"


def state_path(root=None) -> Path:
    return runtime_dir(root) / "state.json"


def hot_path(root=None) -> Path:
    return runtime_dir(root) / "hot.json"


def queue_md(root=None) -> Path:
    return runtime_dir(root) / "queue.md"


def events_path(root=None) -> Path:
    return runtime_dir(root) / "events.jsonl"


def lock_path(root=None) -> Path:
    return runtime_dir(root) / "run.lock"


def workflow_path(root=None) -> Path:
    return runtime_dir(root) / "workflow.json"


def secrets_dir(root=None) -> Path:
    return profile_root(root) / "secrets"


def vault_path(root=None) -> Path:
    return secrets_dir(root) / "credentials.txt"
