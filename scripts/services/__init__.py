"""Reusable backend services for profile onboarding and management.

The terminal helper in ``scripts/runtime/onboarding.py`` is a thin adapter over these modules;
a future UI/API layer can import the same functions and receive structured, JSON-safe results.
No module here reads legacy ``data/`` or writes real profile data on import.
"""
from . import (  # noqa: F401
    answer_bank_service,
    candidate_evidence_service,
    experience_model,
    jd_analysis_service,
    job_normalization,
    matching_service,
    preferences_service,
    privacy,
    profile_service,
    question_catalog_service,
    questionnaire_service,
    readiness,
    resume_service,
    scanning_service,
    storage,
    tracker_service,
    ui_api_service,
    workflow_service,
)

__all__ = [
    "answer_bank_service",
    "candidate_evidence_service",
    "experience_model",
    "jd_analysis_service",
    "job_normalization",
    "matching_service",
    "preferences_service",
    "privacy",
    "profile_service",
    "question_catalog_service",
    "questionnaire_service",
    "readiness",
    "resume_service",
    "scanning_service",
    "storage",
    "tracker_service",
    "ui_api_service",
    "workflow_service",
]
