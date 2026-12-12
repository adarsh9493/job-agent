#!/usr/bin/env python
"""Build one tailored job folder from a scan candidate (JSON in, JSON out).

    python scripts/tailoring/prepare_job.py --file candidate.json

The caller supplies the candidate company, title, posting URL, job id, description
and visa answer. This script writes exactly three artifacts into
`data/applications/current/<folder>/`: `Job.md`, the resume PDF and the cover
letter PDF. The per-job `tailoring.json` is temporary and deleted after the build.

Only real master-resume content is rendered. A matching historical job config is
reused for emphasis; otherwise a truthful generic validation profile is used.
"""
from __future__ import annotations

import argparse
import copy
import hashlib
import html
import json
import re
import subprocess
import sys
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

import gen  # noqa: E402
import match_score  # noqa: E402
from paths import DATA  # noqa: E402

CONTENT_PATH = DATA / "profile" / "tailoring-content.json"
CURRENT = DATA / "applications" / "current"
BUILD_ALL = HERE / "build_all.py"

GENERIC_SUMMARY = (
    "Validation and systems engineer with 9+ years in automotive, including 5.5 years at "
    "Ford across five vehicle programs and 3.5 years of HIL validation for General Motors. "
    "I prepare and bring up component- and system-level test benches, execute functional and "
    "regression test plans on benches and production vehicles, monitor CAN/CAN-FD traffic, "
    "and drive integration failures to root cause with structured analysis. Comfortable with "
    "HIL/SIL environments (Danlaw Mx-Suite, Vector VN-1630), Python and LabVIEW test "
    "automation, and multi-OS embedded platforms (QNX, Android AOSP)."
)
GENERIC_SKILLS = [
    ["Validation &amp; Integration",
     "Component-, System- &amp; Vehicle-Level Validation Testing &bull; "
     "Requirements-Based Verification &bull; Integration &amp; Regression Testing"],
    ["Test Benches &amp; Instrumentation",
     "Bench Bring-Up &amp; Configuration &bull; CAN/CAN-FD Analysis &bull; "
     "Vector CANoe/CANalyzer &bull; HIL/SIL"],
    ["Automation &amp; Analysis",
     "Python &bull; LabVIEW &bull; Test Automation &bull; Failure Reproduction &bull; "
     "Root-Cause Analysis"],
]


def _norm(value) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(value or "").lower())


def _tokens(value) -> set[str]:
    return {word for word in re.findall(r"[a-z0-9+#]+", str(value or "").lower())
            if len(word) > 2}


def _safe(value) -> str:
    return html.escape(str(value or "").strip())


def folder_name(company: str, job_id: str, url: str) -> str:
    base = re.sub(r"[^A-Za-z0-9]+", "", str(company or "Job")) or "Job"
    ident = re.sub(r"[^A-Za-z0-9]+", "", str(job_id or ""))
    if not ident:
        ident = hashlib.sha1(str(url or company).encode("utf-8")).hexdigest()[:10]
    return f"{base[:48]}_{ident[:32]}"


