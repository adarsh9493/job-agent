# -*- coding: utf-8 -*-
"""Tailoring generator: builds a resume + cover letter HTML from the master resume content
(`my_profile/secrets/resume/`). Only real, master-derived content is used; nothing invented.
Usage:  python gen.py <job folder | job key>
"""
import html
import json
import os
import re
import sys
import tempfile
from datetime import date
from pathlib import Path

RUNTIME_DIR = Path(__file__).resolve().parents[1] / "runtime"
SERVICES_DIR = Path(__file__).resolve().parents[1] / "services"
for _entry in (str(RUNTIME_DIR), str(SERVICES_DIR)):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)
from profile_paths import (  # noqa: E402
    applications_dir,
    current_dir,
    job_search_archive_dir,
    job_search_current_dir,
    job_search_dir,
    profile_json,
    resume_dir,
)
import cli_privacy  # noqa: E402
import experience_model  # noqa: E402

PROFILE_PATH = profile_json()
TEMP = os.path.join(tempfile.gettempdir(), "job-agent")


def load_profile_data():
    if not PROFILE_PATH.is_file():
        return {}
    try:
        with PROFILE_PATH.open(encoding="utf-8-sig") as profile_file:
            data = json.load(profile_file)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def profile_identity():
    if not PROFILE_PATH.is_file():
        raise ValueError(
            f"Profile not found at {PROFILE_PATH}; run onboarding (see "
            "agent/skills/onboarding/SKILL.md) to create my_profile/."
        )
    with PROFILE_PATH.open(encoding="utf-8-sig") as profile_file:
        identity = json.load(profile_file).get("identity", {})
    if not isinstance(identity, dict) or not identity.get("legal_name"):
        raise ValueError(f"Missing identity.legal_name in {PROFILE_PATH}")
    return identity


def display_name():
    return html.escape(profile_identity()["legal_name"].strip())


def contact_html():
    identity = profile_identity()
    fields = ("phone", "email", "location", "linkedin", "portfolio")
    values = [html.escape(str(identity[field]).strip()) for field in fields
              if identity.get(field)]
    return " &nbsp;|&nbsp; ".join(values)


def cover_date():
    return date.today().strftime("%B %d, %Y").replace(" 0", " ")

# ---------------------------------------------------------------- shared CSS
RES_CSS = """
      @page { size: Letter; margin: 0.55in 0.65in; }
      * { box-sizing: border-box; }
      body { font-family: Arial, Helvetica, "Segoe UI", sans-serif; font-size: 10pt; line-height: 1.32; color: #111; margin: 0; }
      h1 { font-size: 19pt; margin: 0 0 2pt; letter-spacing: 0.4pt; }
      .contact { font-size: 9.5pt; color: #333; margin-bottom: 9pt; }
      h2 { font-size: 10.5pt; text-transform: uppercase; letter-spacing: 1pt; border-bottom: 1pt solid #111; padding-bottom: 2pt; margin: 11pt 0 5pt; break-after: avoid; }
      p { margin: 0; }
      .skills { margin: 0; padding: 0; list-style: none; }
      .skills li { margin: 0 0 2pt; }
      .proj { margin: 0 0 5pt; }
      .proj-name { font-weight: bold; }
      .proj-meta { color: #333; font-size: 9pt; }
      .job { margin-bottom: 8pt; }
      .job-head { display: flex; justify-content: space-between; gap: 8pt; align-items: baseline; break-after: avoid; }
      .job-title { font-weight: bold; font-size: 10.5pt; }
      .job-meta { white-space: nowrap; color: #333; font-size: 9.5pt; }
      .job-company { font-style: italic; break-after: avoid; }
      .sub { margin: 4pt 0 0; break-inside: auto; }
      .sub-head { display: flex; justify-content: space-between; gap: 8pt; align-items: baseline; break-after: avoid; }
      .sub-name { font-weight: bold; font-size: 9.8pt; }
      .sub-meta { font-weight: normal; font-style: italic; color: #333; font-size: 9pt; white-space: nowrap; }
      ul.bullets { margin: 2pt 0 0; padding-left: 15pt; }
      ul.bullets li { margin-bottom: 1.5pt; break-inside: avoid; }
      .edu { margin-bottom: 4pt; }
"""

COV_CSS = """
      @page { size: Letter; margin: 0.75in; }
      * { box-sizing: border-box; }
      body { font-family: Arial, Helvetica, "Segoe UI", sans-serif; font-size: 10.5pt; line-height: 1.4; color: #111; margin: 0; }
      .header { margin-bottom: 14pt; }
      .name { font-size: 16pt; font-weight: bold; margin-bottom: 2pt; }
      .contact { font-size: 9pt; color: #333; }
      .date { margin-bottom: 12pt; }
      .recipient { margin-bottom: 12pt; }
      p { margin: 0 0 9pt; }
      .signoff { margin-top: 12pt; }
"""

