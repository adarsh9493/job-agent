#!/usr/bin/env python
"""Verify tailored resume and cover-letter PDFs before upload."""

import argparse
import json
import re
import sys
from pathlib import Path

try:
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError
except ImportError:
    from PyPDF2 import PdfReader
    from PyPDF2.errors import PdfReadError

RUNTIME_DIR = Path(__file__).resolve().parents[1] / "runtime"
SERVICES_DIR = Path(__file__).resolve().parents[1] / "services"
for _entry in (str(RUNTIME_DIR), str(SERVICES_DIR)):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)
from profile_paths import profile_json  # noqa: E402
import cli_privacy  # noqa: E402
import experience_model  # noqa: E402

PROFILE_PATH = profile_json()


def _normalise_text(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip().casefold()


def _phrase_in(compact: str, phrase: str) -> bool:
    wanted = _normalise_text(phrase)
    return bool(wanted) and wanted in compact


def _ordered_pair_count(compact: str, first: str, second: str) -> int:
    a, b = _normalise_text(first), _normalise_text(second)
    if not a or not b:
        return 0
    count = 0
    for x, y in ((a, b), (b, a)):
        pattern = re.escape(x) + r"[^a-z0-9]{1,60}" + re.escape(y)
        count += len(re.findall(pattern, compact))
    return count


def verify_structured_text(text: str, experience) -> list[str]:
    """Verify structured employment/project hierarchy in extracted PDF text."""
    roles = experience_model.normalize_experience_records(experience)
    if not any(role.get("projects") for role in roles):
        return []
    compact = _normalise_text(text)
    errors: list[str] = []
    for role in roles:
        if not role.get("projects"):
            continue
        title = role.get("title", "")
        employer = role.get("employer", "")
        dates = role.get("dates", "")
        label = " / ".join(part for part in (title, employer) if part) or "employment entry"
        if title and not _phrase_in(compact, title):
            errors.append(f"structured resume missing employment title: {title}")
        if employer and not _phrase_in(compact, employer):
            errors.append(f"structured resume missing employer: {employer}")
        if dates and not _phrase_in(compact, dates):
            errors.append(f"structured resume missing employment dates: {dates}")
        if title and dates:
            pair_count = _ordered_pair_count(compact, title, dates)
            if pair_count == 0:
                errors.append(
                    f"employment dates {dates!r} are not associated with role {title!r}"
                )
            elif pair_count > 1:
                errors.append(
                    f"duplicate employment entry detected for {label} with dates {dates!r}"
                )
        elif title and employer:
            pair_count = _ordered_pair_count(compact, title, employer)
            if pair_count > 1:
                errors.append(f"duplicate employment entry detected for {label}")
        for detail in role.get("details", []):
            if not _phrase_in(compact, detail):
                errors.append(f"structured resume missing role detail: {detail[:80]}")
        for project in role.get("projects", []):
            name = project.get("name", "")
            project_dates = project.get("dates", "")
            if name and not _phrase_in(compact, name):
                errors.append(f"structured resume missing project: {name}")
            if project_dates and not _phrase_in(compact, project_dates):
                errors.append(f"structured resume missing project dates: {project_dates}")
            if name and project_dates:
                association = _ordered_pair_count(compact, name, project_dates)
                if association == 0:
                    errors.append(
                        f"project dates {project_dates!r} are not associated with project {name!r}"
                    )
            for detail in project.get("details", []):
                if not _phrase_in(compact, detail):
                    errors.append(
                        f"structured resume missing project detail for {name!r}: {detail[:80]}"
                    )
    return errors


def verify_text(text: str, expected_name: str, min_chars: int,
                structured_experience=None) -> tuple[bool, list[str]]:
    errors = []
    if len(text.strip()) < min_chars:
        errors.append(f"fewer than {min_chars} extracted characters")
    if not expected_name.strip() or expected_name.casefold() not in text.casefold():
        errors.append("profile name missing")
    tokens = re.findall(r"\{\{[^}]+\}\}", text)
    if tokens:
        errors.append(f"unresolved template tokens: {', '.join(tokens[:5])}")
    if structured_experience is not None:
        errors.extend(verify_structured_text(text, structured_experience))
    return not errors, errors


def expected_name() -> str:
    if not PROFILE_PATH.is_file():
        raise ValueError(
            f"Profile not found at {PROFILE_PATH}; run onboarding (see "
            "agent/skills/onboarding/SKILL.md) to create my_profile/."
        )
    with PROFILE_PATH.open(encoding="utf-8-sig") as profile_file:
        profile = json.load(profile_file)
    identity = profile.get("identity", {}) if isinstance(profile, dict) else {}
    name = identity.get("legal_name") if isinstance(identity, dict) else None
    if not isinstance(name, str) or not name.strip():
        raise ValueError(f"Missing identity.legal_name in {PROFILE_PATH}")
    return name.strip()


def profile_experience():
    if not PROFILE_PATH.is_file():
        return []
    try:
        with PROFILE_PATH.open(encoding="utf-8-sig") as profile_file:
            profile = json.load(profile_file)
    except (OSError, ValueError):
        return []
    if not isinstance(profile, dict):
        return []
    return profile.get("experience", [])


def verify_pdf(path: Path, name: str, min_chars: int,
               structured_experience=None) -> tuple[bool, str]:
    reader = PdfReader(str(path))
    text = "\n".join(page.extract_text() or "" for page in reader.pages)
    valid, errors = verify_text(text, name, min_chars,
                                structured_experience=structured_experience)
    summary = f"{path.name}: pages={len(reader.pages)} chars={len(text.strip())}"
    if errors:
        return False, f"FAIL {summary}; {'; '.join(errors)}"
    return True, f"PASS {summary}; profile name present; no unresolved tokens"


def _selected_structured_experience(experience, job_folder: Path | None):
    roles = experience_model.normalize_experience_records(experience)
    if not any(role.get("projects") for role in roles) or job_folder is None:
        return roles
    config_path = job_folder / "tailoring.json"
    if not config_path.is_file():
        return roles
    try:
        config = json.loads(config_path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return roles
    if not isinstance(config, dict):
        return roles
    explicit = []
    exp_order = config.get("experience_project_order")
    if isinstance(exp_order, list):
        explicit.extend(str(item).strip() for item in exp_order if str(item).strip())
    base_keys = set()
    base_path = PROFILE_PATH.parent / "career" / "resume" / "tailoring-base.json"
    try:
        base = json.loads(base_path.read_text(encoding="utf-8-sig")) if base_path.is_file() else {}
        if isinstance(base, dict) and isinstance(base.get("PROJECTS"), dict):
            base_keys = {str(key).casefold() for key in base["PROJECTS"]}
    except (OSError, ValueError):
        base_keys = set()
    legacy_order = config.get("project_order")
    if isinstance(legacy_order, list):
        for item in legacy_order:
            name = str(item).strip()
            if name and name.casefold() not in base_keys and name not in explicit:
                explicit.append(name)
    if not explicit:
        return roles
    any_match = any(
        project.get("name", "").casefold() == wanted.casefold()
        for role in roles for project in role.get("projects", [])
        for wanted in explicit
    )
    if not any_match:
        return roles
    filtered = []
    for role in roles:
        selected = []
        for wanted in explicit:
            for project in role.get("projects", []):
                if (project.get("name", "").casefold() == wanted.casefold()
                        and project not in selected):
                    selected.append(project)
        copy_role = dict(role)
        copy_role["projects"] = selected
        filtered.append(copy_role)
    return filtered


@cli_privacy.redact_io
def main(argv=None) -> int:
    parser = cli_privacy.RedactingArgumentParser(description=__doc__)
    parser.add_argument("resume_pdf", type=Path)
    parser.add_argument("cover_pdf", type=Path)
    parser.add_argument("--job-folder", type=Path, default=None,
                        help="optional job folder for tailoring selection-aware verification")
    args = parser.parse_args(argv)

    try:
        name = expected_name()
        structured_experience = _selected_structured_experience(
            profile_experience(), args.job_folder
        )
        checks = (
            verify_pdf(args.resume_pdf, name, 200,
                       structured_experience=structured_experience),
            verify_pdf(args.cover_pdf, name, 100),
        )
    except (OSError, ValueError, KeyError, PdfReadError) as error:
        print(f"PDF verification could not run: {error}", file=sys.stderr)
        return 2

    for _, summary in checks:
        print(summary)
    return 0 if all(valid for valid, _ in checks) else 1


if __name__ == "__main__":
    sys.exit(cli_privacy.run_safely(main))