def load_history() -> dict:
    try:
        payload = json.loads(CONTENT_PATH.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {}
    jobs = payload.get("JOBS") if isinstance(payload, dict) else None
    return jobs if isinstance(jobs, dict) else {}


def choose_config(company: str, title: str, history: dict) -> dict | None:
    """Pick the closest historical config: same company first, then title overlap."""
    target_company, target_title = _norm(company), _tokens(title)
    best_key, best_score = None, 0
    for key, config in history.items():
        if not isinstance(config, dict):
            continue
        name = _norm(config.get("cover_company"))
        score = 0
        if name and (name == target_company or name in target_company
                     or target_company in name):
            score = 100
        else:
            score = len(target_title & _tokens(
                f"{config.get('folder', '')} {config.get('summary', '')}")) // 3
        if score > best_score:
            best_key, best_score = key, score
    return copy.deepcopy(history[best_key]) if best_key else None


def _generic_cover(title: str, company: str, location: str) -> list[str]:
    place = f" in {location}" if location else ""
    return [
        (f"I am applying for the {_safe(title)} role at {_safe(company)}{_safe(place)}. "
         "Validating that a system behaves the way its requirements say it should - on a "
         "bench, in a vehicle, and everywhere in between - is the work I have done for the "
         "last nine years."),
        ("At Ford I own integration and validation across five vehicle programs at component, "
         "mini-bench, partial/full-bench and production-vehicle levels: I configure and bring "
         "up the test setups, flash and sanity-check new builds, execute functional, regression "
         "and stability suites, monitor CAN/CAN-FD traffic, and drive what comes back to root "
         "cause with PRA, RCA, Fault Tree, Fishbone and 5-Why analysis."),
        ("Earlier at Danlaw I built and ran HIL benches for GM's Global A and Global B "
         "platforms with Mx-Suite and Vector VN-1630, and I still write the Python and "
         "LabVIEW automation that keeps those checks repeatable. I would welcome the chance "
         "to bring that same bench-to-vehicle discipline to this role."),
    ]


def _adapt_cover(config: dict, title: str, company: str, location: str) -> list[str]:
    paragraphs = [str(p) for p in config.get("cover_paras") or [] if str(p).strip()]
    if not paragraphs:
        return _generic_cover(title, company, location)
    first = paragraphs[0]
    first = re.sub(r"(I'?m applying for the )[^.]{0,140}?( role)",
                   lambda m: f"{m.group(1)}{_safe(title)}{m.group(2)}", first, count=1)
    if location:
        first = re.sub(r"(role in )[^.]{1,80}?(?=\.|,|$)",
                       lambda m: f"{m.group(1)}{_safe(location)}", first, count=1)
    paragraphs[0] = first
    return paragraphs


def build_config(company: str, title: str, location: str, folder: str) -> dict:
    history = load_history()
    base = gen.load_tailoring_base()
    selected = choose_config(company, title, history)
    same_company = bool(selected) and (
        _norm(selected.get("cover_company")) == _norm(company)
        or _norm(company) in _norm(selected.get("cover_company"))
        or _norm(selected.get("cover_company")) in _norm(company))
    config = selected or {}
    project_order = [key for key in config.get("project_order") or []
                     if key in base.get("PROJECTS", {})]
    if not project_order:
        project_order = list(base.get("PROJECTS", {}))
    return {
        "key": folder,
        "folder": folder,
        "summary": str(config.get("summary") or GENERIC_SUMMARY),
        "skills": config.get("skills") or copy.deepcopy(GENERIC_SKILLS),
        "project_order": project_order,
        "cover_company": _safe(company),
        "cover_addr": _safe(location or "United States"),
        "cover_paras": (_adapt_cover(config, title, company, location)
                        if same_company else _generic_cover(title, company, location)),
    }


def write_job_md(folder: Path, payload: dict, score: int | None) -> None:
    title = str(payload.get("title") or "Role").strip()
    lines = [
        f"# {title}",
        "",
        f"- Company: {payload.get('company', '')}",
        f"- Job ID: {payload.get('job_id', '') or 'Not listed'}",
        f"- Job Link: {payload.get('url', '')}",
        f"- Location: {payload.get('location', '') or 'Not listed'}",
        f"- Match Score: {score if score is not None else 'pending'}%",
        f"- Tier: {payload.get('tier') or 'Not scored'}",
        f"- Matched: {', '.join(payload.get('matched') or []) or 'None'}",
        f"- Gaps: {', '.join(payload.get('gaps') or []) or 'None'}",
        f"- Visa Sponsorship: {payload.get('visa_sponsorship', 'Not sure')}",
        f"- Tailored: {date.today().isoformat()}",
        "",
        "## JD evidence",
        "",
        *(f"- {item}" for item in (payload.get("evidence") or ["No JD evidence recorded."])),
        "",
        "## Job Description",
        "",
        str(payload.get("description") or "Job description could not be retrieved.").strip(),
        "",
    ]
    (folder / "Job.md").write_text("\n".join(lines), encoding="utf-8")


def verify_artifacts(folder: Path) -> tuple[str, str]:
    resumes = sorted(folder.glob("*_Resume.pdf"))
    covers = sorted(folder.glob("*_CoverLetter.pdf"))
    if not resumes or not covers:
        raise ValueError("build did not produce both PDFs")
    return resumes[0].name, covers[0].name


def prepare(payload: dict) -> dict:
    company = str(payload.get("company") or "").strip()
    title = str(payload.get("title") or "").strip()
    url = str(payload.get("url") or "").strip()
    if not company or not title or not url:
        raise ValueError("company, title and url are required")
    folder = str(payload.get("folder") or folder_name(
        company, str(payload.get("job_id") or ""), url))
    if "/" in folder or "\\" in folder or folder in (".", ".."):
        raise ValueError("invalid folder name")
    target = CURRENT / folder
    target.mkdir(parents=True, exist_ok=True)

    # Remove leftovers from an interrupted retry so the folder keeps exactly 3 artifacts.
    for stale in target.glob("tailoring.json"):
        stale.unlink(missing_ok=True)

    write_job_md(target, payload, None)
    config = build_config(company, title, str(payload.get("location") or ""), folder)
    config_path = target / "tailoring.json"
    config_path.write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        result = subprocess.run(
            [sys.executable, str(BUILD_ALL), str(target)],
            cwd=ROOT, capture_output=True, text=True, check=False,
        )
    finally:
        config_path.unlink(missing_ok=True)
    if result.returncode != 0:
        raise RuntimeError((result.stdout + result.stderr).strip()[-600:] or "build failed")

    scored = match_score.score_folder(str(target))
    score = int(scored[0]) if scored else 0
    write_job_md(target, payload, score)
    resume, cover = verify_artifacts(target)
    extras = sorted(path.name for path in target.iterdir()
                    if path.name not in {"Job.md", resume, cover})
    return {"ok": True, "folder": folder, "score": score, "resume": resume,
            "cover": cover, "job_md": "Job.md", "extras": extras}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--file", required=True, type=Path, help="candidate JSON file")
    args = parser.parse_args(argv)
    try:
        payload = json.loads(args.file.read_text(encoding="utf-8-sig"))
        result = prepare(payload)
    except (OSError, ValueError, RuntimeError) as error:
        print(json.dumps({"ok": False, "error": str(error)}, ensure_ascii=False,
                         separators=(",", ":")))
        return 1
    print(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