# ---------------------------------------------------------------- shared content (all master-derived)
BASE_PATH = resume_dir() / "tailoring-base.json"
APPS_DIR = applications_dir()
CURRENT_APPS_DIR = current_dir()
REQUIRED_BASE = ("PROJECTS", "EXPERIENCE", "EDUCATION")


def load_tailoring_base(path=BASE_PATH):
    """Shared content only (~10 KB). Job-specific configuration lives in the job folder."""
    if not Path(path).is_file():
        return {"PROJECTS": {}, "EXPERIENCE": "", "EDUCATION": ""}
    with open(path, encoding="utf-8-sig") as data_file:
        data = json.load(data_file)
    if not isinstance(data, dict):
        raise ValueError(f"Invalid tailoring base in {path}")
    missing = [key for key in REQUIRED_BASE if key not in data]
    if missing:
        raise ValueError(f"Missing {', '.join(missing)} in tailoring base at {path}")
    expected = {"PROJECTS": dict, "EXPERIENCE": str, "EDUCATION": str}
    invalid = [key for key, kind in expected.items() if not isinstance(data[key], kind)]
    if invalid:
        raise ValueError(f"Invalid data types for {', '.join(invalid)} in {path}")
    return {key: data[key] for key in REQUIRED_BASE}


_BASE = load_tailoring_base()
PROJECTS = _BASE["PROJECTS"]
EXPERIENCE = _BASE["EXPERIENCE"]
EDUCATION = _BASE["EDUCATION"]


def job_config_paths():
    """Every per-job tailoring.json under job_search/ roots and legacy history roots."""
    paths = []
    for base in (job_search_dir(), APPS_DIR):
        if base.is_dir():
            paths.extend(base.rglob("tailoring.json"))
    return sorted(paths)


def load_job_config(target):
    """Load one job config from a job folder, a tailoring.json path, or a job key."""
    path = Path(target)
    config_path = None
    if path.is_file() and path.name == "tailoring.json":
        config_path = path
    elif path.is_dir():
        candidate = path / "tailoring.json"
        config_path = candidate if candidate.is_file() else None
    else:
        for candidate in job_config_paths():
            if candidate.parent.name == target:
                config_path = candidate
                break
            try:
                key = json.loads(candidate.read_text(encoding="utf-8-sig")).get("key")
            except (OSError, ValueError):
                key = None
            if key == target:
                config_path = candidate
                break
    if config_path is None:
        return None
    config = json.loads(config_path.read_text(encoding="utf-8-sig"))
    if not isinstance(config, dict):
        raise ValueError(f"Invalid job configuration at {config_path}")
    config.setdefault("key", config_path.parent.name)
    config.setdefault("folder", config_path.parent.name)
    config.setdefault("_job_folder", str(config_path.parent))
    return config


def job_keys(current_only=True):
    keys = []
    for config_path in job_config_paths():
        if current_only and "current" not in config_path.parts:
            continue
        try:
            config = json.loads(config_path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            continue
        keys.append(config.get("key") or config_path.parent.name)
    return keys




_STOP_WORDS = set(
    "the and for with that this from your you will have are our their has been must able who "
    "what when where into such other more than using use used work working role team company "
    "job position candidate experience years year skills ability including across within while "
    "about under over between per plus preferred required requirements responsibilities "
    "qualifications benefits equal opportunity employer please apply application".split()
)


def _relevance_tokens(text: str) -> set[str]:
    return {
        word for word in re.findall(r"[a-z][a-z0-9+#/.\-]{2,}", str(text or "").lower())
        if word not in _STOP_WORDS
    }


def _job_description_text(cfg: dict) -> str:
    candidates = []
    if cfg.get("_job_folder"):
        candidates.append(Path(str(cfg["_job_folder"])))
    folder_name = str(cfg.get("folder") or "").strip()
    if folder_name:
        candidates.extend([
            CURRENT_APPS_DIR / folder_name,
            job_search_current_dir() / folder_name,
            job_search_archive_dir() / folder_name,
            APPS_DIR / "history" / "archive" / folder_name,
        ])
    key = str(cfg.get("key") or "").strip()
    if key:
        for config_path in job_config_paths():
            try:
                config = json.loads(config_path.read_text(encoding="utf-8-sig"))
            except (OSError, ValueError):
                continue
            if config.get("key") == key or config_path.parent.name == key:
                candidates.append(config_path.parent)
                break
    for folder in candidates:
        for jd_name in ("job_description.txt", "job-description.md"):
            jd_path = folder / jd_name
            if jd_path.is_file():
                try:
                    return jd_path.read_text(encoding="utf-8-sig", errors="replace")
                except OSError:
                    continue
    return ""


def _prepare_structured_roles(roles: list[dict], cfg: dict, jd_text: str = "") -> list[dict]:
    raw_explicit = cfg.get("experience_project_order")
    selected_roles, unknown = experience_model.prepare_roles_for_rendering(
        roles, raw_explicit if isinstance(raw_explicit, list) else [], jd_text
    )
    if unknown:
        raise ValueError(
            "unknown experience_project_order project(s): " + ", ".join(unknown)
        )
    return selected_roles


def _render_bullet_list(details: list[str], indent: str) -> str:
    if not details:
        return ""
    lines = [f"{indent}<ul class=\"bullets\">"]
    for detail in details:
        lines.append(f"{indent}  <li>{html.escape(str(detail))}</li>")
    lines.append(f"{indent}</ul>")
    return "\n".join(lines)


def _render_roles_html(roles: list[dict]) -> str:
    blocks = []
    for role in roles:
        title = html.escape(str(role.get("title") or ""))
        employer = html.escape(str(role.get("employer") or ""))
        dates = html.escape(str(role.get("dates") or ""))
        lines = ['    <div class="job">']
        head_items = []
        if title:
            head_items.append(f'<div class="job-title">{title}</div>')
        if dates:
            head_items.append(f'<div class="job-meta">{dates}</div>')
        if head_items:
            lines.append('      <div class="job-head">')
            lines.extend(f"        {item}" for item in head_items)
            lines.append("      </div>")
        if employer:
            lines.append(f'      <div class="job-company">{employer}</div>')
        role_bullets = _render_bullet_list(role.get("details", []), "      ")
        if role_bullets:
            lines.append(role_bullets)
        for project in role.get("projects", []):
            name = html.escape(str(project.get("name") or ""))
            project_dates = html.escape(str(project.get("dates") or ""))
            lines.append('      <div class="sub">')
            sub_head = []
            if name:
                sub_head.append(f'<div class="sub-name">{name}</div>')
            if project_dates:
                sub_head.append(f'<div class="sub-meta">{project_dates}</div>')
            if sub_head:
                lines.append('        <div class="sub-head">')
                lines.extend(f"          {item}" for item in sub_head)
                lines.append("        </div>")
            project_bullets = _render_bullet_list(project.get("details", []), "        ")
            if project_bullets:
                lines.append(project_bullets)
            lines.append("      </div>")
        lines.append("    </div>")
        blocks.append("\n".join(lines))
    return "\n".join(blocks)


def render_structured_experience(roles: list[dict], cfg: dict | None = None,
                                 jd_text: str = "") -> str:
    """Render employer → employment role → nested projects from confirmed profile data."""
    cfg = cfg if isinstance(cfg, dict) else {}
    prepared = _prepare_structured_roles(roles, cfg, jd_text)
    return _render_roles_html(prepared)


def render_education_from_profile(profile: dict) -> str:
    education = profile.get("education") if isinstance(profile, dict) else None
    if not isinstance(education, list):
        return ""
    lines = [f'    <p class="edu">{html.escape(str(item).strip())}</p>'
             for item in education if str(item).strip()]
    return "\n".join(lines)


def _normalised_project_name(value) -> str:
    return experience_model.normalized_project_name(value)


def render_standalone_projects(profile: dict, excluded_names=None) -> str:
    projects = profile.get("projects") if isinstance(profile, dict) else None
    if not isinstance(projects, list):
        return ""
    excluded = {key for key in (excluded_names or set()) if key}
    blocks = []
    seen = set()
    for item in projects:
        text = str(item).strip()
        if not text:
            continue
        full_key = _normalised_project_name(text)
        if full_key in seen:
            continue
        candidates = {full_key}
        first_part = re.split(r"\s*[|–—]\s*|\s+-\s+", text, maxsplit=1)[0].strip()
        if first_part:
            candidates.add(_normalised_project_name(first_part))
        if candidates & excluded:
            continue
        seen.add(full_key)
        blocks.append(
            '    <div class="proj">\n'
            f'      <div class="proj-desc">{html.escape(text)}</div>\n'
            "    </div>"
        )
    return "\n".join(blocks)


def render_resume(cfg):
    name = display_name()
    contact = contact_html()
    profile = load_profile_data()
    roles = experience_model.normalize_experience_records(profile.get("experience"))
    nested_project_names = {
        _normalised_project_name(project.get("name", ""))
        for role in roles for project in role.get("projects", [])
        if _normalised_project_name(project.get("name", ""))
    }
    project_blocks = []
    seen_order_keys = set()
    seen_legacy_names = set()
    had_legacy_request = False
    raw_project_order = cfg.get("project_order")
    project_order = raw_project_order if isinstance(raw_project_order, list) else []
    for raw_key in project_order:
        key = str(raw_key).strip()
        if not key or key in seen_order_keys:
            continue
        seen_order_keys.add(key)
        if key not in PROJECTS:
            continue
        project = PROJECTS[key]
        if not isinstance(project, dict):
            continue
        had_legacy_request = True
        name_value = str(project.get("name", "") or "")
        name_key = _normalised_project_name(name_value)
        if name_key and (name_key in nested_project_names
                         or name_key in seen_legacy_names):
            continue
        if name_key:
            seen_legacy_names.add(name_key)
        project_blocks.append(
            f"""    <div class="proj">
      <div class="proj-name">{html.escape(name_value)}</div>
      <div class="proj-desc"><span class="proj-meta">{html.escape(str(project.get('meta', '') or ''))}</span> {html.escape(str(project.get('desc', '') or ''))}</div>
    </div>"""
        )
    if project_blocks:
        projs = "\n".join(project_blocks)
    elif had_legacy_request:
        projs = ""
    else:
        projs = render_standalone_projects(profile, excluded_names=nested_project_names)
    skills = "\n".join(
        f"      <li><strong>{label}:</strong> {text}</li>" for label, text in cfg["skills"]
    )
    if roles:
        # Confirmed profile employment records are always authoritative. Legacy EXPERIENCE HTML
        # is used only when no confirmed employment records exist.
        jd_text = _job_description_text(cfg)
        prepared_roles = _prepare_structured_roles(roles, cfg, jd_text)
        experience_html = _render_roles_html(prepared_roles)
    else:
        experience_html = EXPERIENCE if isinstance(EXPERIENCE, str) and EXPERIENCE.strip() else ""
    education_html = (EDUCATION if isinstance(EDUCATION, str) and EDUCATION.strip()
                      else render_education_from_profile(profile))
    # Projects already render under their employers in Professional
    # Experience; only show a standalone section when it has content.
    projects_section = (
        f"    <h2>Key Projects &amp; Programs</h2>\n{projs}\n" if projs.strip() else ""
    )
    return f"""<!doctype html>
<html lang="en">
  <head>
    <meta charset="utf-8" />
    <title>{name} &mdash; Resume</title>
    <style>{RES_CSS}    </style>
  </head>
  <body>
    <h1>{name}</h1>
    <div class="contact">{contact}</div>

    <h2>Professional Summary</h2>
    <p>{cfg['summary']}</p>

    <h2>Core Skills</h2>
    <ul class="skills">
{skills}
    </ul>

{projects_section}
    <h2>Professional Experience</h2>
{experience_html}
    <h2>Education</h2>
{education_html}
  </body>
</html>
"""


def render_cover(cfg):
    name = display_name()
    contact = contact_html()
    paras = "\n".join(f"    <p>{p}</p>" for p in cfg["cover_paras"])
    return f"""<!doctype html>
<html lang="en">
  <head>
    <meta charset="utf-8" />
    <title>{name} &mdash; Cover Letter</title>
    <style>{COV_CSS}    </style>
  </head>
  <body>
    <div class="header">
      <div class="name">{name}</div>
      <div class="contact">{contact}</div>
    </div>

    <div class="date">{cover_date()}</div>

    <div class="recipient">
      Hiring Manager<br />
      {cfg['cover_company']}<br />
      {cfg['cover_addr']}
    </div>

    <p>Dear Hiring Manager,</p>

{paras}

    <p class="signoff">Sincerely,<br /><br /></p>
    <div class="name">{name}</div>
  </body>
</html>
"""


@cli_privacy.redact_io
def main():
    if len(sys.argv) != 2:
        print("Usage: python gen.py <job folder | job key>", file=sys.stderr)
        return 2
    cfg = load_job_config(sys.argv[1])
    if cfg is None:
        print(f"No tailoring.json found for {sys.argv[1]}", file=sys.stderr)
        return 2
    key = cfg["key"]
    os.makedirs(TEMP, exist_ok=True)
    rp = os.path.join(TEMP, f"resume_{key}.html")
    cp = os.path.join(TEMP, f"cover_{key}.html")
    with open(rp, "w", encoding="utf-8") as f:
        f.write(render_resume(cfg))
    with open(cp, "w", encoding="utf-8") as f:
        f.write(render_cover(cfg))
    print(rp)
    print(cp)
    return 0


if __name__ == "__main__":
    sys.exit(cli_privacy.run_safely(main))
